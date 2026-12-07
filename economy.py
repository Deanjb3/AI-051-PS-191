"""Shared validation, time and wallet operations for replay handlers."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone


class InvalidInput(ValueError):
    """An invalid registration, catalog entry, action or RNG stream."""


class Rejected(Exception):
    """An action that cannot commit."""

    def __init__(self, reason, *rules):
        super().__init__(reason)
        self.rules = rules


@dataclass
class Outcome:
    status: str
    rules: list[str]
    reasons: list[str] = field(default_factory=list)
    audits: list[dict] = field(default_factory=list)


def mapping(value, name):
    if not isinstance(value, dict):
        raise InvalidInput(f"{name} must be an object")
    return value


def key(value, name):
    if not isinstance(value, str) or not value.strip():
        raise InvalidInput(f"{name} must be a nonempty string")
    return value


def integer(value, name, low=0, high=None):
    if type(value) is not int or value < low or (high is not None and value > high):
        raise InvalidInput(f"invalid {name}")
    return value


def instant(value):
    try:
        dt = datetime.fromisoformat(key(value, "timestamp"))
        if dt.utcoffset() is None:
            raise InvalidInput("timestamp requires a UTC offset")
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise InvalidInput("invalid timestamp with UTC offset") from exc


def utc_text(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def reward(value):
    value = mapping(value, "reward")
    if value.keys() - {"energy", "coins", "gems"}:
        raise InvalidInput("unknown reward currency")
    return {name: integer(amount, name) for name, amount in value.items()}


TICK = timedelta(seconds=360)


@dataclass
class Wallet:
    energy: int
    coins: int
    gems: int
    anchor: datetime | None = None

    def settle(self, now):
        if self.energy >= 120 or self.anchor is None:
            self.anchor = now
            return
        ticks = (now - self.anchor) // TICK
        self.energy = min(120, self.energy + ticks)
        self.anchor = now if self.energy == 120 else self.anchor + ticks * TICK

    def change_energy(self, amount, now):
        total = self.energy + amount
        if total < 0:
            raise Rejected("insufficient energy", "BR-02")
        if self.energy >= 120 or total >= 120:
            self.anchor = now
        self.energy = min(999, total)

    def credit(self, amounts, now):
        self.coins += amounts.get("coins", 0)
        self.gems += amounts.get("gems", 0)
        self.change_energy(amounts.get("energy", 0), now)

    def debit_gems(self, amount, rule):
        if self.gems < amount:
            raise Rejected("insufficient gems", rule)
        self.gems -= amount

    def balances(self):
        return {"energy": self.energy, "coins": self.coins, "gems": self.gems}
