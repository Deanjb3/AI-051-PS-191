"""PS-191 progression handlers. One Rewards instance per ordered replay."""
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Protocol
import random

Reward = dict[str, int]
DAILY = (100, 150, 200, 250, 300, 400)
GACHA = ("BR-04", "BR-05", "BR-06", "BR-07")


class Wallet(Protocol):
    def apply(self, player: str, delta: Reward) -> bool:
        """Atomically apply signed amounts, leaving balances unchanged on failure."""
        ...


class MemoryWallet:
    def __init__(self, balances):
        self.balances = balances

    def apply(self, player, delta):
        updated = self.balances.get(player, {}).copy()
        for key, amount in delta.items():
            updated[key] = updated.get(key, 0) + amount
            if updated[key] < 0:
                return False
        self.balances[player] = updated
        return True


class Draws:
    """Uniform [0,1) stream with checkpoints for failed batches."""
    def __init__(self, seed=None, *, script=None):
        if seed is None and script is None:
            raise ValueError("Supply a replay seed or scripted draws")
        self.random = random.Random(seed)
        self.script = tuple(script) if script is not None else None
        self.index = 0

    def draw(self):
        value = (self.random.random() if self.script is None
                 else self.script[self.index])
        if not 0 <= value < 1:
            raise ValueError("Draw outside [0,1)")
        self.index += 1
        return value

    def checkpoint(self):
        return self.index, self.random.getstate()

    def restore(self, checkpoint):
        self.index, state = checkpoint
        self.random.setstate(state)


@dataclass(frozen=True)
class Action:
    player: str
    instant: datetime
    offset_minutes: int
    position: int

    def __post_init__(self):
        if self.instant.utcoffset() is None:
            raise ValueError("Action requires a timezone-aware instant")


@dataclass(frozen=True)
class Season:
    start: datetime
    end: datetime
    price: Reward
    rewards: dict[str, dict[int, Reward]]

    def __post_init__(self):
        if (self.start.utcoffset() is None or self.end.utcoffset() is None
                or self.start >= self.end):
            raise ValueError("Invalid season interval")
        for amounts in [self.price, *(r for tiers in self.rewards.values()
                                      for r in tiers.values())]:
            if any(type(n) is not int or n < 0 for n in amounts.values()):
                raise ValueError("Expected nonnegative integer amounts")


