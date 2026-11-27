# 0012 — Recording gate results with the run

Date: 2026-11-27. Status: accepted (technical). Code: `pipeline/runs.py`, migration `0003_gate_results.py`.

**Context.** A verdict shown to anyone must be backed by the ledger (`docs/03`). `docs/02` lists a `gate_results` table with one row per gate per run.

**Choices.**
- `run_trial` takes the thresholds, the mode, a function that builds the gates from the backtest output, and the spec's applicability. The thresholds version and the mode are fixed when the trial starts, recorded in the `runs` row (new nullable column `mode`; null only for runs from before gates existed) and covered by the `trial_started` payload hash.
- After the backtest, `run_gates` runs inside the same error handling as the engine. Building the gates can fail, so a failure there closes the run as an error with no gate rows.
- On completion, one transaction writes a `gate_results` row and a `gate_result` ledger record for every gate (including `not_run` and `not_applicable`), then `run_finished` `{status, result_hash, mode, first_failed}`. Either all of it commits or none of it does; if it fails, the trial still counts through `trial_started`.
- `gate_result` payload: `{run_id, gate, result, statistic, value, op, mark, details, thresholds_version, after_rejection}`. `value` is the exact decimal as a string, scale kept (`"0.0100"`), and is stored as `numeric`; non-finite values are refused by the table.
- An error result keeps no value. A gate whose details are not canonical JSON (a float, say) is an error at the gate, not a failure later when recording.
- `gate_results` is scoped like `runs` (forced RLS), references its run by foreign key, and the app role has SELECT and INSERT only.

**Consequences.** A run's gate results are complete or absent, never partial. Resuming a run from its last finished gate (`docs/02`, "Jobs") would need per-gate commits; that waits for the job queue, and will keep the closing record last.
