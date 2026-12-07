"""Default implementation of the progression handler interface."""

from dataclasses import dataclass, field
from datetime import date, timedelta
import random

from economy import InvalidInput, Outcome, Rejected, instant, integer, key, mapping, reward


class StreamExhausted(ValueError):
    pass


class ReplayRng:
    def __init__(self, spec):
        mapping(spec, "rng")
        self.index = 0
        self.source = None
        self.draws = None
        if set(spec) == {"seed"} and type(spec["seed"]) is int:
            self.source = random.Random(spec["seed"])
        elif set(spec) == {"draws"} and isinstance(spec["draws"], list):
            self.draws = spec["draws"]
            if any(type(v) not in (int, float) or not 0 <= v < 1 for v in self.draws):
                raise InvalidInput("draws must be numbers in [0, 1)")
        else:
            raise InvalidInput("rng requires an integer seed or an array of draws")

    def draw(self):
        if self.source is not None:
            return self.source.random()
        if self.index == len(self.draws):
            raise StreamExhausted("scripted RNG exhausted")
        self.index += 1
        return self.draws[self.index - 1]

    def checkpoint(self):
        return self.source.getstate() if self.source else self.index

    def restore(self, checkpoint):
        if self.source:
            self.source.setstate(checkpoint)
        else:
            self.index = checkpoint


@dataclass
class Pity:
    since_five: int = 0
    since_four: int = 0
    guaranteed_featured: bool = False
    pulls: int = 0


@dataclass
class SeasonState:
    premium: bool = False
    xp: int = 0
    free_claims: set = field(default_factory=set)
    premium_claims: set = field(default_factory=set)


@dataclass
class Progress:
    last_day: date | None = None
    forgiven: date | None = None
    streak: int = 0
    pity: dict = field(default_factory=dict)
    seasons: dict = field(default_factory=dict)

    def summary(self):
        return {
            "streak_day": self.streak,
            "pity": {name: vars(p).copy() for name, p in sorted(self.pity.items())},
            "seasons": {
                name: {"xp": s.xp, "premium": s.premium, "free_claims": sorted(s.free_claims),
                       "premium_claims": sorted(s.premium_claims)}
                for name, s in sorted(self.seasons.items())
            },
        }


class Rewards:
    actions = {"daily_claim", "pull", "buy_pass", "earn_xp", "claim_tier"}

    def __init__(self, catalog, rng):
        self.rng = ReplayRng(rng)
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
                for tier, amounts in mapping(rows, "tier rewards").items():
                    if tier not in {str(i) for i in range(1, 51)}:
                        raise InvalidInput("invalid tier number in catalog")
                    tiers[track, int(tier)] = reward(amounts)
            self.seasons[name] = (start, end, integer(spec.get("pass_cost_gems"), "pass cost"), tiers)

    def register(self, owned):
        if not isinstance(owned, list) or any(type(s) is not str or s not in self.seasons for s in owned):
            raise InvalidInput("invalid premium_seasons")
        return Progress(seasons={name: SeasonState(name in owned) for name in self.seasons})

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
            if (key(data.get("track"), "track"), tier) not in self.seasons[season][3]:
                raise InvalidInput("unknown tier reward")

    def apply(self, action, data, player, now, position):
        state = player.progress
        if action == "daily_claim":
            day = (now + player.offset - timedelta(hours=4)).date()
            gap = (day - state.last_day).days if state.last_day else None
            if gap == 0:
                raise Rejected("daily reward already claimed", "BR-03")
            forgive = gap == 2 and (state.forgiven is None or (day - state.forgiven).days >= 30)
            if forgive:
                state.forgiven = day
            state.streak = state.streak % 7 + 1 if gap == 1 or forgive else 1
            state.last_day = day
            daily = (100, 150, 200, 250, 300, 400, 50)
            currency = "gems" if state.streak == 7 else "coins"
            player.wallet.credit({currency: daily[state.streak - 1]}, now)
            return Outcome("accepted", ["BR-03"])
        if action == "pull":
            return self.pull(data, player, position)
        season = data["season"]
        start, end, price, tiers = self.seasons[season]
        if not start <= now < end:
            raise Rejected("season inactive", "BR-08")
        s = state.seasons[season]
        if action == "earn_xp":
            s.xp += data["amount"]
        elif action == "buy_pass":
            if s.premium:
                raise Rejected("pass already owned", "BR-08")
            player.wallet.debit_gems(price, "BR-08")
            s.premium = True
        else:
            track, tier = data["track"], data["tier"]
            if tier > s.xp // 1000 or (track == "premium" and not s.premium):
                raise Rejected("tier locked", "BR-08")
            claims = s.premium_claims if track == "premium" else s.free_claims
            if tier in claims:
                raise Rejected("tier already claimed", "BR-08")
            player.wallet.credit(tiers[track, tier], now)
            claims.add(tier)
        return Outcome("accepted", ["BR-08"])

    def pull(self, data, player, position):
        count, banner = data["count"], data["banner"]
        player.wallet.debit_gems(160 * count, "BR-07")
        p = player.progress.pity.setdefault(self.banners[banner], Pity())
        rows = []
        checkpoint = self.rng.checkpoint()
        try:
            for _ in range(count):
                cycle = p.since_five + 1
                rate = 10000 if cycle >= 90 else 60 + 600 * max(0, cycle - 73)
                # Preserve the base 4:3 odds among the outcomes left after 5-star pity.
                four_cutoff = (rate * 9940 + (10000 - rate) * 510) / 99400000
                roll = self.rng.draw()
                featured = None
                if roll < rate / 10000:
                    stars = 5
                    featured = p.guaranteed_featured or self.rng.draw() < 0.5
                    p.guaranteed_featured = not featured
                elif p.since_four >= 9 or roll < four_cutoff:
                    stars = 4
                else:
                    stars = 3
                p.since_five = 0 if stars == 5 else cycle
                p.since_four = 0 if stars >= 4 else p.since_four + 1
                p.pulls += 1
                rows.append({"position": position, "player_id": player.id, "banner": banner,
                             "pull": p.pulls, "cycle": cycle, "five_star_rate_bp": rate,
                             "stars": stars, "featured": featured})
        except StreamExhausted:
            self.rng.restore(checkpoint)
            raise
        rules = ["BR-04", "BR-05", "BR-07"]
        if any(row["stars"] == 5 for row in rows):
            rules.insert(2, "BR-06")
        return Outcome("accepted", rules, audits=rows)
