"""Back up the owner's ledger database and results bucket, and prove the copy restores
(decision 0059).

    make backup          # writes ~/algoverify-data/backups/owner-<UTC time>/ and checks it
    make backup-check DIR=<that folder>

A backup folder holds:
- ``algoverify_owner.dump``: ``pg_dump --format=custom`` of the whole database, run
  inside the Postgres container so its version matches the server;
- ``outputs/<key>``: every object in the ``algoverify-owner-outputs`` bucket, byte for byte;
- ``summary.json``: per workspace, the number of ledger records and the last record's hash;
  the number of objects;
- ``SHA256SUMS``: a hash of every other file, written last.

The check restores the dump into a scratch database, verifies every workspace's ledger
chain there, compares record counts and last hashes with the summary, checks every hash
in ``SHA256SUMS``, then drops the scratch database. A backup that fails the check is
reported as failed and left in place for inspection; nothing else is touched.

Restoring for real is deliberately not a command: it replaces the live ledger. To do it
by hand, stop everything that uses the database, then
``docker compose -f infra/docker-compose.yml exec -T postgres pg_restore -U postgres
--clean --if-exists -d algoverify_owner < <folder>/algoverify_owner.dump`` and copy the
``outputs/`` files back into the bucket.

The backup holds strategy content (rule 9): it stays on this machine, outside the repo,
unless the owner copies it somewhere they control.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.pool import NullPool

from pipeline.futures_trial import ADMIN_URL, S3_ENDPOINT, S3_KEY, S3_SECRET
from pipeline.ledger.chain import verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.owner_db import OWNER_DATABASE, OWNER_OUTPUTS_BUCKET

REPO = Path(__file__).resolve().parent.parent
COMPOSE = ["docker", "compose", "-f", str(REPO / "infra" / "docker-compose.yml")]
BACKUPS = Path.home() / "algoverify-data" / "backups"
DUMP = f"{OWNER_DATABASE}.dump"
CHECK_DATABASE = "algoverify_backup_check"


class BackupError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _engine(database: str) -> Engine:
    return create_engine(make_url(ADMIN_URL).set(database=database), poolclass=NullPool)


def ledger_summary(db: Engine) -> dict[str, Any]:
    """Per workspace: record count, last hash and whether the chain verifies."""
    with db.begin() as conn:
        workspaces = [r[0] for r in conn.execute(
            text("SELECT DISTINCT workspace_id FROM ledger ORDER BY 1"))]  # fmt: skip
    out: dict[str, Any] = {}
    for ws in workspaces:
        with db.begin() as conn:
            set_workspace(conn, ws)
            records = load_chain(conn, ws)
        out[ws] = {"records": len(records), "last_hash": records[-1].hash,
                   "chain_ok": verify_chain(records).ok}  # fmt: skip
    return out


@dataclass(frozen=True)
class Store:
    """The bucket's objects; a seam so tests need no MinIO."""

    keys: Callable[[], list[str]]
    read: Callable[[str], bytes]


def minio_store(bucket: str = OWNER_OUTPUTS_BUCKET) -> Store:
    import boto3

    client = boto3.client("s3", endpoint_url=S3_ENDPOINT, aws_access_key_id=S3_KEY,
                          aws_secret_access_key=S3_SECRET, region_name="us-east-1")  # fmt: skip

    def keys() -> list[str]:
        found: list[str] = []
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            found += [o["Key"] for o in page.get("Contents", [])]
        return found

    def read(key: str) -> bytes:
        body: bytes = client.get_object(Bucket=bucket, Key=key)["Body"].read()
        return body

    return Store(keys, read)


def _docker(args: list[str], *, stdin: Path | None = None, stdout: Path | None = None) -> None:
    with (stdin.open("rb") if stdin else open("/dev/null", "rb")) as i, \
         (stdout.open("wb") if stdout else open("/dev/null", "wb")) as o:  # fmt: skip
        r = subprocess.run([*COMPOSE, "exec", "-T", "postgres", *args],  # noqa: S603
                           stdin=i, stdout=o, stderr=subprocess.PIPE, check=False)  # fmt: skip
    if r.returncode != 0:
        raise BackupError(f"{args[0]} failed: {r.stderr.decode(errors='replace').strip()[:300]}")


