# Progress

Handover notes for future sessions. Keep under 150 lines. Update at the end of every session.
Rules and detail live in `CLAUDE.md` and `docs/`; this file holds only state and next steps.

Last updated: 2026-11-26.

## Where we are

**Phase 1, Foundation** (`docs/08-roadmap.md`). Exit gate: a hand-coded textbook strategy
behaves as expected, with every run logged.

| Phase 1 item | State |
|---|---|
| Repo, `make` targets, CI, pre-commit | Done for Python. `make dev` and `make e2e` fail loudly on purpose (no services or web yet). |
| Ledger: canonical JSON, hash chain, chain check | Done, `pipeline/ledger/` (decision 0001). |
| Ledger: append-only Postgres table, app role, RLS | Done, `pipeline/ledger/store.py`, migration 0001 (decision 0003). Integration tests mutation-checked. |
| Ledger: erasable content design | Not started. The ledger already holds only hashes and metadata. |
| Ledger: head hash stored outside the ledger table | Not designed. Needed for the chain check (decision 0001). |
| Spec format and schema | Done, `pipeline/spec/schema.py` (decision 0002). JSON only; YAML loading not built. |
| LEAN in Docker, in a sandbox | Not started. |
| Data adapters (as-traded vs adjusted, delisted, point-in-time membership, snapshots) | Not started. |
| Reproducibility record on every run | Not started. |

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

`make db` starts postgres:16 from `infra/docker-compose.yml` (127.0.0.1:54329, trust auth, local only);
`make test` runs it first. Integration tests create a fresh database per session and run every
migration as `algoverify_owner`. Bug injection on 26 Nov: removing the advisory lock, the policy, either
trigger, FORCE RLS, or granting UPDATE/DELETE each fails tests. Dropping WITH CHECK is an equivalent
mutant (Postgres reuses USING). `workspace_id` is `text` with no foreign key until a `workspaces` table
exists (phase 3 accounts).

## Next steps

1. Head-hash anchor outside the ledger table: design and record a decision.
2. Data vendor adapter. The default vendor is Norgate (personal use). Norgate's data tools run on
   Windows, which matters for a WSL/Docker pipeline. Raise this with the owner before building.
3. LEAN in Docker with a hand-coded textbook strategy; reproducibility record; run logged in the ledger.

## Open questions for the owner

- None outstanding from this session yet.
