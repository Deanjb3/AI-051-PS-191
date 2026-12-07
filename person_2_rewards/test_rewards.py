import json
import math
import unittest
from datetime import datetime, timedelta, UTC
if __package__:
    from .rewards import Action, Draws, MemoryWallet, Pity, Rewards, Season, four_cutoff
else:
    from rewards import Action, Draws, MemoryWallet, Pity, Rewards, Season, four_cutoff

START = datetime(2026, 1, 1, tzinfo=UTC)
END = START + timedelta(days=60)
CONFIG = Season(START, END, {"gems": 100}, {
    track: {i: {currency: i} for i in range(1, 51)}
    for track, currency in [("free", "coins"), ("premium", "gems")]})
A = Action("p", START, 330, 1)


def game(script=None, gems=5000):
    r = Rewards(MemoryWallet({"p": {"gems": gems}, "q": {"gems": gems}}),
                Draws(42, script=script), {"s": CONFIG, "other": CONFIG})
    r.register("p")
    r.register("q", ["s"])
    return r


def day(n):
    return Action("p", START + timedelta(days=n), 330, n)


class Tests(unittest.TestCase):
    def test_offsets(self):
        for offset in (330, -480):
            r = game()
            def claim(minute):
                instant = START + timedelta(minutes=minute-offset)
                return r.daily_claim(Action("p", instant, offset, minute))
            self.assertEqual(claim(239)["changes"]["game_day"], "2025-12-31")
            self.assertEqual(claim(240)["changes"]["streak_day"], 2)
            self.assertEqual(claim(241)["reason"], "duplicate")
            self.assertEqual(r.wallet.balances["p"]["coins"], 250)

    def test_cycle(self):
        r = game()
        amounts = [r.daily_claim(day(i))["changes"]["wallet"] for i in range(8)]
        self.assertEqual(amounts, [{"coins": n} for n in (100,150,200,250,300,400)]
                         + [{"gems": 50}, {"coins": 100}])

    def test_misses(self):
        r = game()
        self.assertEqual([r.daily_claim(day(i))["changes"]["streak_day"]
                          for i in (0,2,4,5,8)], [1,2,1,2,1])
        for gap in (29,30):
            r = game()
            for i in [0,2] + list(range(3, gap+1)):
                r.daily_claim(day(i))
            self.assertEqual(r.daily_claim(day(gap+2))["changes"]["forgiven"], gap == 30)

    def test_thresholds(self):
        for n, rate in [(73,.006),(74,.066),(75,.126),(89,.966),(90,1.)]:
            upper = four_cutoff(rate)
            if n == 73:
                self.assertEqual(upper, .057)
            cases = [(math.nextafter(rate, 0), 5)]
            if n < 90:
                cases += [(rate,4),(math.nextafter(upper,0),4),(upper,3)]
            for value, stars in cases:
                r = game([value,.5])
                r.players["p"].pity["t"] = Pity(n-1)
                row = r.pull(A,"a","t")["audit"][0]
                self.assertEqual((row["effective_rate"],row["stars"]), (rate,stars))

    def test_batch(self):
        draws = [.999]*5 + [.5,0] + [.999]*5
        r, s = game(draws), game(draws)
        for g in (r,s):
            g.players["p"].pity["t"] = Pity(85,5)
        rows = r.pull(A,"a","t",10)["audit"]
        for _ in range(10):
            s.pull(A,"a","t")
        self.assertEqual([x["stars"] for x in rows], [3]*4+[5,5]+[3]*4)
        self.assertEqual(rows[4]["after"], dict(since_five=0,since_four_plus=0,
                                               guaranteed_featured=True))
        self.assertEqual((rows[5]["pull_number"],rows[5]["featured"]), (1,True))
        self.assertEqual(r.summary("p"),s.summary("p"))
        self.assertEqual(r.wallet.balances,s.wallet.balances)
        self.assertEqual(r.rng.draw(),s.rng.draw())
        for x,y in zip(rows,s.audit):
            self.assertEqual(dict(x,batch_index=1),y)

    def test_scope_and_four_floor(self):
        r = game([0,.8,.99,.99,0])
        r.pull(A,"a","t")
        r.players["p"].pity["t"].since_four_plus = 9
        row = r.pull(A,"b","t")["audit"][0]
        self.assertEqual((row["stars"],row["after"]["since_five"],
                          row["after"]["since_four_plus"]), (4,1,0))
        r.pull(A,"c","other")
        self.assertTrue(r.pull(A,"b","t")["audit"][0]["featured"])

    def test_failed_batch(self):
        for gems in (1599,1600):
            r = game([.9],gems)
            before = r.summary("p"),r.rng.checkpoint()
            if gems == 1599:
                self.assertEqual(r.pull(A,"a","t",10)["status"],"rejected")
            else:
                with self.assertRaises(IndexError):
                    r.pull(A,"a","t",10)
            self.assertEqual(before,(r.summary("p"),r.rng.checkpoint()))
            self.assertEqual(r.audit,[])
            self.assertEqual(r.wallet.balances["p"]["gems"],gems)

    def test_pass(self):
        r = game()
        self.assertEqual(r.earn_xp(A,"s",999)["changes"]["tier"],0)
        self.assertEqual(r.earn_xp(A,"s",1)["changes"]["tier"],1)
        self.assertEqual(r.claim_tier(A,"s","free",1)["status"],"ok")
        self.assertEqual(r.claim_tier(A,"s","free",1)["reason"],"duplicate")
        self.assertEqual(r.claim_tier(A,"s","premium",1)["reason"],"premium_required")
        r.earn_xp(A,"s",31000)
        last = day(59)
        self.assertEqual(r.purchase_pass(last,"s")["status"],"ok")
        self.assertEqual(r.purchase_pass(last,"s")["reason"],"already_owned")
        for i in range(1,33):
            self.assertEqual(r.claim_tier(last,"s","premium",i)["status"],"ok")
        self.assertEqual(r.wallet.balances["p"],{"coins":1,"gems":5428})
        self.assertEqual(r.claim_tier(last,"s","premium",33)["reason"],"locked_tier")
        self.assertEqual(r.earn_xp(last,"s",90000)["changes"]["tier"],50)
        self.assertEqual(r.claim_tier(last,"s","free",51)["reason"],"locked_tier")
        self.assertEqual(r.claim_tier(day(60),"s","free",2)["reason"],"inactive_season")
        self.assertEqual(r.summary("p")["seasons"]["other"]["xp"],0)
        self.assertTrue(r.summary("q")["seasons"]["s"]["premium"])

    def test_wallet_rejection(self):
        r = game()
        r.earn_xp(A,"s",1000)
        before = r.summary("p")
        r.wallet.apply = lambda player,delta: False
        for response in (r.daily_claim(A),r.purchase_pass(A,"s"),r.claim_tier(A,"s","free",1)):
            self.assertEqual(response["reason"],"wallet")
        self.assertEqual(before,r.summary("p"))

    def test_replay(self):
        def replay():
            r = game()
            r.daily_claim(A)
            r.earn_xp(A,"s",1000)
            r.claim_tier(A,"s","free",1)
            for i,p in enumerate(["p","q","p"],2):
                r.pull(Action(p,START,330,i),"a","t")
            self.assertEqual([x["pull_number"] for x in r.audit],[1,1,2])
            self.assertEqual([x["position"] for x in r.audit],[2,3,4])
            self.assertEqual(len(set(x["rarity_draw"] for x in r.audit)),3)
            self.assertEqual(r.summary("p")["pity"]["t"],r.audit[-1]["after"])
            return json.dumps([r.summary("p"),r.summary("q"),r.wallet.balances,r.audit])
        self.assertEqual(replay(),replay())


if __name__ == "__main__":
    unittest.main()
