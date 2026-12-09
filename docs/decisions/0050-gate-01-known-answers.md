# 0050 — Gate 01 on known answers for hand-written strategies

Date: 2026-12-08. Status: accepted (owner, 8 Dec: "option 2", known-answer tests). Code: `pipeline/gates/known_answers.py` (`gate_01`, `case_tables`, `KnownAnswers`), `run_trial(known_answers=KnownAnswerSetup(...))` in `pipeline/runs.py`, `futures_gates` in `pipeline/gates/futures.py`. Cases for the template: `engine/known_answers/nq_opening_range.json`. Tests: `tests/pipeline/gates/test_known_answers.py`, `tests/integration/test_futures_trial.py`, `tests/integration/test_gate_01.py` (LEAN).

**The problem.** Gate 01 checks that the code trades as the strategy's rules say. For customers that is a second independent build from the approved spec (docs/03). The owner's strategies are hand-written, with no spec built twice, so gate 01 could not run on them. `open_holdout` needs gate 01 to pass, so no real futures trial could read the holdout (0046).

**The choice (owner).** Of three options (a spec and second build per strategy; known-answer tests; gate 01 not applicable), the owner chose known-answer tests. docs/03 already lists them under gate 01 ("known-answer tests on synthetic price series"), and the statistic and mark are unchanged: `trade_list_match >= 1` in thresholds version 3. So there's no new thresholds version.

**Case file.** For each strategy, the owner writes:
- the contract the cases trade
- a few cases, each with one or more sessions of the root's calendar
- each session's prices as keypoints: the close of the bar *ending* at that New York minute, with an optional open for a gap
- any parameters a case changes from the trial's
- the exact trades: the bar end at which each fills, the signed quantity, and the price including costs

The closes move in straight lines between keypoints, rounded half up to the tick. The expected trades are worked out by hand from the written rules, **never by running the code**: that would make the gate grade the code against itself (CLAUDE.md rule 7, in spirit). The gate can't enforce this; the owner, or Claude working from the owner's written rules, must keep to it.

**The run.**
- `run_trial(known_answers=...)` builds every case's data before recording, so a case file that can't be built is refused, not counted.
- Each case is turned into LEAN data with the trial's root, tick size, multiplier and margins. It runs with the trial's code and parameters, then the case's changes, then the window the strategy's `window` callback derives from the case's data (as gate 09 does, 0047).
- Each case run writes a `robustness_run` record (purpose `gate_01_known_answer`) and is made only when gate 01 measures (0041).
- The statistic is the trades found in both lists as a share of the trades in either, over all cases. Each trade is matched once, on time, quantity and price. It is 1 only for an exact match.
- Gate 01's details record the case file's hash and, per case, the trades expected, produced and matched. No prices or parameters are recorded (CLAUDE.md rule 9).
- An error, not a fail, results if the cases expect no trade at all or if the number of runs differs from the number of cases.
- A trial run without cases has no gate 01, as before, so it still can't read the holdout.

**The template's cases** (synthetic root `SYN_NQ`, contract June 2024; 8 trades worked out by hand):
1. A spike on the range's last bar sets the range high, a close equal to it later is not a breakout, and a close above it is.
2. A spike on the bar ending 09:30 is outside the range, a touch of the high is not a breakout, a close below the low sells, and a later rally does not enter a second time.
3. With `range_minutes` 15, a close above the 15-minute range buys. A close above the range at 15:31 is too late. A break at 15:30 itself enters. The third session is after the daylight-saving change on 10 March.

LEAN matched all 8 trades on the first run.

**Planted slips in the strategy**, each run in LEAN against the cases:

| Slip | Result |
|---|---|
| `>=` for `>` on the high | caught, 0.2 |
| `<=` for `<` on the low | caught, 0.125 |
| last entry 15:31 | caught, 0.8 |
| range excludes its last bar | caught, 0.78 |
| `range_minutes` ignored | caught, 0.75 |
| short entry buys | caught, 0.33 |
| one entry a session removed | caught, as an engine error (orders not filled): an error at gate 01 |
| range includes the bar ending 09:30 | not caught, and cannot be: LEAN sends the strategy no bar before the one ending 09:31 (regular hours), so this slip changes no trade |

The first version of the cases missed the range's-last-bar slip, and case 1 was extended to cover it. The lesson for writing cases: put a price event on each side of every boundary the rules name.

**Planted bugs in the gate**, each caught by the tests:
- rounding not half up
- a keypoint read as the bar's start
- a gap open ignored
- price not compared
- a share of the expected trades instead of trades in either list
- expected times read as UTC
- cases expecting no trade allowed (caught once a test had the code trade)
- the case's parameters beating the window
- unknown case parameters allowed
- cases run with the trial's parameters
- case runs not logged
- the builder dropping gate 01

**Limits.**
- Each case is one more LEAN run per trial (about 15 s each with this data).
- The cases check only what they exercise. Rules they don't touch (early-close sessions here, rolls between contracts) are unchecked.
- Bars have a high and low no wider than the open and close, so cases can't test rules that use intrabar extremes beyond them.
