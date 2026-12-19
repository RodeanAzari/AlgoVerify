# 0068 — A trial's live page: progress events, a progress file, `/app/runs/{id}`

Date: 2026-12-19. Status: accepted (owner, 18 Dec: step 4 of the UI plan, live progress; "lets continue", 19 Dec).

**Why.** A full NQ trial takes about two hours (0064). Until now the owner saw nothing between "recorded" and the result.

**Events.** `run_trial(progress=...)` reports to an optional callback (`pipeline/progress.py`):
- the trial recorded, sent after `trial_started` commits;
- each stage: the trial's own backtest, then each gate as it starts (`run_gates(starting=...)`);
- each extra LEAN run as it finishes, counted 1 to n per kind (grid, neighbours, look-ahead, permutations, known-answer cases), whatever `workers` is;
- each gate result as it is decided (`run_gates(judged=...)`), including gates not run or not applicable;
- the ending (completed with its verdict, error, or cancelled), sent only after the ledger has closed the run.

Times come from the trial's clock. With no callback, nothing changes, and progress never changes a result or a record (tested).

**The file.** `ProgressFile` keeps `~/algoverify-data/progress/<run_id>.json` (`ALGOVERIFY_PROGRESS_DIR` to move it), written whole and swapped in with `os.replace`, so a reader never sees half a file. It holds the run's identity, the current gate and extra-run count, each gate's result, and up to 300 plain log lines. It never holds parameters or code (rule 9, tested). If the file cannot be written, the trial goes on: the failure is printed once and writing stops. `make nq-trial` and `make sample-nq-trial` write it. Tests point it at a temporary folder (`tests/conftest.py`).

**The API.** `GET /api/runs/{id}/progress`. The run must be in the caller's workspace (404 otherwise), even though the file sits outside the database. Whether the run ended comes from the ledger, never from the file: a file left saying "running" cannot hold a closed run open. A missing, foreign or unreadable file reads as "not tracked".

**The page.** `/app/runs/{id}`, after `design/app-run-in-progress.html`. It has the gates in order: judged, running, queued, or not run. A gate the run has moved past without judging, a gate above 08 in a diagnostic run, and every unjudged gate once the run is closed show as not run, the current gate and its extra runs ("gate 05, grid runs 11 of 50"), elapsed time, the time of the last update, and the run log. The browser asks the page's own server every 3 seconds (`/data/runs/{id}/progress`, `progressUrl`) until the ledger closes the run, then links to the report. A run with no progress file and no ending shows no elapsed time, since nothing shows it is still going. The log keeps its newest line in sight. The ledger page links a gated trial with no ending to its live view.

**Left out of the design, on purpose.** No cancel button: the trial runs in a terminal, and Ctrl-C there stops it (the page says so; the trial still counts). No estimate of time left and no "closest call": either would be a guess.

**Tested.** `tests/integration/test_trial_progress.py`: event order against the ledger, both with 1 worker and with 4; judged results equal to the verdict's; error and cancel reported after the ledger closes; the file's final state; no parameters in the file. `tests/pipeline/test_progress.py`: an unwritable folder, the log limit, nothing written before the trial is recorded. `tests/integration/test_viewer_progress.py`: a run seen mid-gate through the API, the ledger's ending winning over a stale file, another workspace refused, bad files read as not tracked. `web/lib/run-progress.test.ts`: gate states, the "now" text, elapsed time. `tests/pipeline/gates/test_runner.py`: watchers hear every result the verdict keeps, skipped gates included, and each gate just before it measures. Planted bugs, 19 Dec: 9 of 10 caught at first. The miss was skipped gates not reported, which only that new runner test covers; it is now caught, along with two more planted in the runner. Seen in a browser on 19 Dec, while a sample trial ran: the page moved from gate 04 to gate 05 without a reload; 390px wide with no sideways scroll. That check found three bugs, each fixed with a test, and the new browser test found a fourth, a scrolling log that keyboards could not reach: the page asked `/app/data/...` instead of `/data/...` (now covered by a browser test of `progressUrl`); gates passed over showed as queued; and a run left unclosed 17 days earlier showed a growing elapsed time.
