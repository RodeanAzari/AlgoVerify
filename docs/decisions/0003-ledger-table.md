# 0003 — Ledger table in Postgres

Date: 2026-11-23. Status: accepted (technical). Code: `pipeline/db/migrations/versions/0001_ledger.py`, `pipeline/ledger/store.py`, `infra/postgres/init/01-roles.sql`.

**Context.** Rules 1, 2 and 10 of `CLAUDE.md` must hold at the database, not only in application code: a bug or a stolen app credential must not be able to change or read across ledger records.

**Options.** (a) Privileges only: the app role has SELECT and INSERT. (b) Privileges plus triggers that refuse UPDATE, DELETE and TRUNCATE for every role, plus forced row-level security. (c) A separate append-only store (e.g. object storage with object lock) instead of Postgres.

**Choice.** (b).
- Two roles. `algoverify_owner` owns the schema and runs migrations. `algoverify_app` gets SELECT and INSERT on `ledger`, nothing else.
- Triggers refuse UPDATE, DELETE and TRUNCATE for every role, including the owner. Only a superuser can disable them, and the hash chain still detects the edit.
- `FORCE ROW LEVEL SECURITY` with a policy on `current_setting('app.workspace_id', true)`. Unset means no rows: it fails closed. The store never sets the workspace itself; the caller scopes the transaction with `set_workspace`.
- Primary key `(workspace_id, seq)`. Appends to one workspace are serialised by a transaction-level advisory lock, so concurrent writers get consecutive `seq` values. The primary key refuses a duplicate if the lock is bypassed.
- The migration's downgrade raises. The ledger is never dropped; a change is a new migration.
- `workspace_id` is `text` with no foreign key until a `workspaces` table exists (phase 3).

**Consequences.** A record exists once its transaction commits, so "recorded before it runs" means committing `trial_started` before starting the run. Appends to one workspace are serial; that is fine at expected volumes. A superuser can still rewrite rows with triggers disabled; the chain check catches that except for a consistent rewrite of the newest record, which needs the head-hash anchor outside this table (still to be designed, see 0001).
