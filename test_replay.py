import json
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from economy import InvalidInput, Wallet, instant
from replay import Engine, load_json
from rewards import StreamExhausted


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
START = instant("2026-01-01T00:00:00Z")


class EngineTests(unittest.TestCase):
    def setup_game(self, energy=119, gems=10000, draws=None, **changes):
        rows = load_json(EXAMPLES / "players.json")
        rows[0].update(energy=energy, gems=gems, **changes)
        self.engine = Engine(rows, load_json(EXAMPLES / "catalog.json"),
                             {"draws": [0.8] * 200 if draws is None else draws})
        self.position = 0

    def setUp(self):
        self.setup_game()

    def act(self, action, seconds=0, pid="A", **data):
        self.position += 1
        timestamp = (START + timedelta(seconds=seconds)).isoformat()
        return self.engine.step({"player_id": pid, "timestamp": timestamp, "type": action,
                                 "payload": data}, self.position)

    def level(self, seconds=0, duration=30, outcome="complete"):
        return self.act("play_level", seconds, level="training", duration_seconds=duration,
                        outcome=outcome)[0]

    def convert(self, amount, seconds=0):
        return self.act("convert", seconds, amount=amount, **{"from": "gems", "to": "coins"})[0]

    def pull(self, seconds=0, pid="A", count=1):
        return self.act("pull", seconds, pid, count=count, banner="winter-stars")

    def test_energy_cap_spend_and_partial_ticks(self):
        w = Wallet(119, 0, 0, START)
        def at(seconds):
            return START + timedelta(seconds=seconds)
        w.settle(at(359))
        w.credit({"energy": 50}, at(359))
        w.settle(at(2000))
        self.assertEqual(w.energy, 169)
        w.change_energy(-50, at(2000))
        w.settle(at(2359))
        self.assertEqual(w.energy, 119)
        w.settle(at(2360))
        self.assertEqual(w.energy, 120)
        w.change_energy(-10, at(3000))
        for seconds in (3300, 3370, 3700, 3720):
            w.settle(at(seconds))
        self.assertEqual(w.energy, 112)
        w.credit({"energy": 1000}, at(3720))
        self.assertEqual(w.energy, 999)

    def test_level_upfront_and_refund(self):
        for energy, duration, status, end in [(5, 29, "rejected", 5), (6, 29, "accepted", 5),
                                              (6, 30, "accepted", 5), (6, 31, "accepted", 0)]:
            with self.subTest(energy=energy, duration=duration):
                self.setup_game(energy=energy)
                row = self.level(duration=duration, outcome="fail")
                self.assertEqual((row["status"], row["state"]["energy"]), (status, end))
        self.setup_game(energy=6)
        state = self.level()["state"]
        self.assertEqual((state["energy"], state["coins"], state["gems"]), (50, 25, 10001))

    def test_quota_reset_local_midnight_and_purchases(self):
        self.assertEqual(self.convert(4999)["state"]["coins"], 49990)
        self.assertEqual(self.act("buy_gems", pack="small")[0]["state"]["gems"], 5101)
        self.assertEqual(self.convert(1)["state"]["coins"], 50000)
        self.assertEqual(self.convert(1, 66599)["status"], "rejected")
        self.assertEqual(self.convert(1, 66600)["state"]["coins"], 50010)
        self.setup_game(gems=1)
        self.assertEqual(self.convert(2)["status"], "rejected")
        self.assertEqual(self.act("convert", **{"from": "coins", "to": "gems", "amount": 1})[0]["status"],
                         "rejected")
        self.assertEqual(self.convert(1)["state"]["gems"], 0)

    def test_clock_and_rng_isolation(self):
        self.setup_game(draws=[0.1, 0.02])
        self.pull(900)
        before = self.engine.players["A"].snapshot()
        row, audit = self.pull(800)
        self.assertEqual((row["rules"], row["state"], audit), (["BR-11"], before, []))
        self.assertEqual(self.pull(10, "B")[1][0]["stars"], 4)

    def test_rejected_future_action_rolls_back_energy_and_clock(self):
        self.setup_game(energy=6, gems=0)
        row, _ = self.pull(1000)
        self.assertEqual((row["status"], row["state"]["energy"]), ("rejected", 6))
        self.assertEqual(self.level(360, 31, "fail")["state"]["energy"], 1)

    def test_completion_windows_freeze_and_resume(self):
        for _ in range(30):
            self.assertEqual(self.level()["status"], "accepted")
        flagged = self.level(599, 29)
        self.assertEqual(flagged["status"], "flagged")
        self.assertEqual(len(flagged["reasons"]), 2)
        self.assertEqual(flagged["state"]["coins"], 750)
        # The 30 completions at time zero fall outside the window at second 600.
        self.assertEqual(self.level(600)["status"], "accepted")
        self.assertEqual(self.level(601, 29)["state"]["frozen_until"], None)
        frozen = self.level(602, 29)
        self.assertEqual(frozen["state"]["frozen_until"], "2026-01-02T00:10:02Z")
        row, audit = self.pull(602 + 86399)
        self.assertEqual((row["state"], row["rules"], audit), (frozen["state"], ["BR-10"], []))
        self.assertEqual(self.pull(602 + 86400)[0]["status"], "accepted")

    def test_flagged_completions_count_and_24h_window_is_open_left(self):
        self.setup_game(energy=999)
        self.assertEqual(self.level(duration=29)["state"]["energy"], 993)
        for _ in range(29):
            self.level()
        self.assertEqual(self.level()["status"], "flagged")
        third = self.level(86400, 29)
        self.assertEqual((third["status"], third["state"]["frozen_until"]), ("flagged", None))

    def test_validation_precedes_debit_and_draw(self):
        self.setup_game(draws=[0.005, 0.3])
        before = self.engine.players["A"].snapshot()
        for action, data in [("pull", {"count": True, "banner": "winter-stars"}),
                             ("pull", {"count": 1, "banner": "unknown"}),
                             ("play_level", {"level": "bad", "outcome": "complete", "duration_seconds": 30}),
                             ("buy_gems", {"pack": "missing"}), ("convert", {"from": "gems", "to": "coins", "amount": 0}),
                             ("earn_xp", {"amount": 12, "season": "bad"}), ("unknown", {})]:
            row, audit = self.act(action, 100, **data)
            self.assertEqual((row["status"], row["state"], audit), ("rejected", before, []))
        self.assertEqual(self.act("daily_claim", pid="unknown")[0]["state"], None)
        self.assertEqual(self.pull()[1][0]["stars"], 5)

    def test_mid_batch_exhaustion_is_atomic(self):
        self.setup_game(draws=[0.9])
        before = self.engine.players["A"].snapshot()
        with self.assertRaises(StreamExhausted):
            self.pull(count=10)
        self.assertEqual(self.engine.players["A"].snapshot(), before)
        self.assertEqual(self.pull()[1][0]["stars"], 3)

    def test_rejection_ids_identify_the_failed_validation(self):
        command = {"player_id": "A", "timestamp": START.isoformat(), "type": "daily_claim"}
        cases = [
            ({}, "INPUT"), ({**command, "player_id": "absent"}, "INPUT"),
            ({**command, "timestamp": "invalid"}, "BR-11"), ({**command, "type": "other"}, "INPUT"),
            ({**command, "type": "pull", "payload": {"banner": "winter-stars", "count": 2}}, "BR-07"),
        ]
        for action, rule in (("play_level", "BR-02"), ("daily_claim", "BR-03"), ("pull", "BR-07"),
                             ("buy_pass", "BR-08"), ("earn_xp", "BR-08"), ("claim_tier", "BR-08"),
                             ("buy_gems", "BR-09"), ("convert", "BR-09")):
            cases.append(({**command, "type": action, "payload": []}, rule))
        for row, rule in cases:
            with self.subTest(row=row):
                result, audit = self.engine.step(row, 1)
                self.assertEqual((result["status"], result["rules"], audit), ("rejected", [rule], []))

    def test_shared_handler_audit_matches_published_pulls(self):
        self.setup_game(draws=[0.99, 0.001, 0.7, 0.04])
        self.pull(pid="B", count=10)  # rejected before the first draw
        published = self.pull()[1] + self.pull(pid="B")[1]
        published += self.act("pull", banner="spring-stars", count=1)[1]
        raw = self.engine.features.audit
        self.assertEqual([r["sequence"] for r in raw], [1, 2, 3])
        self.assertEqual([(r["player"], r["position"], r["stars"]) for r in raw],
                         [(r["player_id"], r["position"], r["stars"]) for r in published])
        self.assertEqual([r["pull"] for r in published], [1, 1, 2])

    def test_pity_guarantees_and_batch_equivalence(self):
        draws = [0.999] * 5 + [0.7, 0.001] + [0.999] * 5
        def prime():
            self.setup_game(gems=20000, draws=[0.999] * 85 + draws)
            for _ in range(8):
                self.pull(count=10)
            for _ in range(5):
                self.pull()
        prime()
        rows = self.pull(count=10)[1]
        end = self.engine.players["A"].snapshot()
        self.assertEqual([r["stars"] for r in rows[:6]], [3, 3, 3, 3, 5, 5])
        self.assertEqual((rows[4]["featured"], rows[5]["featured"], rows[5]["cycle"]), (False, True, 1))
        next_pull = self.pull()[1][0]["stars"]
        prime()
        for row in rows:
            single = self.pull()[1][0]
            self.assertEqual({**single, "position": row["position"]}, row)
        self.assertEqual(self.engine.players["A"].snapshot(), end)
        self.assertEqual(self.pull()[1][0]["stars"], next_pull)

    def test_registration_rejects_duplicate_ids(self):
        player = load_json(EXAMPLES / "players.json")[0]
        with self.assertRaisesRegex(InvalidInput, "duplicate player"):
            Engine([player, player], {}, {"seed": 0})

    def test_first_commit_anchors_energy_without_start_time(self):
        rows = load_json(EXAMPLES / "players.json")
        del rows[0]["start_time"]
        rows[0]["energy"] = 0
        self.engine = Engine(rows, load_json(EXAMPLES / "catalog.json"), {"draws": []})
        self.assertEqual(self.level(1000)["status"], "rejected")
        for seconds, expected in ((2000, 0), (2359, 0), (2360, 1)):
            row = self.act("buy_gems", seconds, pack="small")[0]
            self.assertEqual(row["state"]["energy"], expected)

    def test_local_daily_reset_and_season_cutoff(self):
        # B is UTC-05:00. At 09:00 UTC their local game day advances.
        self.assertEqual(self.act("daily_claim", 32399, "B")[0]["state"]["streak_day"], 1)
        self.assertEqual(self.act("daily_claim", 32400, "B")[0]["state"]["streak_day"], 2)
        self.assertEqual(self.act("daily_claim", 32401, "B")[0]["status"], "rejected")
        tier = {"season": "winter", "track": "premium", "tier": 1}
        self.act("earn_xp", 40000, "B", season="winter", amount=999)
        self.assertEqual(self.act("claim_tier", 40000, "B", **tier)[0]["status"], "rejected")
        self.act("earn_xp", 40000, "B", season="winter", amount=1)
        self.assertEqual(self.act("claim_tier", 40000, "B", **tier)[0]["status"], "accepted")
        self.assertEqual(self.act("claim_tier", 40000, "B", **tier)[0]["status"], "rejected")
        tier["track"] = "free"
        self.assertEqual(self.act("claim_tier", 31 * 86400, "B", **tier)[0]["reasons"], ["season inactive"])

    def test_seeded_stream_and_rarity_boundaries(self):
        self.setup_game(draws=[0.006, 0.057, 0.00599, 0.5])
        self.assertEqual([self.pull()[1][0]["stars"] for _ in range(3)], [4, 3, 5])
        def seeded_run():
            self.engine = Engine(load_json(EXAMPLES / "players.json"), load_json(EXAMPLES / "catalog.json"),
                                 {"seed": 191})
            self.position = 0
            return [self.pull(pid="B")[1] for _ in range(9)]
        self.assertEqual(seeded_run(), seeded_run())


