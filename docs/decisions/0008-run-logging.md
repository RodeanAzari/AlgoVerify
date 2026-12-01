# 0008 — Logging every run: the `runs` table and `run_trial`

Date: 2026-11-27. Status: accepted (technical). Code: `pipeline/runs.py`, `pipeline/ledger/store.py` (`next_trial_number`), migration `0002_runs.py`.

**Context.** Rule 1 of `CLAUDE.md` and the phase 1 exit gate ("with every run logged") need each run recorded before it starts. `docs/02` requires eight reproducibility inputs per run. Two of them, parameters and pipeline version, have no ledger column, and parameters are strategy content, which the ledger must never hold (rule 9, `docs/03`).

**Options.** (a) Put the full record in the `trial_started` payload and store the payload in the ledger. That puts content in the append-only table, so it can never be erased. (b) Write the record as a file next to the run outputs. That works locally, but nothing ties it to the workspace or to the ledger row. (c) A `runs` table holding the record, inserted in the same transaction as `trial_started`, whose `payload_hash` is the hash of that record.

**Choice.** (c).
- `runs` holds the run id, strategy, trial number, time and all eight inputs. It is scoped like the ledger (forced RLS on `app.workspace_id`), and the app role has SELECT and INSERT only. Erasing content will need more; that waits for the erasable-content design. Downgrade raises.
- `trial_started.payload_hash` = SHA-256 of the canonical record (`record_payload`), so the ledger commits to the parameters without containing them. After erasure the hash remains.
- The trial number is the strategy's `trial_started` count plus one, counted under the workspace's ledger lock in the same transaction. A unique key on (workspace, strategy, trial number) refuses a duplicate if the lock is bypassed.
- Every run is a trial, reruns of identical inputs included. Counting more is the conservative direction for gate 06.
- Each run ends with exactly one closing record: `run_finished` `{run_id, status: completed, result_hash}`, where `result_hash` is the hash of every fill and the session-close equity (decision 0018) in canonical form; `run_finished` `{status: error, error}`; or `run_cancelled` on an interrupt. An unexpected exception is recorded by type only. A process killed mid-run leaves `trial_started` alone, and the trial still counts.
- Inputs are checked first (snapshot hashes, algorithm folder). A failure there records nothing, because nothing ran.
- `code_hash` = hash of `{"files": {relative path: SHA-256}}` over the algorithm folder. Symlinks and special files are refused.
- Engine version = the pinned LEAN image digest. Pipeline version = git commit, with `-dirty` if tracked files are changed. Thresholds version is null until gates exist (phase 2).
- `docs/02` lists separate `trials` and `runs` tables. While one trial is one run, `runs` holds both. Split it if a trial ever gets several runs.

**Consequences.** The reproducibility test (`tests/integration/test_runs_lean.py`) reruns the textbook strategy from the stored record and requires the same result hash; tolerance is zero, because the engine's output is exact decimals. Run outputs stay in the local work folder until object storage is wired in. A run from a dirty tree is recorded as such, but it cannot be reproduced exactly.
