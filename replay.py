"""Replay a PS-191 command file. Run python replay.py --help for paths."""

import argparse
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
from pathlib import Path

from economy import InvalidInput, Outcome, Rejected, Wallet, instant, integer, key, mapping, reward, utc_text
from rewards import Progress, Rewards, StreamExhausted


PAYLOAD_RULES = {
    "play_level": "BR-02", "daily_claim": "BR-03", "pull": "BR-07",
    "buy_pass": "BR-08", "earn_xp": "BR-08", "claim_tier": "BR-08",
    "buy_gems": "BR-09", "convert": "BR-09",
}


@dataclass
class Player:
    id: str
    offset: timedelta
    wallet: Wallet
    progress: Progress
    last_action: datetime | None
    conversions_day: date | None = None
    converted: int = 0
    completions: deque = field(default_factory=deque)
    flags: deque = field(default_factory=deque)
    frozen_until: datetime | None = None

    def snapshot(self):
        return {**self.wallet.balances(), **self.progress.summary(),
                "frozen_until": utc_text(self.frozen_until)}


def discard_expired(times, cutoff):
    while times and times[0] <= cutoff:
        times.popleft()


class Engine:
    def __init__(self, players, catalog, rng, adapter=Rewards):
        mapping(catalog, "catalog")
        self.levels = {}
        for name, spec in mapping(catalog.get("levels", {}), "levels").items():
            mapping(spec, "level")
            self.levels[name] = (integer(spec.get("min_seconds"), "minimum duration"),
                                 reward(spec.get("rewards")))
        self.packs = {name: integer(amount, "pack size", 1) for name, amount in
                      mapping(catalog.get("gem_packs", {}), "gem packs").items()}
        self.features = adapter(catalog, rng)
        self.players = {}
        if not isinstance(players, list):
            raise InvalidInput("players must be an array")
        for row in players:
            mapping(row, "player")
            pid = key(row.get("player_id"), "player_id")
            if pid in self.players:
                raise InvalidInput(f"duplicate player {pid}")
            anchor = instant(row["start_time"]) if "start_time" in row else None
            offset = integer(row.get("offset_minutes"), "offset_minutes", -1439, 1439)
            wallet = Wallet(integer(row.get("energy"), "energy", high=999),
                            integer(row.get("coins"), "coins"), integer(row.get("gems"), "gems"), anchor)
            progress = self.features.register(row.get("premium_seasons", []))
            self.players[pid] = Player(pid, timedelta(minutes=offset), wallet, progress, anchor)

    def validate(self, action, data):
        if action == "play_level":
            if key(data.get("level"), "level") not in self.levels:
                raise InvalidInput("unknown level")
            if data.get("outcome") not in ("complete", "fail"):
                raise InvalidInput("invalid level outcome")
            integer(data.get("duration_seconds"), "duration_seconds")
        elif action == "convert":
            if data.get("from") != "gems" or data.get("to") != "coins":
                raise Rejected("unsupported conversion direction", "BR-09")
            integer(data.get("amount"), "conversion amount", 1)
        elif action == "buy_gems":
            if key(data.get("pack"), "pack") not in self.packs:
                raise InvalidInput("unknown gem pack")
        elif action in self.features.actions:
            self.features.validate(action, data)
        else:
            raise InvalidInput("unknown action type")

    def level(self, p, data, now):
        p.wallet.change_energy(-6, now)
        duration = data["duration_seconds"]
        if data["outcome"] == "fail":
            if duration <= 30:
                p.wallet.change_energy(5, now)
            return Outcome("accepted", ["BR-02"])
        minimum, amounts = self.levels[data["level"]]
        discard_expired(p.completions, now - timedelta(minutes=10))
        p.completions.append(now)
        reasons = []
        if duration < minimum:
            reasons.append("below minimum duration")
        if len(p.completions) > 30:
            reasons.append("completion rate exceeded")
        if reasons:
            discard_expired(p.flags, now - timedelta(days=1))
            p.flags.append(now)
            if len(p.flags) >= 3:
                p.frozen_until = now + timedelta(days=1)
            return Outcome("flagged", ["BR-02", "BR-10"], reasons)
        p.wallet.credit(amounts, now)
        return Outcome("accepted", ["BR-02"])

    def handle(self, p, action, data, now, position):
        if action == "play_level":
            return self.level(p, data, now)
        if action == "convert":
            day = (now + p.offset).date()
            previous = p.converted if p.conversions_day == day else 0
            amount = data["amount"]
            if previous + amount > 5000:
                raise Rejected("conversion quota exceeded", "BR-09")
            p.wallet.debit_gems(amount, "BR-09")
            p.wallet.credit({"coins": amount * 10}, now)
            p.conversions_day, p.converted = day, previous + amount
        elif action == "buy_gems":
            p.wallet.credit({"gems": self.packs[data["pack"]]}, now)
        else:
            return self.features.apply(action, data, p, now, position)
        return Outcome("accepted", ["BR-09"])

    def step(self, raw, position):
        player = None
        validation_rule = "INPUT"
        record = {"record": "action", "position": position, "player_id": None,
                  "timestamp": None, "type": None}
        try:
            mapping(raw, "action")
            for name in ("player_id", "timestamp", "type"):
                if isinstance(raw.get(name), str):
                    record[name] = raw[name]
            pid = key(raw.get("player_id"), "player_id")
            player = self.players.get(pid)
            if player is None:
                raise InvalidInput("unknown player")
            validation_rule = "BR-11"
            now = instant(raw.get("timestamp"))
            validation_rule = "INPUT"
            action = key(raw.get("type"), "type")
            validation_rule = PAYLOAD_RULES.get(action, "INPUT")
            data = mapping(raw.get("payload", {}), "payload")
            self.validate(action, data)
            if player.last_action and now < player.last_action:
                raise Rejected("timestamp out of order", "BR-11")
            if player.frozen_until and now < player.frozen_until:
                raise Rejected("economy frozen", "BR-10")
            working = deepcopy(player)
            working.frozen_until = None
            working.wallet.settle(now)
            result = self.handle(working, action, data, now, position)
            if result.status in ("accepted", "flagged"):
                working.last_action = now
                self.players[pid] = player = working
            elif result.status != "rejected":
                raise RuntimeError(f"unknown handler status {result.status}")
        except InvalidInput as exc:
            result = Outcome("rejected", [validation_rule], [str(exc)])
        except Rejected as exc:
            result = Outcome("rejected", list(exc.rules), [str(exc)])
        record.update(status=result.status, rules=result.rules, reasons=result.reasons,
                      state=player.snapshot() if player else None)
        return record, result.audits if result.status != "rejected" else []

    def replay(self, actions):
        ledger, gacha = [], []
        for position, action in enumerate(actions, 1):
            try:
                record, rows = self.step(action, position)
            except StreamExhausted as exc:
                raise StreamExhausted(f"action {position}: {exc}") from exc
            ledger.append(record)
            gacha.extend(rows)
        for player in self.players.values():
            ledger.append({"record": "final", "player_id": player.id, "state": player.snapshot()})
        return ledger, gacha


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise InvalidInput(f"{path}:{exc.lineno}: {exc.msg}") from exc


def read_actions(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise InvalidInput(f"{path}:{line_no}: {exc.msg}") from exc


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("players", "catalog", "rng", "actions", "ledger", "gacha"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    outputs = {args.ledger.resolve(), args.gacha.resolve()}
    inputs = {p.resolve() for p in (args.players, args.catalog, args.rng, args.actions)}
    if len(outputs) != 2 or outputs & inputs:
        parser.error("outputs require distinct paths separate from inputs")
    try:
        engine = Engine(load_json(args.players), load_json(args.catalog), load_json(args.rng))
        ledger, gacha = engine.replay(read_actions(args.actions))
        write_rows(args.ledger, ledger)
        write_rows(args.gacha, gacha)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"replay failed: {exc}\n")


if __name__ == "__main__":
    main()
