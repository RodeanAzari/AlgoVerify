# 0037 — The counted optimiser: a sweep that pays for its own search

Date: 2026-12-03. Status: accepted (owner, 3 Dec: every cell is always a new trial, and the best cell is never suggested; the rest technical). Code: `pipeline/sweep.py`, `pipeline/runs.py` (`run_sweep`), `pipeline/research.py` (`gate_06_bar`), migration `0007_sweeps.py`, `make sample-nq-sweep`. Rules: docs/12, "Counted optimiser".

**Owner's choices.**
- **Every cell is a new trial,** fixed when the sweep starts, even when it repeats an earlier research run, an earlier sweep's cell, or another cell. "Trials added" is always the number of combinations. Re-running a sweep counts again. Cells that never ran because the sweep crashed stay counted.
- **The best cell is never suggested,** and neither is any cell tied with it, even on a smooth hill where it also has the best neighbour mean. The owner may still pick it, and the pick is recorded as not suggested.

**Technical choices.**
- **Declaring the grid.** The ranges come from the spec's declared parameters. The owner gives the number of values per swept parameter, at least 2. The values are evenly spaced with both ends included, in exact arithmetic, and an integer parameter drops repeats. This is gate 05's axis rule, now the shared `axis_values`. Cells are in grid order: names sorted, last axis fastest. Parameters that are not swept keep their run values.
- **Cost shown first.** `plan_sweep` records nothing. It reports the trials so far, the trials added, and gate 06's required Sharpe for the next gated trial before the sweep (N = trials + 1) and after it (N = trials + cells + 1). Its inputs: V by gate 06's rule over the trials so far, T the session returns in the window, and normal returns (skewness 0, kurtosis 3), since the next trial's shape is unknown. The sweep's own spread changes V afterwards, so the result also reports the bar with the cells' Sharpes included (`bar_now`), with the same T and shape.
- **Recorded before it runs.** In one transaction, before any cell runs, `run_sweep` writes:
  - a `sweeps` row with the axes, cell count, trials before, and what was shown;
  - a `sweep_started` record whose payload commits to the sweep id, cell count, axes and cells (by hash), trials before, what was shown, and the data cut;
  - for each cell, a research `runs` row with `sweep_id` and `sweep_cell`, and its `exploration_run` record, numbered from trials + 1.

  The trial count needs no new rule: cells are research runs that are never reruns. If the strategy's count has changed since the plan, the sweep is refused with nothing recorded, so the cost shown is the cost paid. The holdout rule is research mode's: data cut at the last development session, windows past it refused before recording.
- **Running.** The cut LEAN data is written once per sweep. A cell that raises is closed with the error's type and the sweep goes on. An interruption closes the current cell and every later one as cancelled. A failure while writing the data closes every cell.
- **The surface.** Every cell is reported with its Sharpe, net P&L, neighbour mean and worst neighbour. Also reported: the best cells, the suggestion, the spread (sample standard deviation of defined Sharpes), the cells completed, and the cells profitable (final equity above the cash).
  - A neighbour is any cell one step away on any axes, diagonals included.
  - The neighbour mean averages the cell and its neighbours. It is undefined if any of them has no Sharpe (failed, or never traded), so a cell beside a hole is never suggested.
  - The suggestion is the highest neighbour mean among cells off the edges of every axis with three or more values; if there are none, among all cells. Ties go to the first cell in grid order.
  - The best cell is never stored as a recommendation.
- **The pick.** `choose_setting` records the owner's pick of a completed cell in `sweep_choices` and as a `sweep_choice` ledger record (sweep, run, and whether it was the suggestion). It returns the cell's parameters for a gated trial, which is a new trial as always. The database refuses a pick that names a run outside the sweep.
- **Gate 06.** Cells carry `trial_sharpes` rows like any research run, so they enter gate 06's N and V. The spread across the sweep is the measured V, not an assumed one.
- **Rerun lookup.** A later research run that repeats a swept setting is a rerun of the setting's first run by trial number. Before cells existed only one original could match. Ordering by trial number is used rather than by time because trial numbers are allocated in order under the ledger lock.

**Verification.**
- `tests/pipeline/test_sweep_stability.py` checks the suggestion rule against hand-worked grids:
  - an isolated peak loses to a plateau;
  - the smooth-hill case;
  - ties for best and ties for the suggestion;
  - holes;
  - the interior preference, including axes of two values;
  - three-dimensional diagonals;
  - no Sharpes at all.
- `tests/integration/test_sweep.py` checks:
  - the plan records nothing and its bars are checked by hand;
  - bad plans are refused;
  - the sweep and every cell are on the ledger before the first cell runs, and the payload commits to the declaration;
  - the data is written once;
  - the surface, and a two-parameter grid's order;
  - a stale plan and a window past the holdout are refused with nothing recorded;
  - a failing cell, interruptions (KeyboardInterrupt and SystemExit) and a data-writing failure;
  - every cell is new, even of tried settings, and a later research rerun points at the first run;
  - cells feed gate 06's history;
  - the pick is recorded;
  - database constraints, including another workspace and the app role's lack of UPDATE and DELETE;
  - a LEAN-marked two-cell sweep.

Eighteen bugs were injected. Seventeen were caught at once; the survivor (break-even counted as profitable) led to a break-even cell test, and it is now caught too.

**Consequences.** Not built: the sweep planning page and the heatmap (step 10, the viewer, from `design/app-optimiser.html`), and resuming a crashed sweep. A resume could run the remaining cells under their existing records; for now a new sweep is new trials. Profitability and P&L come from the run's output in memory; the database keeps only result hashes. The viewer will need the outputs stored or recomputed.