def backup(dest: Path, db: Engine, store: Store, *, database: str = OWNER_DATABASE) -> Path:
    """Write one backup folder under ``dest`` and return it. Does not check it."""
    folder = dest / f"owner-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    dest.mkdir(parents=True, exist_ok=True)
    folder.mkdir(mode=0o700)  # strategy content: this user only
    _docker(["pg_dump", "-U", "postgres", "--format=custom", database], stdout=folder / DUMP)
    keys = store.keys()
    for key in keys:
        target = (folder / "outputs" / key).resolve()
        if not target.is_relative_to((folder / "outputs").resolve()):
            raise BackupError(f"an object key leaves the folder: {key!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(store.read(key))
    summary = {"database": database, "ledger": ledger_summary(db), "objects": len(keys)}
    (folder / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    (folder / "SHA256SUMS").write_text(
        "".join(f"{_sha256(p)}  {p.relative_to(folder)}\n" for p in files)
    )
    return folder


def check(folder: Path, restore_into: str = CHECK_DATABASE) -> list[str]:
    """Problems with a backup folder; empty when it restores and matches its summary."""
    problems: list[str] = []
    sums = folder / "SHA256SUMS"
    if not sums.is_file():
        return ["no SHA256SUMS"]
    listed = {}
    for line in sums.read_text().splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
        path = folder / name
        if not path.is_file():
            problems.append(f"missing {name}")
        elif _sha256(path) != digest:
            problems.append(f"changed {name}")
    present = {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()}
    problems += [f"not listed {n}" for n in sorted(present - set(listed) - {"SHA256SUMS"})]
    if problems:
        return problems
    summary = json.loads((folder / "summary.json").read_text())
    objects = sum(1 for n in listed if n.startswith("outputs/"))
    if objects != summary["objects"]:
        problems.append(f"{objects} objects, the summary says {summary['objects']}")
    admin = _engine("postgres")
    admin_ac = admin.execution_options(isolation_level="AUTOCOMMIT")
    with admin_ac.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{restore_into}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{restore_into}"'))
    try:
        _docker(["pg_restore", "-U", "postgres", "--exit-on-error", "-d", restore_into],
                stdin=folder / DUMP)  # fmt: skip
        restored = ledger_summary(_engine(restore_into))
    finally:
        with admin_ac.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{restore_into}" WITH (FORCE)'))
    if restored != summary["ledger"]:
        problems.append("the restored ledger differs from the summary")
    return problems


def broken_chains(summary: dict[str, Any]) -> list[str]:
    """Workspaces whose chain did not verify in the database that was backed up. The copy
    can be faithful and the ledger still broken: that is its own alarm, not a bad copy."""
    return [ws for ws, s in summary["ledger"].items() if not s["chain_ok"]]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pipeline.owner_backup", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--check", type=Path, help="check this backup folder only")
    parser.add_argument("--dest", type=Path, default=BACKUPS)
    args = parser.parse_args(argv)
    try:
        folder = args.check or backup(args.dest, _engine(OWNER_DATABASE), minio_store())
        problems = check(folder)
    except BackupError as exc:
        print(f"BACKUP FAILED: {exc}", file=sys.stderr)
        return 1
    summary = json.loads((folder / "summary.json").read_text())
    records = sum(s["records"] for s in summary["ledger"].values())
    print(f"{folder}: {records} ledger records in {len(summary['ledger'])} workspace(s), "
          f"{summary['objects']} stored results")  # fmt: skip
    for p in problems:
        print(f"FAIL {p}", file=sys.stderr)
    print("ok   restores and matches" if not problems else "FAILED the check")
    broken = broken_chains(summary)
    for ws in broken:
        print(f"FAIL workspace {ws}: its ledger chain does not verify in the live database",
              file=sys.stderr)  # fmt: skip
    return 0 if not problems and not broken else 1


if __name__ == "__main__":
    raise SystemExit(main())
