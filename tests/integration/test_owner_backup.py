"""Backing up the owner's ledger and results (decision 0059).

Why it matters: the ledger cannot be rebuilt; it is the record of every trial. A backup
is only worth something if it restores, so the check restores it into a scratch
database and verifies the chain there. A backup with a changed, missing or extra file,
or whose ledger is not the one summarised, must fail the check, not pass it.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from pipeline.gates.publishing import publish_thresholds
from pipeline.owner_backup import BackupError, Store, _sha256, backup, broken_chains, check
from tests.integration.conftest import Databases
from tests.integration.test_holdout_read import REPORTED, T

OBJECTS = {"ws-a/run-1/abc.json": b'{"equity": []}', "ws-a/run-2/def.json": b"\x00\x01binary"}


def _store(objects: dict[str, bytes]) -> Store:
    return Store(lambda: sorted(objects), lambda k: objects[k])


@pytest.fixture
def scratch() -> Iterator[str]:
    yield f"algoverify_backup_check_{uuid4().hex[:8]}"


def _ledgered(dbs: Databases) -> tuple[str, str]:
    a, b = f"ws-{uuid4()}", f"ws-{uuid4()}"
    for ws in (a, b):
        publish_thresholds(dbs.app, ws, REPORTED, lambda: T)
    return a, b


def _backup(dbs: Databases, tmp_path: Path, objects: dict[str, bytes] = OBJECTS) -> Path:
    name = dbs.superuser.url.database
    assert name is not None
    return backup(tmp_path, dbs.superuser, _store(objects), database=name)


def _resum(folder: Path) -> None:
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (folder / "SHA256SUMS").write_text(
        "".join(f"{_sha256(p)}  {p.relative_to(folder)}\n" for p in files)
    )


def test_a_backup_restores_with_every_workspace_and_object(
    dbs: Databases, tmp_path: Path, scratch: str
) -> None:
    a, b = _ledgered(dbs)
    folder = _backup(dbs, tmp_path)
    assert check(folder, restore_into=scratch) == []
    assert folder.stat().st_mode & 0o077 == 0  # it holds strategy content: owner only
    summary = json.loads((folder / "summary.json").read_text())
    assert summary["objects"] == 2
    assert {a, b} <= set(summary["ledger"])
    assert summary["ledger"][a]["records"] == 1 and summary["ledger"][a]["chain_ok"]
    for key, body in OBJECTS.items():
        assert (folder / "outputs" / key).read_bytes() == body
    # The scratch database is gone afterwards.
    with dbs.superuser.connect() as conn:
        assert conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                            {"n": scratch}).first() is None  # fmt: skip


@pytest.mark.parametrize("damage", ["changed", "missing", "extra"])
def test_a_damaged_backup_fails_the_check(
    dbs: Databases, tmp_path: Path, scratch: str, damage: str
) -> None:
    _ledgered(dbs)
    folder = _backup(dbs, tmp_path)
    target = folder / "outputs" / "ws-a" / "run-1" / "abc.json"
    if damage == "changed":
        target.write_bytes(b'{"equity": [1]}')
    elif damage == "missing":
        next(folder.glob("*.dump")).unlink()
    else:
        (folder / "outputs" / "stray.json").write_bytes(b"{}")
    problems = check(folder, restore_into=scratch)
    assert problems and problems[0].startswith({"changed": "changed", "missing": "missing",
                                                "extra": "not listed"}[damage])  # fmt: skip


def test_a_summary_that_is_not_the_dumped_ledger_fails(
    dbs: Databases, tmp_path: Path, scratch: str
) -> None:
    a, _ = _ledgered(dbs)
    folder = _backup(dbs, tmp_path)
    summary = json.loads((folder / "summary.json").read_text())
    summary["ledger"][a]["records"] += 1  # as if a record were lost from the dump
    (folder / "summary.json").write_text(json.dumps(summary))
    _resum(folder)
    assert check(folder, restore_into=scratch) == ["the restored ledger differs from the summary"]


def test_an_object_count_that_disagrees_fails(dbs: Databases, tmp_path: Path, scratch: str) -> None:
    folder = _backup(dbs, tmp_path)
    summary = json.loads((folder / "summary.json").read_text())
    summary["objects"] = 3
    (folder / "summary.json").write_text(json.dumps(summary))
    _resum(folder)
    assert check(folder, restore_into=scratch) == ["2 objects, the summary says 3"]


def test_an_object_key_that_leaves_the_folder_is_refused(dbs: Databases, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="leaves the folder"):
        _backup(dbs, tmp_path, {"../../escape.json": b"{}"})
    assert not (tmp_path.parent / "escape.json").exists()


def test_a_broken_live_chain_is_its_own_alarm_not_a_bad_copy(
    dbs: Databases, tmp_path: Path, scratch: str
) -> None:
    # A record tampered with in the live database: the copy is faithful, so the check
    # passes, and the summary names the broken workspace for the command to report.
    a, b = _ledgered(dbs)
    with dbs.superuser.begin() as conn:
        conn.execute(text("ALTER TABLE ledger DISABLE TRIGGER ledger_no_update_delete"))
        conn.execute(text("UPDATE ledger SET seed = 7 WHERE workspace_id = :w"),
                     {"w": a})  # fmt: skip
        conn.execute(text("ALTER TABLE ledger ENABLE TRIGGER ledger_no_update_delete"))
    folder = _backup(dbs, tmp_path)
    assert check(folder, restore_into=scratch) == []
    broken = broken_chains(json.loads((folder / "summary.json").read_text()))
    assert a in broken and b not in broken
