# Person 1 — Replay engine, wallet and player safety

**PS-191 implementation plan.** Own the command-line entry point, player registration, action processing, balances, level play, abuse checks and player ledger. [Person 2](PERSON_2_REWARDS.md) owns daily claims, gacha and season progression.

## Review the Person 1 contribution

The [replay engine](replay.py) owns the action clock, level attempts, freeze windows, conversion quota and ledger commits. The [wallet](economy.py) settles energy and applies checked balance changes for both the engine and reward handlers.

Run `python -B -m unittest -v test_replay` from the repository root. In the [example ledger](ledger.jsonl), positions 8 through 10 show three flagged attempts and their six-energy costs. Position 11 records the frozen pull. The [pull audit](gacha.jsonl) begins at position 12, when player B uses the first draw.

## Implement the replay path

1. Read the player, RNG and action files. Register each player's ID, fixed timezone offset, starting energy, coins, gems and pass ownership. Initialize Person 2's player state with the supplied ownership. Send the supplied RNG input to Person 2's adapter once per replay.
2. Parse each action into an input position, player ID, timestamp, action type and payload. Preserve file order across players, including ties. Validate required fields, player IDs, action types, amounts and catalog references before any debit or random draw.
3. Apply the player's timestamp and freeze checks before materializing energy or invoking a handler. Use the action timestamp for all game calculations. Read level minimum durations, rewards and gem purchase amounts from the supplied inputs or catalog.
4. Give the handler a working player state with energy settled at the action instant. Apply balance changes, feature state and output records together. Distinguish accepted, rejected and flagged outcomes. A flagged completion must retain its flag even when it earns zero rewards.
5. Print the player ledger in the required format, including ending balances, streak day, pity counters and season claims. Route Person 2's audit rows to the gacha output in pull order. Match field order, numeric formatting and snapshot semantics against the supplied expected outputs.

## Implement and test the engine rules

| Rule | Behavior | Tests |
|---|---|---|
| BR-01 · Energy | Below 120, add one energy per complete 360 seconds. Preserve partial progress between actions. Discard banked time when reaching the cap. Rewards and purchases may raise energy to 999. Start a fresh regeneration interval when spending takes energy from at least 120 to below 120. | At 119 energy, a 50-energy reward before the next tick gives 169. Stay at 169 through an idle interval. Spend down to 119 and verify the next point arrives after a full 360 seconds. Check overflow at 999 and partial ticks across multiple actions. |
| BR-02 · Levels | Require 6 energy upfront. Charge 6 for the attempt and refund 5 for a qualifying failure within 30 seconds. Apply completion rewards only after the abuse checks. | Starting at 5 rejects the attempt. Starting at 6 permits it. Compare failures lasting 29, 30 and 31 seconds and reconcile the net charge. |
| BR-09 · Conversion | Exchange whole gems for coins at 1 to 10. Track cumulative gems converted per player and conversion day, capped at 5,000. Validate direction, funds and quota before debiting. Implement gem purchases as a separate wallet operation. | Convert 4,999 then 1, then reject another 1. Check the daily reset, insufficient gems, reverse conversion, and that buying gems does not consume conversion quota. |
| BR-10 · Anti-exploit | Track completion timestamps per player. Flag a completion when it is the 31st or later in a rolling ten-minute window or is faster than the level minimum. Suppress all completion rewards. Track flags over 24 hours and freeze the economy for 24 hours on the third flag. | Compare completions 30 and 31 and durations just below and exactly at the minimum. Exercise overlapping predicates, rolling-window boundaries, the third flag, a frozen pull and the first eligible action after expiry. |
| BR-11 · Clock order | Reject a timestamp earlier than the player's previous applicable action before changing balances or consuming RNG. Equal timestamps execute in file order. | Interleave players A and B. An older timestamp can be valid for B and invalid for A. Verify that rejecting A's action preserves balances and the next RNG draw. |

## Interface with Person 2

- Supply the player ID, fixed offset, action instant, validated payload, working player state and wallet operations. Expose credits for coins, gems and energy plus a checked gem debit. Keep the cap and energy-anchor logic in the wallet so daily, level and tier rewards behave consistently.
- Dispatch daily claim, pull, pass purchase, earn-XP and tier-claim actions to Person 2. Accept status, applicable rule IDs, feature-state changes and ordered audit rows from those handlers. Publish the changes only for the appropriate outcome.
- Resolve unspecified input and boundary details against the official examples, including initial energy anchor, conversion-day boundary, rejected-action clock behavior, flagged level costs, window endpoints and whether flagged completions count toward subsequent limits.

## End-to-end acceptance

Run a two-player command file containing every action type. Include a frozen pull, an unaffordable ten-pull and a later valid pull to detect accidental RNG consumption. Replay identical files twice and compare both outputs byte for byte. On the supplied 8,000-action season, compare the 10 visible player ledgers and 3 visible gacha logs against their expected files. For a mismatch, identify the earliest differing action or pull.
