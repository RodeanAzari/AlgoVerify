"""Futures snapshot format: round trip, tamper detection and every validation rule.

Why it matters: phase A1 keeps every futures contract separately so that rolls are
explicit and backtests trade real contracts (docs/12-owner-first.md). A run pins the
snapshot id, so the id must change with any byte. Bad data must be refused with the rule
named, never filled or dropped (CLAUDE.md). A bar outside its contract's trading life or
outside the exchange's sessions would let a strategy trade something that was not
trading, so those are the rules that matter most.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.ledger.canonical import JSONValue, canonical_json
from pipeline.marketdata.futures import (
    FuturesTables,
    read_futures_snapshot,
    validate,
    write_futures_snapshot,
)
from pipeline.marketdata.snapshot import SnapshotError

AS_OF = date(2024, 1, 5)
SOURCE: dict[str, JSONValue] = {"kind": "test"}
# Three sessions, each 23:00 UTC the day before to 22:00 UTC (18:00 to 17:00 New York).
DATES = ["2024-01-02", "2024-01-03", "2024-01-04"]


def _utc(values: list[str]) -> pd.Series:
    return pd.Series(pd.to_datetime(values, utc=True).as_unit("ns"))


def _dates(values: list[str]) -> pd.Series:
    return pd.Series(pd.to_datetime(values).as_unit("ns"))


def _str(values: list[str]) -> pd.Series:
    return pd.Series(values, dtype="str")


def valid() -> FuturesTables:
    """ES 202403 trades all three sessions; ES 202406 starts on the second."""
    sessions = pd.DataFrame({
        "calendar": _str(["CMES"] * 3),
        "date": _dates(DATES),
        "open": _utc(["2024-01-01 23:00", "2024-01-02 23:00", "2024-01-03 23:00"]),
        "close": _utc(["2024-01-02 22:00", "2024-01-03 22:00", "2024-01-04 22:00"]),
    })  # fmt: skip
    roots = pd.DataFrame({"root": _str(["ES"]), "calendar": _str(["CMES"]),
                          "tick_size": _str(["0.25"]), "multiplier": _str(["50"]),
                          "currency": _str(["USD"])})  # fmt: skip
    contracts = pd.DataFrame({
        "root": _str(["ES", "ES"]),
        "month": pd.Series([202403, 202406], dtype="int64"),
        "first_trade": _dates(["2024-01-02", "2024-01-03"]),
        "last_trade": _dates(["2024-01-04", "2024-01-04"]),
    })  # fmt: skip
    # The first bar is at the session open; there is a gap between 14:31 and 14:33.
    times = ["2024-01-01 23:00", "2024-01-02 14:30", "2024-01-02 14:31", "2024-01-02 14:33",
             "2024-01-04 21:59"]  # fmt: skip
    rows = [("ES", 202403, t) for t in times] + [("ES", 202406, "2024-01-03 15:00")]
    bars = pd.DataFrame({
        "root": _str([r[0] for r in rows]),
        "month": pd.Series([r[1] for r in rows], dtype="int64"),
        "time": _utc([r[2] for r in rows]),
        "open": pd.Series([19200] * 6, dtype="int64"),
        "high": pd.Series([19202] * 6, dtype="int64"),
        "low": pd.Series([19199] * 6, dtype="int64"),
        "close": pd.Series([19201] * 6, dtype="int64"),
        "volume": pd.Series([10] * 6, dtype="int64"),
    })  # fmt: skip
    return FuturesTables(roots, sessions, contracts, bars)


def _t(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz="UTC")


def _edit(table: str, fn: Callable[[pd.DataFrame], pd.DataFrame]) -> FuturesTables:
    t = valid()
    return replace(t, **{table: fn(getattr(t, table).copy())})


def _set(table: str, row: int, col: str, value: str | int | pd.Timestamp) -> FuturesTables:
    def fn(df: pd.DataFrame) -> pd.DataFrame:
        df.loc[row, col] = value
        return df

    return _edit(table, fn)


def test_valid_tables_pass_and_gaps_are_kept() -> None:
    validate(valid())  # the 14:32 gap is not an error and is not filled


def test_round_trip_keeps_every_value(tmp_path: Path) -> None:
    sid = write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    snap = read_futures_snapshot(tmp_path / "s")
    assert snap.snapshot_id == sid
    for name, df in valid().items():
        pd.testing.assert_frame_equal(getattr(snap.tables, name), df, check_dtype=True)
    assert snap.manifest["kind"] == "futures"


def test_same_data_same_id_and_any_change_a_new_id(tmp_path: Path) -> None:
    a = write_futures_snapshot(tmp_path / "a", valid(), as_of=AS_OF, source=SOURCE)
    b = write_futures_snapshot(tmp_path / "b", valid(), as_of=AS_OF, source=SOURCE)
    c = write_futures_snapshot(tmp_path / "c", _set("bars", 0, "volume", 11), as_of=AS_OF,
                               source=SOURCE)  # fmt: skip
    assert a == b != c


def test_tampered_file_is_refused(tmp_path: Path) -> None:
    write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    _set("bars", 0, "close", 19202).bars.to_parquet(tmp_path / "s/bars.parquet", index=False)
    with pytest.raises(SnapshotError, match="hash does not match"):
        read_futures_snapshot(tmp_path / "s")


def test_extra_file_is_refused(tmp_path: Path) -> None:
    write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    (tmp_path / "s/extra.parquet").write_bytes(b"")
    with pytest.raises(SnapshotError, match="unexpected files"):
        read_futures_snapshot(tmp_path / "s")


def test_equity_manifest_is_not_read_as_futures(tmp_path: Path) -> None:
    write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    manifest: dict[str, JSONValue] = {
        "format": 1,
        "as_of": "2024-01-05",
        "source": SOURCE,
        "files": {},
    }
    (tmp_path / "s/manifest.json").write_bytes(canonical_json(manifest))
    with pytest.raises(SnapshotError, match="not a futures snapshot"):
        read_futures_snapshot(tmp_path / "s")


def test_never_overwrites_and_refuses_sessions_past_as_of(tmp_path: Path) -> None:
    write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    with pytest.raises(SnapshotError, match="not empty"):
        write_futures_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    with pytest.raises(SnapshotError, match="past as_of"):
        write_futures_snapshot(tmp_path / "t", valid(), as_of=date(2024, 1, 3), source=SOURCE)


def _naive_open(d: pd.DataFrame) -> pd.DataFrame:
    return d.assign(open=d["open"].dt.tz_convert(None))


BROKEN: list[tuple[str, Callable[[], FuturesTables], str]] = [
    ("tick off", lambda: _set("roots", 0, "tick_size", "0"), "positive decimals"),
    ("tick exp", lambda: _set("roots", 0, "tick_size", "2.5e-1"), "positive decimals"),
    ("mult neg", lambda: _set("roots", 0, "multiplier", "-50"), "positive decimals"),
    ("no calendar", lambda: _set("roots", 0, "calendar", "XNYS"), "calendar has no sessions"),
    ("dup root", lambda: _edit("roots", lambda d: pd.concat([d, d], ignore_index=True)),
     "duplicate"),
    ("open>=close", lambda: _set("sessions", 1, "close", _t("2024-01-02 23:00")),
     "open must be before close"),
    ("overlap", lambda: _set("sessions", 1, "open", _t("2024-01-02 21:00")),
     "overlap"),
    ("naive time", lambda: _edit("sessions", _naive_open),
     "datetime64\\[ns, UTC\\]"),
    ("date at noon", lambda: _set("contracts", 0, "first_trade", pd.Timestamp("2024-01-02 12:00")),
     "dates at midnight"),
    ("unknown root", lambda: _set("contracts", 1, "root", "NQ"), "unknown root"),
    ("month 13", lambda: _set("contracts", 1, "month", 202413), "YYYYMM"),
    ("life reversed", lambda: _set("contracts", 1, "first_trade", pd.Timestamp("2024-01-05")),
     "first_trade is after last_trade"),
    # Drop the 3 January session: ES 202406's first_trade is inside the range but no session.
    ("not a session", lambda: _edit("sessions", lambda d: d.drop(index=1).reset_index(drop=True)),
     "first_trade is not a session"),
    ("unknown contract", lambda: _set("bars", 5, "month", 202409), "unknown contract"),
    ("seconds", lambda: _set("bars", 1, "time", pd.Timestamp("2024-01-02 14:30:30", tz="UTC")),
     "whole minute"),
    ("at close", lambda: _set("bars", 4, "time", pd.Timestamp("2024-01-04 22:00", tz="UTC")),
     "outside the root's sessions"),
    ("in break", lambda: _set("bars", 1, "time", pd.Timestamp("2024-01-02 22:30", tz="UTC")),
     "outside the root's sessions"),
    ("before first", lambda: _set("bars", 0, "time", pd.Timestamp("2023-12-31 23:00", tz="UTC")),
     "outside the root's sessions"),
    ("before life", lambda: _set("bars", 5, "time", pd.Timestamp("2024-01-02 15:00", tz="UTC")),
     "outside the contract's trading life"),
    ("dup bar", lambda: _set("bars", 2, "time", pd.Timestamp("2024-01-02 14:30", tz="UTC")),
     "duplicate"),
    ("high low", lambda: _set("bars", 0, "high", 19199), "low must be <= open"),
    ("low above close", lambda: _set("bars", 0, "low", 19201), "low must be <= open"),
    ("volume", lambda: _set("bars", 0, "volume", -1), "volume must not be negative"),
]  # fmt: skip


@pytest.mark.parametrize(("case", "tables", "message"), BROKEN, ids=[b[0] for b in BROKEN])
def test_each_broken_rule_is_refused_by_name(
    case: str, tables: Callable[[], FuturesTables], message: str
) -> None:
    with pytest.raises(SnapshotError, match=message):
        validate(tables())


def test_bars_after_the_last_trading_session_are_refused() -> None:
    def shorten(d: pd.DataFrame) -> pd.DataFrame:
        d.loc[0, "last_trade"] = pd.Timestamp("2024-01-03")
        return d

    with pytest.raises(SnapshotError, match="trading life"):
        validate(_edit("contracts", shorten))  # ES 202403 still has a bar on 4 January


def test_contract_dates_outside_the_snapshot_need_not_be_sessions() -> None:
    def widen(d: pd.DataFrame) -> pd.DataFrame:
        d.loc[0, "first_trade"] = pd.Timestamp("2023-03-17")  # listed before the data
        d.loc[1, "last_trade"] = pd.Timestamp("2024-06-21")  # expires after it
        return d

    validate(_edit("contracts", widen))


def test_a_contract_wholly_outside_the_snapshot_is_refused() -> None:
    def expired(d: pd.DataFrame) -> pd.DataFrame:
        d.loc[1, "first_trade"] = pd.Timestamp("2023-06-01")
        d.loc[1, "last_trade"] = pd.Timestamp("2023-12-15")
        return d

    def no_bars(d: pd.DataFrame) -> pd.DataFrame:
        return d[d["month"] == 202403].reset_index(drop=True)

    t = _edit("contracts", expired)
    with pytest.raises(SnapshotError, match="does not overlap"):
        validate(replace(t, bars=no_bars(t.bars.copy())))


def test_errors_never_carry_prices() -> None:
    with pytest.raises(SnapshotError) as err:
        validate(_set("bars", 0, "high", 19199))
    assert "1919" not in str(err.value)


def _with_indices() -> FuturesTables:
    ix = pd.DataFrame({"index": _str(["VIX", "VIX", "VXN"]),
                       "date": _dates(["2024-01-02", "2024-01-03", "2024-01-03"]),
                       "close": _str(["17.5", "18.25", "20"])})  # fmt: skip
    return replace(valid(), indices=ix)


def test_indices_are_optional_kept_exactly_and_part_of_the_id(tmp_path: Path) -> None:
    # Decision 0073: snapshots written before indices existed keep their ids and read
    # back with none; a snapshot with them lists the file and has its own id.
    plain = write_futures_snapshot(tmp_path / "p", valid(), as_of=AS_OF, source=SOURCE)
    with_ix = write_futures_snapshot(tmp_path / "i", _with_indices(), as_of=AS_OF, source=SOURCE)
    assert plain != with_ix
    p, i = read_futures_snapshot(tmp_path / "p"), read_futures_snapshot(tmp_path / "i")
    assert p.tables.indices is None and "indices.parquet" not in p.manifest["files"]  # type: ignore[operator]
    assert i.tables.indices is not None
    expected = _with_indices().indices
    assert expected is not None
    pd.testing.assert_frame_equal(i.tables.indices, expected, check_dtype=True)
    (tmp_path / "i/indices.parquet").rename(tmp_path / "p/indices.parquet")
    with pytest.raises(SnapshotError, match="unexpected files"):  # not on the manifest
        read_futures_snapshot(tmp_path / "p")
    with pytest.raises(SnapshotError, match="unexpected files"):  # listed, but gone
        read_futures_snapshot(tmp_path / "i")


def test_an_index_close_after_as_of_is_refused(tmp_path: Path) -> None:
    # A snapshot cut before a holdout must not carry index values from inside it.
    t = _with_indices()
    assert t.indices is not None
    t.indices.loc[2, "date"] = pd.Timestamp("2024-01-08")
    with pytest.raises(SnapshotError, match="run past as_of"):
        write_futures_snapshot(tmp_path / "s", t, as_of=AS_OF, source=SOURCE)


@pytest.mark.parametrize(
    ("col", "value", "reason"),
    [("close", "0", "positive decimals"), ("close", "-1", "positive decimals"),
     ("close", "1e1", "positive decimals"), ("index", "vix", "capital letters"),
     ("index", "VIX", "duplicate")],
)  # fmt: skip
def test_bad_index_rows_are_refused(col: str, value: str, reason: str) -> None:
    t = _with_indices()
    assert t.indices is not None
    if reason == "duplicate":
        t.indices.loc[2, "index"] = "VIX"  # VIX on the 3rd is already there
    else:
        t.indices.loc[0, col] = value
    with pytest.raises(SnapshotError, match=reason):
        validate(t)
