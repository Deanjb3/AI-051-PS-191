"""Adapt the replay catalog, working wallet and output format to Person 2's handlers."""

from dataclasses import dataclass, field
from datetime import timedelta

from economy import InvalidInput, Outcome, Rejected, instant, integer, key, mapping, reward
from person_2_rewards import rewards as core


class StreamExhausted(ValueError):
    pass


class ReplayRng(core.Draws):
    def __init__(self, spec):
        mapping(spec, "rng")
        if set(spec) == {"seed"} and type(spec["seed"]) is int:
            super().__init__(spec["seed"])
        elif set(spec) == {"draws"} and isinstance(spec["draws"], list):
            draws = spec["draws"]
            if any(type(v) not in (int, float) or not 0 <= v < 1 for v in draws):
                raise InvalidInput("draws must be numbers in [0, 1)")
            super().__init__(script=draws)
        else:
            raise InvalidInput("rng requires an integer seed or an array of draws")

    def draw(self):
        if self.script is not None and self.index == len(self.script):
            raise StreamExhausted("scripted RNG exhausted")
        return super().draw()


@dataclass
class Progress(core.Player):
    pulls: dict[str, int] = field(default_factory=dict)

    def summary(self):
        return {
            "streak_day": self.streak,
            "pity": {
                name: {"since_five": p.since_five, "since_four": p.since_four_plus,
                       "guaranteed_featured": p.guaranteed_featured, "pulls": self.pulls[name]}
                for name, p in sorted(self.pity.items())
            },
            "seasons": {
                name: {"xp": s.xp, "premium": s.premium, "free_claims": sorted(s.claimed["free"]),
                       "premium_claims": sorted(s.claimed["premium"])}
                for name, s in sorted(self.passes.items())
            },
        }


class WorkingWallet:
    def __init__(self, player, now, debit_rule):
        self.player = player
        self.now = now
        self.debit_rule = debit_rule

    def apply(self, player_id, delta):
        if player_id != self.player.id:
            raise ValueError("reward handler used a different player's wallet")
        wallet = self.player.wallet
        # The replay catalog prices purchases in gems. Credits can use any wallet currency.
        credits = delta.copy()
        if credits.get("gems", 0) < 0:
            try:
                wallet.debit_gems(-credits.pop("gems"), self.debit_rule)
            except Rejected:
                return False
        wallet.credit(credits, self.now)
        return True


class Rewards:
    actions = {"daily_claim", "pull", "buy_pass", "earn_xp", "claim_tier"}

    def __init__(self, catalog, rng):
        self.rng = ReplayRng(rng)
        self.audit = []
        self.banners = {name: key(kind, "banner type") for name, kind in
                        mapping(catalog.get("banners", {}), "banners").items()}
        self.seasons = {}
        for name, spec in mapping(catalog.get("seasons", {}), "seasons").items():
            mapping(spec, "season")
            start, end = instant(spec.get("start")), instant(spec.get("end"))
            if start >= end:
                raise InvalidInput("season end must follow its start")
            tiers = {}
            for track, rows in mapping(spec.get("tiers"), "tiers").items():
                if track not in ("free", "premium"):
                    raise InvalidInput("unknown tier track")
                tiers[track] = {}
                for tier, amounts in mapping(rows, "tier rewards").items():
                    if tier not in {str(i) for i in range(1, 51)}:
                        raise InvalidInput("invalid tier number in catalog")
                    tiers[track][int(tier)] = reward(amounts)
            price = integer(spec.get("pass_cost_gems"), "pass cost")
            self.seasons[name] = core.Season(start, end, {"gems": price}, tiers)

    def register(self, owned):
        if not isinstance(owned, list) or any(type(s) is not str or s not in self.seasons for s in owned):
            raise InvalidInput("invalid premium_seasons")
        return Progress(passes={name: core.Pass(premium=name in owned) for name in self.seasons})

    def validate(self, action, data):
        if action == "daily_claim":
            return
        if action == "pull":
            if key(data.get("banner"), "banner") not in self.banners:
                raise InvalidInput("unknown banner")
            if integer(data.get("count"), "pull count") not in (1, 10):
                raise InvalidInput("pull count must be 1 or 10")
            return
        season = key(data.get("season"), "season")
        if season not in self.seasons:
            raise InvalidInput("unknown season")
        if action == "earn_xp":
            integer(data.get("amount"), "XP", 1)
        if action == "claim_tier":
            tier = integer(data.get("tier"), "tier", 1, 50)
            track = key(data.get("track"), "track")
            if tier not in self.seasons[season].rewards.get(track, {}):
                raise InvalidInput("unknown tier reward")

    def apply(self, action, data, player, now, position):
        # Scope mutations to the engine's working copy. RNG and audit ordering span the replay.
        wallet = WorkingWallet(player, now, "BR-07" if action == "pull" else "BR-08")
        handlers = core.Rewards(wallet, self.rng, self.seasons,
                                players={player.id: player.progress}, audit=self.audit)
        ctx = core.Action(player.id, now, player.offset // timedelta(minutes=1), position)
        if action == "daily_claim":
            result = handlers.daily_claim(ctx)
        elif action == "pull":
            banner = data["banner"]
            result = handlers.pull(ctx, banner, self.banners[banner], data["count"])
        elif action == "earn_xp":
            result = handlers.earn_xp(ctx, data["season"], data["amount"])
        elif action == "buy_pass":
            result = handlers.purchase_pass(ctx, data["season"])
        else:
            result = handlers.claim_tier(ctx, data["season"], data["track"], data["tier"])

        rules = result["rules"]
        if result["status"] == "rejected":
            reasons = {"wallet": "insufficient gems", "inactive_season": "season inactive",
                       "already_owned": "pass already owned", "locked_tier": "tier locked",
                       "premium_required": "tier locked", "duplicate": "tier already claimed"}
            if action == "daily_claim":
                reasons["duplicate"] = "daily reward already claimed"
            reason = result["reason"]
            return Outcome("rejected", rules, [reasons.get(reason, reason)])

        rows = []
        for row in result["audit"]:
            kind = row["banner_type"]
            total = player.progress.pulls.get(kind, 0) + 1
            player.progress.pulls[kind] = total
            rows.append({"position": row["position"], "player_id": row["player"],
                         "banner": row["banner"], "pull": total, "cycle": row["pull_number"],
                         "five_star_rate_bp": round(row["effective_rate"] * 10000),
                         "stars": row["stars"], "featured": row["featured"]})
        if rows and all(row["featured"] is None for row in rows):
            rules = [rule for rule in rules if rule != "BR-06"]
        return Outcome("accepted", rules, audits=rows)
