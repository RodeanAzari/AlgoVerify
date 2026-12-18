# 0064 — Faster trials: a quicker LEAN conversion and extra runs side by side

Date: 2026-12-18. Status: accepted (owner chose "speed up a full trial", 18 Dec). Follows 0053 point 4.

**Measured first** (real NQ development snapshot, 5.44M bars, June 2010 to November 2023; this machine: 16 cores, 31 GB for WSL). A full NQ trial makes 158 LEAN runs and converts data 106 times (the trial, 2 look-ahead cuts, 3 known-answer cases, 100 permuted markets; the 50-point grid and 2 neighbours reuse the trial's data). Per run: LEAN about 83 s with the strategy trading the whole window, conversion 34 s, a permutation 3.6 s. One at a time that is about 3.6 h of LEAN and 1 h of conversion.

**Not done: narrowing conversion to the tested window** (0053 point 4). The owner's trial tests the whole development snapshot, so it would save nothing there.

**1. Conversion, 35.6 s to 12.0 s.** `engine/lean_futures.py` formats each distinct price once with the same exact `price_text`, groups rows with one stable sort instead of 19,000 pandas groups, and deflates at level 1 (it was 6; the level had to be passed to `writestr`, since a `ZipInfo` ignores the archive's). Every entry's text is unchanged: all 14,034 files of the real snapshot's conversion matched the old converter's entry for entry, and a test keeps the old row-by-row converter as the reference (including rows out of order and a contract missing a day). The LEAN tests still pass on the new files. A folder is 114 MB.

**2. Extra runs side by side.** `pipeline.runs.in_order` runs a trial's grid, neighbour, look-ahead, permutation and known-answer runs with at most `workers` LEAN containers at once and hands results back in job order. Each job is built in the calling thread, in order, only when a place is free: the permuted markets are drawn from the seeded generator in the same order, and at most `workers` converted folders exist. On a failure the runs before it are kept, as before. Each job is made by a function, never a lambda over a loop variable, so a thread cannot pick up a later iteration's values. `workers` changes no result and is not recorded.

Measured with the real algorithm and data, 1, 4 and 8 runs at once: 83 s alone; 4 at once 136 s (34 s a run, 2.4x); 8 at once 219 s (27 s a run, 3.0x, with 8 containers allowed 4 GB each against 31 GB). Every run made the same 6,646 fills. `make nq-trial` defaults to 4 (`WORKERS=` to change); `run_trial` defaults to 1.

**Expected.** About 3.6 h of LEAN to about 1.5 h, and conversion from about 1 h to about 20 min, overlapping with the LEAN runs. To be confirmed on the next real trial.

**Tested.** `in_order`: order kept whatever finishes first, never more than `workers` at once, jobs built only as places free, a failure passing on only the runs before it. A futures trial with grid, look-ahead, neighbours and 6 permutations run with 1 and with 4 workers, against a stand-in backtest whose result depends on the exact data and parameters and that finishes in random order: identical gate inputs and ledger. Planted bugs: 7 of 8 in the converter caught (the eighth, sorting by contract before day, writes the same files); in the runner, 7 caught after adding a check that each known-answer case keeps its own number on the record, which nothing checked before.
