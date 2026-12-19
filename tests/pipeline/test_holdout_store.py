"""The holdout store (docs/03, "The holdout lock"; CLAUDE.md rule 6; decision 0045).

Why each test matters: holdout data must be stored apart and read only by gate 09. So a
snapshot that reaches a root's holdout can be written only into the store; the reader
every run and gate goes through refuses anything in the store, including through a link;
the boundary is exact (the session before the start is development data, the start is
not); and only the modules named here may know where the store is or read past the
guard, so a new reader can't appear without this test changing.
"""

import re
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from pipeline.holdout import HoldoutWindows
from pipeline.holdout_store import HOLDOUT_DIR_ENV, holdout_store_dir
from pipeline.marketdata.databento import build_snapshot
from pipeline.marketdata.futures import read_futures_snapshot
from tests.pipeline.marketdata.test_databento import _raw

REPO = Path(__file__).resolve().parents[2]
LAST_SESSION = date(2024, 3, 15)  # the fixture's last complete session at this data end


def _windows(start: date) -> HoldoutWindows:
    return HoldoutWindows(version=1, note="test", starts={"NQ": start})


def _build(tmp: Path, out: Path, holdout: HoldoutWindows, root: str = "NQ") -> str:
    return build_snapshot(_raw(tmp / "raw" / uuid4().hex), out, root=root, calendar="CMES",
                          data_end=date(2024, 3, 16), holdout=holdout)  # fmt: skip


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "store"
    path.mkdir()
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(path))
    return path


def test_the_store_defaults_to_a_folder_beside_the_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(HOLDOUT_DIR_ENV, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert holdout_store_dir() == (tmp_path / "algoverify-data" / "holdout").resolve()


def test_data_reaching_the_holdout_is_written_only_into_the_store(
    tmp_path: Path, store: Path
) -> None:
    outside = tmp_path / "snapshots" / "nq"
    with pytest.raises(PermissionError, match="reaches NQ's holdout"):
        _build(tmp_path, outside, _windows(LAST_SESSION))
    assert not outside.exists()
    _build(tmp_path, store / "nq", _windows(LAST_SESSION))
    assert (store / "nq" / "manifest.json").is_file()


def test_the_session_before_the_start_may_be_written_anywhere(tmp_path: Path, store: Path) -> None:
    out = tmp_path / "snapshots" / "nq"
    _build(tmp_path, out, _windows(date(2024, 3, 16)))
    assert read_futures_snapshot(out).tables.sessions["date"].max().date() == LAST_SESSION


def test_a_root_without_a_window_is_written_only_into_the_store(
    tmp_path: Path, store: Path
) -> None:
    other = HoldoutWindows(version=1, note="test", starts={"ES": date(2025, 1, 1)})
    with pytest.raises(ValueError, match="no holdout window is set for root NQ"):
        _build(tmp_path, tmp_path / "snapshots" / "nq", other)
    _build(tmp_path, store / "nq", other)


def test_nothing_reads_a_snapshot_in_the_store(tmp_path: Path, store: Path) -> None:
    _build(tmp_path, store / "nq", _windows(LAST_SESSION))
    link = tmp_path / "innocent-looking"
    link.symlink_to(store / "nq")
    for path in (store / "nq", link, store / "nq" / "." / ".." / "nq"):
        with pytest.raises(PermissionError, match="only gate 09 reads it"):
            read_futures_snapshot(path)


# Who may use each name. A new module that finds or reads the store fails here.
ALLOWED = {
    "holdout_store_dir": {"pipeline/holdout_store.py"},
    # api/bars.py only to skip the store when finding a run's snapshot (decision 0066).
    "in_holdout_store": {"pipeline/holdout_store.py", "pipeline/gate_09.py", "api/bars.py"},
    "refuse_holdout_store": {"pipeline/holdout_store.py", "pipeline/marketdata/futures.py"},
    "refuse_holdout_outside": {"pipeline/holdout_store.py", "pipeline/marketdata/databento.py"},
    "_read_futures_snapshot": {"pipeline/marketdata/futures.py", "pipeline/gate_09.py"},
    "HOLDOUT_DIR_ENV": {"pipeline/holdout_store.py"},
    "ALGOVERIFY_HOLDOUT_DIR": {"pipeline/holdout_store.py"},
}


def test_only_the_named_modules_find_or_read_the_store() -> None:
    sources = [p for folder in ("pipeline", "api", "engine", "ai", "live", "infra")
               if (REPO / folder).is_dir() for p in (REPO / folder).rglob("*.py")]  # fmt: skip
    assert sources
    for name, allowed in ALLOWED.items():
        word = re.compile(rf"\b{re.escape(name)}\b")
        users = {str(p.relative_to(REPO)) for p in sources if word.search(p.read_text())}
        assert users == allowed, name
