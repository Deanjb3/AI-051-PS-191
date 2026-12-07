# PS-191 · Person 2 rewards

Run from this folder with Python 3.11 or newer. No packages are required.

```powershell
python -m unittest -v
python demo.py
```

The demo uses sample prices and rewards. It prints six action results, including ten ordered pull rows, followed by balances and the player ledger.

## Connecting Person 1's engine

Create one Rewards(wallet, rng, seasons, players=working_players) per replay. Supply a shared Draws(seed), or an adapter implementing draw(), checkpoint() and restore(). For controlled tests use Draws(script=[...]). Provide seasons keyed by ID, with aware start and end instants, a price map, and free and premium reward maps keyed by integer tier.

Call register(player, premium_seasons) once per new player. The engine handles parsing, registration checks, clock order, freezes and final serialization. Dispatch accepted actions sequentially with Action(player, instant, offset_minutes, position). Pass an aware instant and signed offset in minutes.

| Handler | Additional arguments |
| --- | --- |
| daily_claim | None |
| pull | banner, banner_type, count (1 or 10) |
| earn_xp | season, amount |
| purchase_pass | season |
| claim_tier | season, track, tier |

Each result includes status, reason, rules, changes and audit. Use summary(player) for the ledger and game.audit for the combined log. Treat returned rows as read-only. Expired claims remain visible as history. The cutoff blocks further awards.

Adapt wallet.apply(player, delta) to the engine's checked operations. Apply all signed amounts together and return False without mutation on rejection. Use the same working transaction for wallet and progression, then persist both together. The in-memory example assumes sequential execution. If a draw fails after debit, the adapter must accept the reversing credit. Discard the working transaction on an exception.

## Decisions awaiting official fixtures

- A forgiven miss advances one streak position. The next forgiveness is available 30 game days after the forgiving claim.
- The default stream uses Python random.Random. Each pull consumes a rarity draw, including forced pulls. A non-guaranteed five-star consumes another draw, with values below 0.5 featured.
- Five-stars occupy the bottom interval. The remaining probability is split in the original 51 to 943 ratio. This permits the specified three-star on pull 89. Override cutoff(rate) to change the upper four-star threshold.
- Pity and featured guarantees follow player and banner type. Pull number counts within the five-star cycle. Sequence and batch index start at one. Input position is preserved.
- Seasons include the start and exclude the end. Prices and rewards use integer wallet units. Outcomes identify rarity and featured status. No item catalog or item selection rules were provided.

The [replay adapter](../rewards.py) connects these handlers to the [shared engine](../replay.py). The two-player example exercises the combined CLI. Comparison against the official season and evaluator output is pending availability of those files.
