# Implementation decision log

These entries describe the choices in the current implementation and why they were made.

1. Replay commands in file order so equal timestamps and interleaved players consume a reproducible random stream.
2. Compare timestamps per player so a later command for another player can legitimately carry an earlier time.
3. Advance the player clock only on accepted or flagged actions so rejecting a future action cannot block a valid earlier one.
4. Settle energy lazily with whole 360-second ticks and retain the remainder so frequent commands do not slow regeneration.
5. Restart the energy interval when spending crosses below 120 so time spent above the regeneration cap cannot accrue.
6. Apply a command to a working copy of one player so rejected actions cannot partially update the wallet or progression.
7. Charge the level attempt before checking its result so early failures can refund five energy and flagged completions still pay the attempt cost.
8. Count flags in left-open, right-closed windows so an event exactly one window old expires before the current event is counted.
9. Count a completion that violates both speed and frequency once so one attempt contributes at most one flag toward a freeze.
10. Use local midnight for conversion quota and local 04:00 for daily claims so each limit follows its own day boundary.
11. Share one replay-wide RNG so checks for funds, time and freezes can reject a pull without shifting the next player's result.
12. Evaluate ten-pulls as sequential rolls with one upfront debit and an RNG checkpoint so batch failure can restore the stream and wallet.
13. Keep rarity counters and featured guarantees per player and banner type so switching banners of the same type preserves both histories.
14. Preserve the base ratio of four-star to three-star outcomes after assigning five-star probability so both lower rarities remain possible during soft pity.
15. Track free and premium claims separately so purchasing a pass later unlocks earned premium tiers without duplicating free rewards.
16. Emit both lifetime pull number for the banner type and current pity-cycle number so a five-star reset can be traced across batches.
17. Use the applicable business-rule ID for invalid action payloads and the input code `INPUT` for malformed envelopes so the ledger identifies the failing check.
