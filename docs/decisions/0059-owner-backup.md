# 0059 — Backing up the owner's ledger

Date: 2026-12-17. Status: built (owner, 17 Dec: "go for it" on backups before real trials). Code: `pipeline/owner_backup.py`, `make backup`, `make backup-check DIR=`.

**Why now.** The owner's ledger (`algoverify_owner`) lived only in the Docker volume `pgdata`; `docker compose down -v` or a lost disk would erase every trial record, and the ledger cannot be rebuilt. Real trials are about to go into it.

**What a backup is.** A folder `~/algoverify-data/backups/owner-<UTC time>/`, readable by the owner's user only, holding:
- `algoverify_owner.dump`: `pg_dump --format=custom` of the whole database, run inside the Postgres container so the tool matches the server's version (there is no `pg_dump` on the host);
- `outputs/`: every object in `algoverify-owner-outputs`, byte for byte;
- `summary.json`: per workspace, ledger record count, last hash and whether the chain verifies; the number of objects;
- `SHA256SUMS` over every other file.

**Proved, not assumed.** `make backup` checks every backup it writes: every hash in `SHA256SUMS`, no unlisted files, the object count, then a restore of the dump into a scratch database whose ledger (record counts, last hashes, whether each chain verifies) must match the summary. A chain that does not verify in the live database is reported separately and fails the command: the copy can be faithful and the ledger still broken. (Found when the full test suite ran: other tests tamper with chains in the shared test database on purpose.) The scratch database is then dropped. A failed check is reported and the folder left for inspection.

**Not automated.** A real restore replaces the live ledger, so it is a documented manual command in the module's docstring, not a `make` target. Backups are not scheduled: run `make backup` after anything worth keeping (a real trial, a holdout read). They sit on the same disk as the database; copying them somewhere else the owner controls (another drive, their own cloud storage) is the owner's step, since they hold strategy content (rule 9). The anchors bucket is not copied: no owner anchors exist yet (the anchor job waits for a job queue).

**First backup.** 17 Dec 2026, 2 ledger records in workspace `local`, 0 stored results: restored and matched.

**Verification.** `tests/integration/test_owner_backup.py`, 7 tests: a round trip with two workspaces and binary objects; a changed, missing or extra file fails; a summary that is not the dumped ledger fails; a wrong object count fails; an object key that would leave the folder is refused; the folder is owner-only. Six planted bugs, each caught: hashes not compared, extra files ignored, ledger not compared, scratch database kept, key escape allowed, objects not counted.