@dataclass
class Pass:
    xp: int = 0
    premium: bool = False
    claimed: dict = field(default_factory=lambda: {"free": set(), "premium": set()})

    @property
    def tier(self):
        return min(50, self.xp // 1000)

    def summary(self):
        return dict(xp=self.xp, tier=self.tier, premium=self.premium,
                    claimed={k: sorted(v) for k, v in self.claimed.items()})


@dataclass
class Pity:
    since_five: int = 0
    since_four_plus: int = 0
    guaranteed_featured: bool = False


@dataclass
class Player:
    last_day: date | None = None
    streak: int = 0
    forgiven: date | None = None
    pity: dict[str, Pity] = field(default_factory=dict)
    passes: dict[str, Pass] = field(default_factory=dict)


def result(rules, error=None, *, audit=(), **changes):
    return dict(status="rejected" if error else "ok", reason=error,
                rules=list(rules), changes=changes, audit=list(audit))


def five_rate(number):
    return 1.0 if number >= 90 else (6 + 60 * max(0, number - 73)) / 1000


def four_cutoff(rate):
    # Preserve the base 4:3 ratio in the probability left after five-star pity.
    return round(rate + (1 - rate) * 51 / 994, 15)


def roll(pity, rng, cutoff):
    before = asdict(pity)
    number = pity.since_five + 1
    rate = five_rate(number)
    threshold = cutoff(rate)
    draw = rng.draw()
    featured = feature_draw = None
    if draw < rate:
        stars = 5
        if pity.guaranteed_featured:
            featured = True
        else:
            feature_draw = rng.draw()
            featured = feature_draw < 0.5
        pity.guaranteed_featured = not featured
    elif pity.since_four_plus >= 9 or draw < threshold:
        stars = 4
    else:
        stars = 3
    pity.since_five = 0 if stars == 5 else number
    pity.since_four_plus = 0 if stars >= 4 else pity.since_four_plus + 1
    return dict(pull_number=number, effective_rate=rate, stars=stars,
                featured=featured, before=before, after=asdict(pity),
                rarity_draw=draw, four_cutoff=threshold, featured_draw=feature_draw)


class Rewards:
    def __init__(self, wallet: Wallet, rng, seasons=None, *, players=None,
                 cutoff: Callable = four_cutoff, audit=None):
        self.wallet, self.rng = wallet, rng
        self.seasons = seasons or {}
        self.players = {} if players is None else players
        self.cutoff = cutoff
        self.audit = [] if audit is None else audit

    def register(self, player, premium_seasons=()):
        owned = set(premium_seasons)
        if player in self.players or owned.difference(self.seasons):
            raise ValueError("Duplicate player or unknown premium season")
        self.players[player] = Player(passes={
            key: Pass(premium=key in owned) for key in self.seasons})

    def summary(self, player):
        p = self.players[player]
        return dict(streak_day=p.streak,
                    last_day=p.last_day.isoformat() if p.last_day else None,
                    last_forgiveness=p.forgiven.isoformat() if p.forgiven else None,
                    pity={k: asdict(v) for k, v in p.pity.items()},
                    seasons={k: v.summary() for k, v in p.passes.items()})

    def daily_claim(self, a):
        rules = ("BR-03",)
        p = self.players[a.player]
        local = a.instant.astimezone(timezone(timedelta(minutes=a.offset_minutes)))
        day = (local - timedelta(hours=4)).date()
        gap = (day - p.last_day).days if p.last_day else None
        if gap is not None and gap <= 0:
            return result(rules, "duplicate" if gap == 0 else "out_of_order")
        forgive = gap == 2 and (p.forgiven is None or (day - p.forgiven).days >= 30)
        streak = p.streak % 7 + 1 if gap == 1 or forgive else 1
        credit = {"gems": 50} if streak == 7 else {"coins": DAILY[streak - 1]}
        if not self.wallet.apply(a.player, credit):
            return result(rules, "wallet")
        p.last_day, p.streak = day, streak
        if forgive:
            p.forgiven = day
        return result(rules, game_day=day.isoformat(), streak_day=streak,
                      forgiven=forgive, wallet=credit)

    def pull(self, a, banner, banner_type, count=1):
        if type(count) is not int or count not in (1, 10):
            return result(("BR-07",), "invalid_count")
        p = self.players[a.player]
        pity = replace(p.pity.get(banner_type, Pity()))
        checkpoint = self.rng.checkpoint()
        cost = 160 * count
        if not self.wallet.apply(a.player, {"gems": -cost}):
            return result(("BR-07",), "wallet")
        rows = []
        try:
            for i in range(count):
                rows.append(dict(player=a.player, banner=banner, banner_type=banner_type,
                                 position=a.position, batch_index=i + 1,
                                 sequence=len(self.audit) + i + 1,
                                 **roll(pity, self.rng, self.cutoff)))
        except Exception:
            self.rng.restore(checkpoint)
            if not self.wallet.apply(a.player, {"gems": cost}):
                raise RuntimeError("Failed to restore pull debit")
            raise
        p.pity[banner_type] = pity
        self.audit.extend(rows)
        return result(GACHA, audit=rows, banner_type=banner_type,
                      pity=asdict(pity), wallet={"gems": -cost})

    def _active(self, a, season):
        config = self.seasons.get(season)
        if config and config.start <= a.instant < config.end:
            return self.players[a.player].passes[season]
        return None

    def earn_xp(self, a, season, amount):
        state = self._active(a, season)
        if state is None:
            return result(("BR-08",), "inactive_season")
        if type(amount) is not int or amount <= 0:
            return result(("BR-08",), "invalid_xp")
        state.xp += amount
        return result(("BR-08",), season=season, xp=state.xp, tier=state.tier)

    def purchase_pass(self, a, season):
        state = self._active(a, season)
        if state is None:
            return result(("BR-08",), "inactive_season")
        if state.premium:
            return result(("BR-08",), "already_owned")
        delta = {k: -v for k, v in self.seasons[season].price.items()}
        if not self.wallet.apply(a.player, delta):
            return result(("BR-08",), "wallet")
        state.premium = True
        return result(("BR-08",), season=season, premium=True, wallet=delta)

    def claim_tier(self, a, season, track, tier):
        rules = ("BR-08",)
        state = self._active(a, season)
        if state is None:
            return result(rules, "inactive_season")
        if track not in state.claimed:
            return result(rules, "invalid_track")
        if type(tier) is not int or not 1 <= tier <= state.tier:
            return result(rules, "locked_tier")
        if track == "premium" and not state.premium:
            return result(rules, "premium_required")
        if tier in state.claimed[track]:
            return result(rules, "duplicate")
        reward = self.seasons[season].rewards.get(track, {}).get(tier)
        if reward is None:
            return result(rules, "missing_reward")
        credit = reward.copy()
        if not self.wallet.apply(a.player, credit):
            return result(rules, "wallet")
        state.claimed[track].add(tier)
        return result(rules, season=season, track=track, tier=tier, wallet=credit)
