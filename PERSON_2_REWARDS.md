# Person 2 — Daily rewards, gacha and season pass

**PS-191 implementation plan.** Own the player progression state, daily claims, seeded RNG adapter, pity and featured guarantees, pull audit records and season-pass actions. [Person 1](PERSON_1_ENGINE.md) owns file parsing, clock and freeze checks, wallet operations and final output.

## Daily rewards · BR-03

- Store the last claimed game day, streak position and last forgiveness day per player. Compute the game day as the calendar date of the player's local timestamp minus four hours.
- Reject duplicate claims on the same game day. Advance consecutive claims through the seven-day cycle. Award 100, 150, 200, 250, 300 and 400 coins on days 1–6 and 50 gems on day 7. The next consecutive claim restarts the cycle.
- Forgive one skipped day once per 30 days. Reset to day 1 after two or more skipped days, or after another single-day miss while forgiveness is unavailable. Commit the wallet credit and streak update together.
- **Verify** claims at 03:59 and 04:00 local time in different offsets, a duplicate after 04:00, the day-7 rollover, two separate one-day misses within 30 days, and two consecutive missed days. Confirm the awarded streak position after forgiveness and the exact 30-day boundary with the official examples.

## Gacha and pull audit · BR-04 through BR-07

| Rule | Implementation |
|---|---|
| BR-04 · Base rates | Create one replay-wide RNG adapter from the supplied input. Use it for all players in action order. Map draws to 5-star at 0.6%, 4-star at 5.1% and otherwise 3-star before pity adjustments. Allow scripted draws in tests. |
| BR-05 · Pity | Per player and banner type, track pulls since a 5-star and pulls since a 4-star or better. Count the current pull before calculating its rate. Use 6.6% on pull 74 under the stated six-percentage-point increase, then add six points per pull through 89. Guarantee a 5-star on pull 90. On the tenth pull since a 4-star or better, guarantee at least a 4-star. A 5-star satisfies both guarantees. Reset only the counters satisfied by the outcome. |
| BR-06 · Featured item | Store a featured-guarantee flag separately from the rarity counters. For a 5-star, resolve the 50/50 unless the flag is set. An off-featured result sets the flag. A featured result clears it. Lower rarities preserve it. |
| BR-07 · Cost and batching | Use Person 1's checked wallet debit for 160 gems per single or 1,600 per ten-pull. Check the full cost before consuming a draw. Run the same single-pull transition ten times, carrying state between pulls and emitting one audit row per result. |

For each pull, return its pull number, effective rate used and outcome. Retain the player, banner, input position and counter values internally so a mismatch can be traced. Match the evaluator's RNG algorithm, draw mapping, consumption on forced outcomes, 4-star probability during soft pity, featured-guarantee scope and audit numbering to supplied examples.

**Verify with controlled draws**

- Exercise pulls 73, 74, 75, 89 and 90. Test both sides of each rarity threshold. Switch between banners of the same type and check that pity carries over.
- Start a ten-pull after 85 pulls without a 5-star and five pulls without a 4-star or better. Script four 3-stars. The fifth pull in the batch reaches both guarantees at 90. Expect one 5-star and both rarity counters reset.
- Make that 5-star off-featured. Script another 5-star on the very next pull. Its cycle number is 1 and its featured result is guaranteed.
- Compare a funded ten-pull with ten uninterrupted singles from identical state, including the next draw. Reject a ten-pull with 1,599 gems and verify zero audit rows and unchanged pity and RNG state.

## Season pass · BR-08

- Store XP, premium ownership and claimed tier numbers for each track by player and season. Initialize ownership from registration. Obtain season boundaries, tier rewards and pass purchase terms from the supplied data.
- Implement XP earning and compute the highest reached tier as the lesser of 50 and the whole number of 1,000-XP increments. Check season, reached tier, track, ownership and duplicate status before awarding a claim.
- On purchase, unlock premium claims for every reached tier. Keep free and premium claims independent. Credit the configured tier reward and mark its track/tier pair claimed together. Expire unclaimed rewards at season end.
- **Verify** 999 and 1,000 XP, the tier-50 ceiling, duplicate claims and free and premium claims at the same tier. Buy premium on the last season day at 32,000 XP. Check premium tiers 1–32 become eligible, tier 33 stays locked, and an unclaimed reached tier expires at the configured cutoff.

## Interface with Person 1

Expose handlers for daily claim, single/ten-pull, pass purchase, earn-XP and tier claim. Use the engine's action instant, player offset and working state for every calculation. Return status, applicable rule IDs, progression changes and ordered pull audit rows. Provide a player summary containing streak day, pity counters and season tier claims for the ledger. Cross-check these fields and the pull log during the shared end-to-end replay.
