# 0039 — The local viewer's read-only API

Date: 2026-12-04. Status: accepted. Owner, 4 Dec:
- Next.js and FastAPI, the agreed stack;
- the sample database for now;
- read-only first: runs, sweeps and picks stay on the command line until a job queue and worker exist.

The rest is technical. Code: `api/` (`settings.py`, `reads.py`, `app.py`), `make api`. Rules: docs/12, "Results viewer" and "What Track A is".

**Choices.**
- **Read-only, one workspace, localhost.**
  - Every route is a GET. The API uses the app role (SELECT and INSERT only, row-level security) and never writes.
  - The workspace comes from config, never from a request. Track A has no sign-in, so the server binds to 127.0.0.1 only.
  - A strategy, run or sweep outside the workspace is a 404, the same as one that does not exist.
  - Ids are limited to a narrow alphabet. Responses are `Cache-Control: no-store`.
  - The interactive docs pages are off.
- **No telemetry.** FastAPI 0.165 ships OpenTelemetry instrumentation that turns itself on when a provider is configured, and can export from environment variables. The viewer turns tracing, metrics, logs, operation spans and auto-configuration off explicitly. Request details could carry strategy content (CLAUDE.md rule 9), and nothing leaves the machine. With the installed `opentelemetry-api` 1.46 the instrumentation also crashed on every request.
- **Config.** `ALGOVERIFY_VIEWER_DATABASE_URL`, `_WORKSPACE`, `_OUTPUTS_BUCKET` and `_THRESHOLDS`. The defaults are the sample database, workspace `local`, the sample results bucket, and thresholds version 2. Storage credentials are `ALGOVERIFY_S3_*` (decision 0038).
- **Numbers come from the pipeline, never recomputed differently.**
  - Trial counts: `next_trial_number`.
  - Trial Sharpes: `sharpes_by_trial`.
  - Gate 06's bar: `gate_06_bar` with the configured mark. It assumes normal returns and says so, as the sweep plan does, so every page can show it. It appears in three places:
    - for the next trial: N = trials + 1, with T from the strategy's latest run;
    - at each trial n of the ledger page: N = n, V from trials 1 to n;
    - for a sweep: `bar_now`, with the T shown before the sweep.
  - Sweep neighbour means, best cells and the suggestion: `pipeline.sweep.stability`, the rule the sweep used.
  - Run statistics: `trial_sharpe` and `max_drawdown`.
  - Sharpe is annualised for display.
- **Results only under their ledger hash.**
  - Run endings come from `run_closes`. Fills and equity come from the output store under the closing payload's `result_hash`.
  - An altered result is reported ("does not match the ledger") and not shown. So are a missing one ("not stored"), a run that closed before endings were kept ("not kept"), and a failed run ("none: the run ended error").
  - Each trial row of the ledger page carries the hash of the ledger record that closed it.
- **Order.** Trials are listed by trial number, not by time: numbers are allocated in order under the ledger lock (as decision 0037 does for reruns). "What changed" compares each run's parameters with the previous run's. Sweep axes are read in name order, because jsonb does not keep key order.
- **Trades.**
  - Fills are paired into round trips per symbol. A trade opens when a symbol's position leaves zero and closes when it returns. A reversing fill closes one trade and opens the next, and each side's prices are averaged.
  - Points are per contract, before costs. Dollar P&L per trade waits for the contract multiplier to be stored with the run. Net P&L for the run comes from equity.
- **Synthetic marking.** A run on a root named `SYN_*` is marked synthetic, so the pages can say so. All results are hypothetical (rule 13).

**Not built.**
- The pages (step 10c).
- The per-trade chart on price bars: the API does not yet know where a snapshot's bars are.
- Every action: running research, planning a sweep, recording a pick, sending to a full audit.
- An owner database.

**Verification.**
- `tests/api/test_trades.py`: hand-worked fill sequences, covering a long and a short, a reversal, scaling in and out, a roll's two contracts, an open position and no fills.
- `tests/integration/test_viewer_api.py` seeds a workspace with a research run, a five-cell sweep with a failing cell, the owner's pick sent through a gate it fails, a run whose result was not kept, and a second strategy. It checks:
  - trial counts, the bar and best Sharpe against the pipeline's functions;
  - the ledger page's order, changes, endings and closing hashes, and the bar at a trial;
  - run results, statistics and drawdown;
  - missing, failed and altered results;
  - that the sweep page equals the surface the sweep reported, two-parameter grid order included;
  - the chain check;
  - that another workspace finds nothing;
  - that only GET is allowed, odd ids are refused, there is no cache and no docs page.
- Seven injected bugs were all caught: jsonb key order, suggesting the best cell, the bar's N off by one, the bar at a trial using later trials, the drawdown sign, a reversal not split, and the short points sign.
- `make api` against the sample database reproduced `make sample-nq-sweep`'s surface exactly, and listened on 127.0.0.1 only.
