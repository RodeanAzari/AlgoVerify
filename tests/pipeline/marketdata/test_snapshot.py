"""Snapshot format: round trip, tamper detection and every validation rule.

Why it matters: a run pins one snapshot and records its id (docs/02), so the id must
change with any byte of data, and bad data must be refused with the rule named rather
than filled or dropped (CLAUDE.md: never drop or fill missing data silently). The
listing-window and membership rules are what keep delisted names and point-in-time
membership honest.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex
from pipeline.marketdata.snapshot import (
    SnapshotError,
    SnapshotTables,
    read_snapshot,
    validate,
    write_snapshot,
)

D = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]).as_unit(
    "ns"
)
AS_OF = date(2020, 1, 8)
SOURCE: dict[str, JSONValue] = {"kind": "test"}


def _str(values: list[str]) -> pd.Series:
    return pd.Series(values, dtype="str")


def valid() -> SnapshotTables:
    """A lists on day 0 and stays; B lists on day 1 and delists on day 4."""
    price_rows = [("A", D[i], 100_000 + i) for i in range(5)] + [
        ("B", D[i], 50_000 + i) for i in (1, 2, 3)
    ]
    prices = pd.DataFrame(price_rows, columns=["security_id", "date", "close_e4"])
    prices["security_id"] = prices["security_id"].astype("str")
    prices.insert(2, "open_e4", prices["close_e4"])
    prices.insert(3, "high_e4", prices["close_e4"] + 10)
    prices.insert(4, "low_e4", prices["close_e4"] - 10)
    prices["volume"] = pd.Series([1000] * len(prices), dtype="int64")
    return SnapshotTables(
        sessions=pd.DataFrame({"date": D}),
        securities=pd.DataFrame(
            {
                "security_id": _str(["A", "B"]),
                "symbol": _str(["AAA", "BBB"]),
                "listed_on": [D[0], D[1]],
                "delisted_on": pd.DatetimeIndex([pd.NaT, D[4]]),
            }
        ),
        prices=prices,
        splits=pd.DataFrame(
            {"security_id": _str(["A"]), "ex_date": [D[2]], "ratio_to": [2], "ratio_from": [1]}
        ),
        dividends=pd.DataFrame(
            {"security_id": _str(["A"]), "ex_date": [D[3]], "amount_e4": [5_000]}
        ),
        membership=pd.DataFrame(
            {
                "index_id": _str(["IDX", "IDX"]),
                "security_id": _str(["A", "B"]),
                "from_date": [D[0], D[1]],
                "to_date": pd.DatetimeIndex([pd.NaT, D[4]]),
            }
        ),
    )


def test_valid_tables_pass() -> None:
    validate(valid())


def test_round_trip_keeps_data_and_id(tmp_path: Path) -> None:
    snapshot_id = write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    snap = read_snapshot(tmp_path / "s")
    assert snap.snapshot_id == snapshot_id
    assert snapshot_id == sha256_hex(canonical_json(snap.manifest))
    for (name, got), (_, want) in zip(snap.tables.items(), valid().items(), strict=True):
        pd.testing.assert_frame_equal(
            got, want.sort_values(list(want.columns[:2])).reset_index(drop=True), obj=name
        )


def test_same_data_gives_the_same_id_and_any_change_a_new_one(tmp_path: Path) -> None:
    first = write_snapshot(tmp_path / "a", valid(), as_of=AS_OF, source=SOURCE)
    again = write_snapshot(tmp_path / "b", valid(), as_of=AS_OF, source=SOURCE)
    assert first == again
    t = valid()
    t.prices.loc[0, "volume"] = 1001
    assert write_snapshot(tmp_path / "c", t, as_of=AS_OF, source=SOURCE) != first
    other_source = write_snapshot(tmp_path / "d", valid(), as_of=AS_OF, source={"kind": "x"})
    assert other_source != first


def test_tampered_file_is_refused(tmp_path: Path) -> None:
    write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    path = tmp_path / "s" / "prices.parquet"
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    path.write_bytes(bytes(data))
    with pytest.raises(SnapshotError, match="hash does not match"):
        read_snapshot(tmp_path / "s")


def test_extra_file_is_refused(tmp_path: Path) -> None:
    write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    (tmp_path / "s" / "notes.txt").write_text("x")
    with pytest.raises(SnapshotError, match="unexpected files"):
        read_snapshot(tmp_path / "s")


def test_edited_manifest_is_refused(tmp_path: Path) -> None:
    write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    manifest = tmp_path / "s" / "manifest.json"
    manifest.write_text(manifest.read_text().replace('"format":1', '"format": 1'))
    with pytest.raises(SnapshotError, match="canonical"):
        read_snapshot(tmp_path / "s")


def test_existing_snapshot_is_never_overwritten(tmp_path: Path) -> None:
    write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)
    with pytest.raises(SnapshotError, match="not empty"):
        write_snapshot(tmp_path / "s", valid(), as_of=AS_OF, source=SOURCE)


def test_sessions_after_as_of_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="past as_of"):
        write_snapshot(tmp_path / "s", valid(), as_of=date(2020, 1, 7), source=SOURCE)


def _drop(
    table: str, mask: Callable[[pd.DataFrame], pd.Series]
) -> Callable[[SnapshotTables], SnapshotTables]:
    def apply(t: SnapshotTables) -> SnapshotTables:
        df = getattr(t, table)
        return replace(t, **{table: df[~mask(df)].reset_index(drop=True)})

    return apply


def _set(
    table: str, row: int, col: str, value: object
) -> Callable[[SnapshotTables], SnapshotTables]:
    def apply(t: SnapshotTables) -> SnapshotTables:
        df = getattr(t, table).copy()
        df.loc[row, col] = value
        return replace(t, **{table: df})

    return apply


def _dup(table: str) -> Callable[[SnapshotTables], SnapshotTables]:
    def apply(t: SnapshotTables) -> SnapshotTables:
        df = getattr(t, table)
        return replace(t, **{table: pd.concat([df, df.iloc[[0]]], ignore_index=True)})

    return apply


def _cast(table: str, col: str, dtype: str) -> Callable[[SnapshotTables], SnapshotTables]:
    def apply(t: SnapshotTables) -> SnapshotTables:
        df = getattr(t, table).copy()
        df[col] = df[col].astype(dtype)
        return replace(t, **{table: df})

    return apply


BROKEN = {
    "missing session inside window": (
        _drop("prices", lambda p: (p["security_id"] == "A") & (p["date"] == D[2])),
        "missing sessions",
    ),
    "price before listing": (
        _set("securities", 1, "listed_on", D[2]),
        "outside the listing window",
    ),
    "price on delisting day": (
        _set("securities", 1, "delisted_on", D[3]),
        "outside the listing window",
    ),
    "delisted before listed": (_set("securities", 1, "delisted_on", D[1]), "after listed_on"),
    "listed on a holiday": (
        _set("securities", 0, "listed_on", pd.Timestamp("2020-01-04")),
        "not an exchange session",
    ),
    "price on a non-session": (
        _set("prices", 0, "date", pd.Timestamp("2020-01-01")),
        "not an exchange session",
    ),
    "duplicate price row": (_dup("prices"), "duplicate"),
    "unknown security": (_set("prices", 0, "security_id", "Z"), "unknown security_id"),
    "zero price": (_set("prices", 0, "close_e4", 0), "at least 1"),
    "low above close": (_set("prices", 0, "low_e4", 200_000), "low must be"),
    "high below open": (_set("prices", 0, "high_e4", 1), "low must be"),
    "negative volume": (_set("prices", 0, "volume", -1), "volume"),
    "float prices": (_cast("prices", "close_e4", "float64"), "int64"),
    "timezone on dates": (
        lambda t: replace(t, sessions=pd.DataFrame({"date": D.tz_localize("UTC")})),
        "tz-naive",
    ),
    "time of day on a date": (
        _set("dividends", 0, "ex_date", D[3] + pd.Timedelta(hours=16)),
        "midnight",
    ),
    "missing listed_on": (_set("securities", 0, "listed_on", pd.NaT), "listed_on is missing"),
    "empty security id": (_set("securities", 0, "symbol", ""), "non-empty strings"),
    "wrong column order": (
        lambda t: replace(t, splits=t.splits[["security_id", "ex_date", "ratio_from", "ratio_to"]]),
        "columns must be",
    ),
    "split on first session": (_set("splits", 0, "ex_date", D[0]), "after the first session"),
    "dividend after delisting": (
        lambda t: replace(t, dividends=t.dividends.assign(security_id=_str(["B"]), ex_date=[D[4]])),
        "before delisting",
    ),
    "split ratio 1:1": (_set("splits", 0, "ratio_from", 2), "differ"),
    "split ratio zero": (_set("splits", 0, "ratio_to", 0), "positive"),
    "dividend at previous close": (
        _set("dividends", 0, "amount_e4", 100_002),
        "below the previous close",
    ),
    "zero dividend": (_set("dividends", 0, "amount_e4", 0), "positive"),
    "member before listing": (
        _set("membership", 1, "from_date", D[0]),
        "outside the listing window",
    ),
    "delisted member never leaves": (
        _set("membership", 1, "to_date", pd.NaT),
        "outside the listing window",
    ),
    "membership ends before it starts": (_set("membership", 0, "to_date", D[0]), "after from_date"),
    "overlapping membership": (
        lambda t: replace(
            t,
            membership=pd.concat(
                [t.membership, t.membership.iloc[[0]].assign(from_date=[D[2]], to_date=[D[3]])],
                ignore_index=True,
            ),
        ),
        "overlapping",
    ),
    "sessions out of order": (
        lambda t: replace(t, sessions=t.sessions.iloc[::-1].reset_index(drop=True)),
        "increase",
    ),
}


@pytest.mark.parametrize("case", list(BROKEN))
def test_broken_rule_is_refused(case: str, tmp_path: Path) -> None:
    breaker, message = BROKEN[case]
    tables = breaker(valid())
    with pytest.raises(SnapshotError, match=message):
        validate(tables)
    with pytest.raises(SnapshotError):
        write_snapshot(tmp_path / "s", tables, as_of=AS_OF, source=SOURCE)
    assert not (tmp_path / "s").exists()


def test_error_messages_never_contain_prices() -> None:
    # Vendor prices must not leak into logs (CLAUDE.md rule 14); keys and dates only.
    with pytest.raises(SnapshotError) as err:
        validate(_set("prices", 0, "low_e4", 200_000)(valid()))
    assert "200000" not in str(err.value)
    assert "100000" not in str(err.value)
