"""Small local replay with illustrative season data."""
import json
from datetime import datetime, timedelta, timezone
if __package__:
    from .rewards import Action, Draws, MemoryWallet, Rewards, Season
else:
    from rewards import Action, Draws, MemoryWallet, Rewards, Season


def main():
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    season = Season(start, start + timedelta(days=31), {"gems": 100}, {
        "free": {1: {"coins": 50}}, "premium": {1: {"gems": 20}}})
    wallet = MemoryWallet({"alex": {"gems": 1800}})
    game = Rewards(wallet, Draws(191), {"winter": season})
    game.register("alex")

    def action(i):
        return Action("alex", start + timedelta(minutes=i), 330, i)

    results = [
        game.daily_claim(action(1)),
        game.earn_xp(action(2), "winter", 1000),
        game.claim_tier(action(3), "winter", "free", 1),
        game.purchase_pass(action(4), "winter"),
        game.claim_tier(action(5), "winter", "premium", 1),
        game.pull(action(6), "winter-banner", "event", 10),
    ]
    print(json.dumps(dict(actions=results, balances=wallet.balances,
                          ledger=game.summary("alex")), indent=2))


if __name__ == "__main__":
    main()