class ReplayCliTests(unittest.TestCase):
    def test_example_repeats_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, gacha = Path(tmp) / "ledger", Path(tmp) / "gacha"
            cmd = [sys.executable, "-B", str(ROOT / "replay.py"), "--ledger", str(ledger), "--gacha", str(gacha)]
            for name in ("players", "catalog", "rng", "actions"):
                suffix = ".jsonl" if name == "actions" else ".json"
                cmd.extend(["--" + name, str(EXAMPLES / (name + suffix))])
            def run():
                subprocess.run(cmd, check=True, capture_output=True)
                return ledger.read_bytes(), gacha.read_bytes()
            first = run()
            self.assertEqual(first, run())
            self.assertEqual(first, ((ROOT / "ledger.jsonl").read_bytes(), (ROOT / "gacha.jsonl").read_bytes()))
            rows, pulls = [[json.loads(line) for line in data.splitlines()] for data in first]
            self.assertEqual([r["status"] for r in rows[:-2]],
                             ["accepted"] * 2 + ["rejected"] + ["accepted"] * 4 +
                             ["flagged"] * 3 + ["rejected", "accepted", "accepted"])
            self.assertEqual([(r["position"], r["player_id"], r["stars"], r["featured"]) for r in pulls],
                             [(12, "B", 5, False), (13, "A", 4, None)])
            self.assertEqual([(r["player_id"], r["state"]["energy"], r["state"]["coins"], r["state"]["gems"])
                              for r in rows[-2:]], [("A", 151, 200, 30), ("B", 6, 10, 1439)])
            self.assertEqual(rows[-2]["state"]["seasons"]["winter"]["premium_claims"], [1])
            self.assertTrue(rows[-1]["state"]["seasons"]["winter"]["premium"])


if __name__ == "__main__":
    unittest.main()
