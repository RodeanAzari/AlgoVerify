"""Cboe volatility indices into a snapshot (decision 0073).

Why it matters: a strategy filtered on VIX or VXN trades on these numbers, so they must
be the vendor's closes exactly, on the days the index really closed. A day missing from
the vendor's file must stop the build, never be bridged with an older close; a holiday
print from Cboe's overnight session is not a close and is dropped, on the record; and a
snapshot cut before a holdout must hold no index value from inside the holdout. Every
value here is made up: vendor data never enters the repo.
"""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from pipeline.marketdata.cboe import INDICES, URL, build, download, index_table, read_index
from pipeline.marketdata.futures import read_futures_snapshot, write_futures_snapshot
from pipeline.marketdata.snapshot import SnapshotError
from tests.pipeline.marketdata.test_futures_snapshot import AS_OF, SOURCE, valid

HEADER = "DATE,OPEN,HIGH,LOW,CLOSE"
# NYSE trading days of Thanksgiving week 2023: the market was shut on Thursday the 23rd.
WEEK = ["11/20/2023", "11/21/2023", "11/22/2023", "11/24/2023"]


def _csv(days: list[str], close: str = "15.250000") -> str:
    return HEADER + "\n" + "".join(f"{d},1,1,1,{close}\n" for d in days)


def _raw(folder: Path, files: dict[str, str] | None = None) -> Path:
    """The four index files (``files`` replaces some) and their SHA256SUMS."""
    folder.mkdir(parents=True, exist_ok=True)
    texts = {i: _csv(WEEK) for i in INDICES} | (files or {})
    sums = []
    for index, text in texts.items():
        (folder / f"{index}.csv").write_text(text)
        sums.append(f"{hashlib.sha256(text.encode()).hexdigest()}  {index}.csv")
    (folder / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    return folder


def test_closes_are_kept_exactly_and_a_holiday_print_is_dropped_on_the_record(
    tmp_path: Path,
) -> None:
    holiday = ["11/20/2023", "11/21/2023", "11/22/2023", "11/23/2023", "11/24/2023"]
    table, dropped = index_table(_raw(tmp_path, {"VIX": _csv(holiday, "17.390000")}))
    vix = table[table["index"] == "VIX"]
    assert list(vix["date"].dt.strftime("%Y-%m-%d")) == ["2023-11-20", "2023-11-21",
                                                         "2023-11-22", "2023-11-24"]  # fmt: skip
    assert set(vix["close"]) == {"17.39"}  # the vendor's value, written plainly
    assert dropped == {"VIX": ["2023-11-23"], "VXN": [], "VIX3M": [], "VIX9D": []}
    assert sorted(set(table["index"])) == sorted(INDICES)


def test_a_trading_day_without_a_close_is_refused_never_bridged(tmp_path: Path) -> None:
    raw = _raw(tmp_path, {"VXN": _csv(["11/20/2023", "11/22/2023", "11/24/2023"])})
    with pytest.raises(SnapshotError, match=r"VXN: 1 NYSE trading day\(s\) without a close, "
                                            r"first 2023-11-21"):  # fmt: skip
        index_table(raw)


def test_history_before_2000_is_not_kept_so_its_holes_do_not_matter(tmp_path: Path) -> None:
    # VIX's real file lacks 31 Dec 1999, among other 1990s days.
    old = ["12/29/1999", "12/30/1999", "01/03/2000", "01/04/2000"]
    table, _ = index_table(_raw(tmp_path, {"VIX": _csv(old)}))
    vix = table[table["index"] == "VIX"]
    assert list(vix["date"].dt.strftime("%Y-%m-%d")) == ["2000-01-03", "2000-01-04"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Date,Open,High,Low,Close\n11/20/2023,1,1,1,15\n", "header"),
        (HEADER + "\n2023-11-20,1,1,1,15\n", "not a date"),
        (HEADER + "\n11/20/2023,1,1,1\n", "not a date and four prices"),
        (HEADER + "\n11/20/2023,1,1,1,0\n", "not a positive number"),
        (HEADER + "\n11/20/2023,1,1,1,-2\n", "not a positive number"),
        (HEADER + "\n11/20/2023,1,1,1,abc\n", "not a number"),
        (HEADER + "\n11/20/2023,1,1,1,nan\n", "not a positive number"),
        (HEADER + "\n11/21/2023,1,1,1,15\n11/20/2023,1,1,1,15\n", "rise with no repeats"),
        (HEADER + "\n11/20/2023,1,1,1,15\n11/20/2023,1,1,1,16\n", "rise with no repeats"),
        (HEADER + "\n", "no rows"),
    ],
)
def test_a_malformed_file_is_refused(tmp_path: Path, text: str, reason: str) -> None:
    (tmp_path / "VIX.csv").write_text(text)
    with pytest.raises(SnapshotError, match=reason):
        read_index(tmp_path / "VIX.csv", "VIX")


def test_a_file_changed_after_download_is_refused(tmp_path: Path) -> None:
    raw = _raw(tmp_path)
    (raw / "VIX.csv").write_text(_csv(WEEK, "15.260000"))
    with pytest.raises(SnapshotError, match=r"VIX\.csv: hash does not match"):
        index_table(raw)


def test_the_download_keeps_the_files_as_they_came_with_hashes_and_when(tmp_path: Path) -> None:
    asked: list[str] = []

    def fetch(url: str) -> bytes:
        asked.append(url)
        return _csv(WEEK).encode()

    at = datetime(2026, 12, 20, 12, tzinfo=UTC)
    download(tmp_path / "d", lambda: at, fetch)
    assert asked == [URL.format(index=i) for i in INDICES]
    assert (tmp_path / "d/VIX.csv").read_text() == _csv(WEEK)
    request = (tmp_path / "d/REQUEST.txt").read_text().splitlines()
    assert request[0] == f"downloaded {at.isoformat()}"
    index_table(tmp_path / "d")  # the hashes it wrote check out
    with pytest.raises(SnapshotError, match="not empty"):
        download(tmp_path / "d", lambda: at, fetch)
    with pytest.raises(SnapshotError, match="did not return its CSV"):
        download(tmp_path / "e", lambda: at, lambda url: b"<html>moved</html>")


def test_the_snapshot_adds_the_indices_cut_at_its_as_of_and_names_its_sources(
    tmp_path: Path,
) -> None:
    source_id = write_futures_snapshot(tmp_path / "src", valid(), as_of=AS_OF, source=SOURCE)
    days = ["01/02/2024", "01/03/2024", "01/04/2024", "01/05/2024", "01/08/2024", "01/09/2024"]
    raw = _raw(tmp_path / "raw", {i: _csv(days) for i in INDICES})
    build(tmp_path / "src", raw, tmp_path / "out")
    snap = read_futures_snapshot(tmp_path / "out")
    ix = snap.tables.indices
    assert ix is not None
    # AS_OF is 5 January: the 8th and 9th are after it and stay out.
    assert ix["date"].max() == pd.Timestamp(AS_OF) and len(ix) == 4 * len(INDICES)
    for name, df in valid().items():
        pd.testing.assert_frame_equal(getattr(snap.tables, name), df)
    src = snap.manifest["source"]
    assert isinstance(src, dict) and src["derived_from"] == source_id
    indices = src["indices"]
    assert isinstance(indices, dict)
    sums = hashlib.sha256((raw / "SHA256SUMS").read_bytes()).hexdigest()
    assert indices["raw_files_sha256"] == sums
    with pytest.raises(SnapshotError, match="already holds indices"):
        build(tmp_path / "out", raw, tmp_path / "again")
