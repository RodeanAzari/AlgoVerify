# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-11-27.

## Where we are

**Phase 1, Foundation** (`docs/08-roadmap.md`). Exit gate: a hand-coded textbook strategy
behaves as expected, with every run logged.

| Phase 1 item | State |
|---|---|
| Repo, `make` targets, CI, pre-commit | Done for Python. `make dev` and `make e2e` fail loudly on purpose (no services or web yet). |
| Ledger: canonical JSON, hash chain, chain check | Done, `pipeline/ledger/` (decision 0001). |
| Ledger: append-only Postgres table, app role, RLS | Done, `pipeline/ledger/store.py`, migration 0001 (decision 0003). Integration tests mutation-checked. |
| Ledger: erasable content design | Not started. The ledger already holds only hashes and metadata. |
| Ledger: head hash stored outside the ledger table | Done, `pipeline/ledger/anchor.py` (decision 0005): per-workspace anchors in a MinIO object-lock bucket. The 5-minute scheduled job waits for the job queue. |
| Spec format and schema | Done, `pipeline/spec/schema.py` (decision 0002). JSON only; YAML loading not built. |
| LEAN in Docker, in a sandbox | Done, `engine/` (decision 0007). Known-answer test passes exactly. |
| Data adapters (as-traded vs adjusted, delisted, point-in-time membership, snapshots) | Snapshot format, adjustment, synthetic generator (`pipeline/marketdata/`) and LEAN converter (`engine/lean_data.py`) done (decisions 0004, 0006, 0007). Vendor adapter waits for phase 2. |
| Reproducibility record on every run; every run logged | Done, `pipeline/runs.py` `run_trial`, `runs` table (migration 0002, decision 0008). LEAN rerun from the stored record gives the same result hash. |

## Commits so far

- `c4f5880` ledger canonical JSON, hash chain, chain check; uv, ruff, mypy, pytest, CI, pre-commit.
- `e33fc90` spec schema v1 with provenance labels and stable `spec_hash`.
- `207dc94` owner's design refresh of 18 Nov (tokens, all pages, docs/05).

## Environment notes

- Python 3.12 via `uv`. Venv at `.venv`. Run tools as `uv run ...` or `.venv/bin/...`;
  the shell does not keep an activated venv between commands.
- WSL2 on Windows. Docker Desktop with WSL integration works here.
- Files copied from Windows carry `*:Zone.Identifier` files; they are gitignored.
- On 22 Nov a copy of `docs/` from Windows had overwritten committed docs/03, docs/04 and
  decisions 0001/0002. They were restored. **Before replacing `docs/` from Windows, merge, don't overwrite.**

## Ledger table notes

`make db` starts postgres:16 (127.0.0.1:54329, trust auth) and MinIO (127.0.0.1:59000, Chainguard image;
the official one is gone, decision 0005) from `infra/docker-compose.yml`, local only;
`make test` runs it first. Integration tests create a fresh database per session and run every
migration as `algoverify_owner`. Bug injection on 26 Nov: removing the advisory lock, the policy, either
trigger, FORCE RLS, or granting UPDATE/DELETE each fails tests. Dropping WITH CHECK is an equivalent
mutant (Postgres reuses USING). `workspace_id` is `text` with no foreign key until a `workspaces` table
exists (phase 3 accounts).

## Market data notes

The package is `pipeline/marketdata`, not `data`: `.gitignore` excludes every `data/` folder.
Generated snapshots go outside the repo. `exchange_calendars` emits pandas 4 deprecation
warnings from its own code (20 per test run); harmless until pandas 4.

## Next steps

1. The exit gate test passes (`tests/integration/test_runs_lean.py`). **Waiting on the owner**:
   move to phase 2 now, or first finish the erasable-content design (the last phase 1 list item)?
   Change the phase line in CLAUDE.md only after that answer.
2. Erasable-content design: the ledger and `runs.parameters` are ready for it (content only in
   `runs`, hash in the ledger). Erasure needs a privilege beyond INSERT on `runs`, and the
   lawyer's sign-off (docs/06).

## Engine notes

- The LEAN image is ~42 GB. Tests marked `lean` run locally only; CI deselects them.
- The image's sample equity data is AlgoSeek-licensed; our data is mounted over it.

## Open questions for the owner

- None outstanding. Owner, 26 Nov: spend nothing until a cost is unavoidable; take the cheapest
  workable tier (Norgate Platinum, from 1990, when real data is needed).
