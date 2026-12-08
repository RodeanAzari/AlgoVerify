# ruff: noqa: E501  (the fixture tables read best one record per line)
"""Databento adapter: every rule, on hand-made files in Databento's CSV layout.

Why it matters: this is the path from the owner's purchased NQ data to every backtest.
The rules here come from what the real files showed on 1 December 2026 (decision
0027): Databento reuses instrument ids (an id that was a calendar spread later names an
outright), prices are integers in 1e-9 dollars, and exchange_calendars applies today's
CME hours to every year, so some real bars fall outside its sessions. A wrong match,
a rounded price or a silently dropped bar would change every result. The fixtures are
made up; vendor data never enters the repo (CLAUDE.md rules 9 and 14).
"""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.databento import AdapterError, build_snapshot, read_definitions
from pipeline.marketdata.futures import read_futures_snapshot

NY = "America/New_York"
# After the fixture's data, so these snapshots may be written anywhere (decision 0045).
HOLDOUT = HoldoutWindows(version=1, note="test", starts={"NQ": date(2025, 1, 1)})
E9 = 10**9
TICK = 250_000_000  # 0.25 in 1e-9 dollars
DEF_HEADER = ("ts_recv,instrument_id,raw_symbol,instrument_class,asset,min_price_increment,"
              "min_price_increment_amount,currency,expiration,activation,maturity_year,"
              "maturity_month")  # fmt: skip
BAR_HEADER = "ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"


def ns(text: str) -> int:
    """New York wall time to nanoseconds since the epoch."""
    return int(pd.Timestamp(text, tz=NY).value)


def _definition(recv: str, iid: int, sym: str, cls: str, exp: str, act: str, ym: int) -> str:
    return (f"{ns(recv)},{iid},{sym},{cls},NQ,{TICK},50000000,USD,{ns(exp)},{ns(act)},"
            f"{ym // 100},{ym % 100}")  # fmt: skip


def _bar(when: str, iid: int, sym: str, ticks: int = 72_000, volume: int = 5) -> str:
    p = ticks * TICK
    return f"{ns(when)},33,1,{iid},{p},{p + TICK},{p - TICK},{p},{volume},{sym}"


DEFINITIONS = [
    _definition("2024-03-01 00:00", 750, "NQH4", "F", "2024-03-15 09:30", "2022-12-16 09:30", 202403),
    # June's activation was revised; the later definition counts.
    _definition("2024-03-01 00:00", 13743, "NQM4", "F", "2024-06-21 09:30", "2023-03-17 09:30", 202406),
    _definition("2024-03-02 00:00", 13743, "NQM4", "F", "2024-06-21 09:30", "2023-03-17 17:30", 202406),
    # Id 999 is a calendar spread first and an outright (September) later.
    _definition("2024-03-01 00:00", 999, "NQH4-NQM4", "S", "2024-03-15 09:30", "2023-03-17 09:30", 202403),
    _definition("2024-03-14 00:00", 999, "NQU4", "F", "2024-09-20 09:30", "2023-06-16 09:30", 202409),
    # Id 750 also names another outright (as NQM0 did in 2010 and 2020).
    _definition("2024-03-13 00:00", 750, "NQZ4", "F", "2024-12-20 09:30", "2023-09-15 09:30", 202412),
]  # fmt: skip

BARS = [
    _bar("2024-03-11 10:00", 750, "NQH4"),
    _bar("2024-03-11 10:00", 13743, "NQM4", 72_040),
    _bar("2024-03-11 10:01", 999, "NQH4-NQM4", -160),  # spread: not stored, counted
    _bar("2024-03-12 17:05", 750, "NQH4"),  # in the 17:00-18:00 break: excluded
    _bar("2024-03-14 11:00", 999, "NQU4", 72_100),  # id 999 as an outright
    _bar("2024-03-14 11:00", 750, "NQZ4", 72_200),  # id 750 as December
    _bar("2024-03-15 09:29", 750, "NQH4"),  # the last minute before expiry
    _bar("2024-03-15 09:30", 750, "NQH4"),  # at expiry: excluded
    _bar("2024-03-17 18:05", 13743, "NQM4"),  # Sunday evening, session 18 March: after data end
]


def _raw(tmp: Path, bars: list[str] = BARS, definitions: list[str] = DEFINITIONS) -> Path:
    raw = tmp / "raw"
    (raw / "ohlcv-1m").mkdir(parents=True)
    (raw / "definition").mkdir()
    (raw / "ohlcv-1m/2024.csv").write_text("\n".join([BAR_HEADER, *bars]) + "\n")
    (raw / "definition/all.csv").write_text("\n".join([DEF_HEADER, *definitions]) + "\n")
    (raw / "condition.json").write_text(json.dumps(
        [{"date": "2024-03-12", "condition": "degraded"}, {"date": "2024-03-13", "condition": "available"}]
    ))  # fmt: skip
    (raw / "SHA256SUMS").write_text("made-up\n")
    return raw


def _build(tmp: Path, **kw: list[str]) -> Path:
    out = tmp / "snap"
    build_snapshot(_raw(tmp, **kw), out, root="NQ", calendar="CMES", data_end=date(2024, 3, 16),
                   holdout=HOLDOUT)  # fmt: skip
    return out


