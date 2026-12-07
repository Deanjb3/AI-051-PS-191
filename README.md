# PS-191 replay engine

Run the two-player example from this directory with Python 3.11 or newer. Both output paths are overwritten on a successful replay.

```powershell
python replay.py --players examples/players.json --catalog examples/catalog.json --rng examples/rng.json --actions examples/actions.jsonl --ledger ledger.jsonl --gacha gacha.jsonl
python -B -m unittest -v
```

## Replay files

The examples define the local file format. The official season and expected outputs were unavailable when this interface was implemented.

- `players.json` lists players in final-ledger order. Each registration has a unique string ID, a fixed UTC offset in minutes, and whole starting balances. The optional `premium_seasons` array lists owned passes. An optional offset-aware `start_time` anchors regeneration and sets the earliest valid action time.
- `catalog.json` defines each level's minimum duration in seconds and completion rewards, the gem amount for each purchased pack, the pity type for each banner, and the dates, gem price and per-track rewards for each season. Reward objects accept whole, nonnegative amounts of energy, coins and gems.
- `rng.json` supplies either an integer `seed` for Python's `random.Random` or an array of numeric `draws` in [0, 1). The stream is shared across players. A depleted scripted stream terminates the replay with the action position.
- `actions.jsonl` contains one JSON object per nonblank line. Each has `player_id`, an offset-aware ISO timestamp, `type`, and an optional `payload` object. Positions start at 1. Malformed JSON stops the replay with its source line. A parsed command with invalid fields produces a rejected action.

The example command file exercises all eight action types. A `play_level` command records one attempt at its action timestamp, including `level`, `outcome` (`complete` or `fail`) and `duration_seconds`. A `convert` command provides `from`, `to` and a positive gem `amount`. A `buy_gems` command represents a confirmed purchase and credits the catalog `pack`.

`daily_claim` requires no payload. A `pull` requests a `banner` and a `count` of 1 or 10. Season actions take a `season` ID. An `earn_xp` also takes a positive `amount`, and a `claim_tier` takes its `track` and `tier`.

## Snapshots and timing choices

- Each action produces a ledger row with its input position, disposition, rule IDs, reasons and committed player snapshot. An unknown player has a null snapshot. Rejection preserves the last committed state and clock. A flagged completion commits its attempt cost and flag. Both abuse predicates produce one flag for that completion.
- Without a start time, the first committed action starts the energy clock. Subsequent actions preserve partial ticks below 120. A final snapshot uses the player's last committed action time.
- The failure refund includes exactly 30 seconds. Conversions reset at local midnight. Daily claims reset at 04:00 local time. A forgiven miss advances one streak position, and another forgiveness becomes available 30 game days later.
- Completion and flag windows exclude the left endpoint and include the current instant. Flagged completions count toward the completion limit. The freeze starts on the third flag and ends exactly 24 hours later. While frozen, all supported economy actions are rejected.
- The gacha log contains one row per committed pull in global processing order. Pull numbers and pity counters belong to the player and banner type. A rarity draw is consumed even at hard pity. A 5-star consumes a featured draw only when the featured result is unguaranteed. Soft pity preserves the relative 4-star and 3-star odds among non-5-star results. The effective 5-star rate is an integer in basis points.
- Seasons include their start instant and exclude their end instant. Claims and ownership remain in the historical ledger after expiry.

## Reward handler interface

`Engine(players, catalog, rng, adapter=Rewards)` constructs the reward adapter once per replay. The adapter exposes its action names, initializes progression with `register(owned)`, validates payloads through `validate(action, data)`, and handles them through `apply(action, data, player, now, position)`. The working player supplies the ID, UTC offset, settled wallet and progression state. Its wallet exposes `credit` and `debit_gems`.

Handlers return an `Outcome` with status, rule IDs, reasons and ordered audit rows. The engine publishes the working state for accepted and flagged outcomes. A handler can reject by returning a rejected outcome or raising `Rejected`. Implementations must validate eligibility and funding before drawing, and restore the shared stream if a batch cannot finish. Progression implements `summary()` for ledger snapshots.
