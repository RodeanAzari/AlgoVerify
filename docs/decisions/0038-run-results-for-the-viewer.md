# 0038 — Run endings and results kept for the viewer

Date: 2026-12-04. Status: accepted (technical; the owner chose Next.js and FastAPI for the viewer and the sample database for now, 4 Dec). Code: `pipeline/outputs.py`, `pipeline/runs.py` (`_close`, `_keep`), migration `0008_run_closes.py`. Rules: docs/12, "Results viewer"; docs/02, object storage.

**Problem.** The ledger holds only hashes. A run's closing record commits to its status, error type and result hash, but the payload itself was not stored. The run's fills and equity were in memory only. The viewer could not show how a run ended, its trades or its equity curve.

**Choices.**
- **`run_closes`.** Each run's closing payload is stored as written, in the same transaction as the closing record:
  - status, error type, result hash, mode, and the first failed gate.
  - The viewer checks a row by hashing its payload and comparing the result with the ledger's closing record.
  - One row per run, and the payload must name its own run.
  - Insert and select only, with row-level security like every other table.
  - It holds no strategy content: errors are named by type, or by an engine message written to carry none (decision 0007).
- **The output store.**
  - What is stored: a run's `result_payload` (fills and daily equity) in canonical JSON.
  - Where: S3-compatible object storage, as docs/02 says for run outputs, under `runs/{workspace}/{run_id}/{result_hash}.json`.
  - Reads: each read names the hash it expects. A read is refused if the bytes do not hash to it, so a result altered after writing is caught. Results are strategy content, so they go nowhere else and are never logged.
  - Deletion: the bucket has no object lock. Results can be deleted when their retention ends, and the ledger's hash still stands.
- **Stored inside the run.** The result is stored inside the run's `try`, before its closing record.
  - If the store fails, the run closes as an error named by its type. It still counts.
  - So a completed run always has its result, unless the caller passed no store.
  - The store is an optional argument to `run_trial`, `run_exploration`, `run_sweep` and `run_planned_sweep`. Tests that do not look at results pass none.
- **Samples.** `make sample-nq-trial`, `sample-nq-research` and `sample-nq-sweep` keep their results in a local MinIO bucket, `algoverify-sample-outputs`, created if missing. The endpoint and keys come from `ALGOVERIFY_S3_*`, with the local-only defaults from `infra/docker-compose.yml`.

**Not stored.** The outputs of robustness runs are not stored: gate 05's grid, gate 04's neighbours, gate 00's look-ahead reruns and gate 06's permutations. Their hashes are on the ledger, and the gate results keep what the gates judged.

**Before this change.** Runs closed before migration 0008 have no `run_closes` row and no stored result. The viewer shows them as closed with the ending not kept. Their ledger hashes are unchanged.

**Encryption at rest.** Local MinIO stores results unencrypted on the owner's disk, as Postgres does. docs/06's encryption at rest applies when there is a hosted deployment (Track B).

**Verification.** `tests/integration/test_outputs.py` checks:
- a result reads back only under its own hash and workspace;
- altered bytes are refused, even when they are equivalent JSON;
- unsafe key parts are refused;
- for research runs, sweep cells (a failed cell included) and gated trials, the `run_closes` payloads hash to the ledger's closing records and the stored results equal the run outputs;
- error and cancelled endings carry the type and no message;
- a store that cannot be written closes the run as an error that still counts;
- the table is append-only, one close per run, and scoped to its workspace.

Four injected bugs were all caught: no hash check on read, no workspace prefix, storing outside the `try`, and a stored payload that differs from the one hashed. `make sample-nq-research` ran in LEAN, and both runs' results read back: 84 equity points and 164 fills each.