def test_bars_become_ticks_matched_on_id_and_symbol(tmp_path: Path) -> None:
    snap = read_futures_snapshot(_build(tmp_path))
    b = snap.tables.bars
    assert list(zip(b["month"], b["close"], strict=True)) == [
        (202403, 72_000), (202403, 72_000), (202406, 72_040), (202409, 72_100), (202412, 72_200)
    ]  # fmt: skip
    assert snap.tables.roots.iloc[0][["tick_size", "multiplier"]].tolist() == ["0.25", "20"]
    first = b.iloc[0]
    assert (first["open"], first["high"], first["low"], first["volume"]) == (
        72_000,
        72_001,
        71_999,
        5,
    )


def test_contract_life_from_activation_and_expiration(tmp_path: Path) -> None:
    c = read_futures_snapshot(_build(tmp_path)).tables.contracts.set_index("month")
    assert c.loc[202403, "last_trade"] == pd.Timestamp("2024-03-15")  # expires 09:30 that day
    assert c.loc[202403, "first_trade"] == pd.Timestamp("2022-12-16")
    # Activated 17:30, in the daily break: the next session (labelled the next day).
    assert c.loc[202406, "first_trade"] == pd.Timestamp("2023-03-20")


def test_every_exclusion_is_recorded_by_reason_and_date(tmp_path: Path) -> None:
    source = read_futures_snapshot(_build(tmp_path)).manifest["source"]
    assert isinstance(source, dict)
    assert source["excluded"] == {
        "after_last_complete_session": {"count": 1, "by_ny_date": {"2024-03-17": 1}},
        "at_or_after_expiration": {"count": 1, "by_ny_date": {"2024-03-15": 1}},
        "outside_calendar_sessions": {"count": 1, "by_ny_date": {"2024-03-12": 1}},
    }
    assert source["calendar_spread_bars_not_stored"] == 1
    assert source["degraded_dates"] == ["2024-03-12"]
    assert source["vendor"] == "databento"


def test_off_grid_price_is_refused_not_rounded(tmp_path: Path) -> None:
    bad = [*BARS[:1], BARS[1].replace(str(72_040 * TICK), str(72_040 * TICK + 1), 1)]
    with pytest.raises(AdapterError, match="tick grid"):
        _build(tmp_path, bars=bad)


def test_outright_without_definition_is_refused(tmp_path: Path) -> None:
    with pytest.raises(AdapterError, match="no definition"):
        _build(tmp_path, bars=[*BARS, _bar("2024-03-11 11:00", 999, "NQZ4")])


def test_an_id_matched_on_id_alone_would_be_wrong(tmp_path: Path) -> None:
    # Before 14 March id 999 was the spread; its bars must not become NQU4 bars.
    b = read_futures_snapshot(_build(tmp_path)).tables.bars
    assert (b[b["month"] == 202409]["time"] >= pd.Timestamp("2024-03-14", tz=NY)).all()


def test_unknown_symbols_and_conflicting_definitions_are_refused(tmp_path: Path) -> None:
    with pytest.raises(AdapterError, match="neither outrights nor spreads"):
        _build(tmp_path / "a", bars=[*BARS, _bar("2024-03-11 11:00", 5, "ESH4")])
    clash = [*DEFINITIONS, _definition("2024-03-01 00:00", 4, "NQH14", "F", "2024-03-15 09:30",
                                       "2022-12-16 09:30", 202403)]  # fmt: skip
    with pytest.raises(AdapterError, match="share a contract month"):
        _build(tmp_path / "b", definitions=clash)


def test_root_without_known_multiplier_is_refused(tmp_path: Path) -> None:
    defs = [d.replace(",NQ,", ",ES,").replace("NQ", "ES") for d in DEFINITIONS]
    bars = [b.replace("NQ", "ES") for b in BARS]
    raw = _raw(tmp_path, bars=bars, definitions=defs)
    with pytest.raises(AdapterError, match="multiplier"):
        build_snapshot(raw, tmp_path / "s", root="ES", calendar="CMES", data_end=date(2024, 3, 16),
                       holdout=HOLDOUT)  # fmt: skip


def test_latest_definition_wins(tmp_path: Path) -> None:
    d = read_definitions(_raw(tmp_path) / "definition/all.csv", "NQ")
    assert sorted(d["month"]) == [202403, 202406, 202409, 202412]
    assert d.loc[(13743, "NQM4"), "activation"] == ns("2023-03-17 17:30")


def test_same_files_same_snapshot_id(tmp_path: Path) -> None:
    a = read_futures_snapshot(_build(tmp_path / "a")).snapshot_id
    b = read_futures_snapshot(_build(tmp_path / "b")).snapshot_id
    assert a == b


def test_a_session_cut_by_the_data_end_is_not_kept(tmp_path: Path) -> None:
    # Data ends 15 March 00:00 UTC, two hours into the 15 March session (opened 18:00
    # New York on the 14th). That session is incomplete: its bars are excluded.
    out = tmp_path / "snap"
    build_snapshot(
        _raw(tmp_path), out, root="NQ", calendar="CMES", data_end=date(2024, 3, 15), holdout=HOLDOUT
    )
    snap = read_futures_snapshot(out)
    assert snap.tables.sessions["date"].max() == pd.Timestamp("2024-03-14")
    source = snap.manifest["source"]
    assert isinstance(source, dict)
    excluded = source["excluded"]
    assert isinstance(excluded, dict)
    # The last complete session closes 14 March 17:00; three bars come after it.
    assert excluded["after_last_complete_session"] == {
        "count": 3,
        "by_ny_date": {"2024-03-15": 2, "2024-03-17": 1},
    }
