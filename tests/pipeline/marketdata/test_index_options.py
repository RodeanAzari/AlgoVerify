"""SPX options snapshots from raw files, and the PUT check's inputs (decision 0077).

A synthetic window from 12 February to 22 March 2024: one SPX March put (and a decoy
SPXW put of the same strike and day) quoted at every close, the 16 February roll with an
11:00 SPXW chain whose parity gives the spot, and trades in the new put from 11:30.
"""

import hashlib
import json
import math
from datetime import date
from pathlib import Path

import exchange_calendars
import pandas as pd
import pytest

from pipeline.marketdata.index_options import build, read_snapshot, session_close, write_snapshot
from pipeline.marketdata.snapshot import SnapshotError
from pipeline.put_check import compare, compute, roll_details
from tests.pipeline.marketdata.opra_files import quote, trade, write_dbn

FIRST, END = date(2024, 2, 12), date(2024, 3, 22)
NY = "America/New_York"
E9 = 10**9
MAR_PUT, APR_PUT = "SPX   240315P05000000", "SPX   240419P05000000"
DECOY = "SPXW  240315P05000000"
LOWER = "SPX   240315P04995000"
HIGHER = "SPX   240315P05005000"


CROSSED_DAY = date(2024, 2, 20)


def ny(d: date, hm: str) -> pd.Timestamp:
    return pd.Timestamp(f"{d} {hm}", tz=NY).tz_convert("UTC")


def sums(folder: Path) -> None:
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (folder / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(folder)}\n"
            for p in files
        )
    )


def put_mid(d: date) -> float:
    return 20.0 + (d - FIRST).days * 0.1


def make_raw(
    root: Path,
    *,
    close_hm: str = "16:00",
    no_trades: bool = False,
    twin: bool = False,
    crossed: bool = False,
    traded: int = 2,
    one_sided: date | None = None,
    no_bid: date | None = None,
    noon: bool = False,
) -> tuple[Path, Path]:
    opra, inputs = root / "opra", root / "inputs"
    spx, spxw = opra / "SPX.OPT", opra / "SPXW.OPT"
    cal = exchange_calendars.get_calendar("XNYS")
    for s in cal.sessions_in_range(FIRST.isoformat(), END.isoformat()):
        d = s.date()
        t = ny(d, close_hm)
        m = round(put_mid(d) * E9)
        ids = {1: MAR_PUT, 2: DECOY, 3: APR_PUT}
        recs = [
            quote(1, t, m - E9 // 10, 0, 10, 0)  # no offer
            if d == one_sided
            else quote(1, t, 0, m + E9 // 10, 0, 10)  # no bid
            if d == no_bid
            else quote(1, t, m - E9 // 10, m + E9 // 10),
            quote(2, t, 3 * E9, 2 * E9) if crossed and d == CROSSED_DAY else quote(2, t, 1, 2 * E9),
            quote(3, t, m, m + E9 // 5),
        ]
        write_dbn(
            spx / "cbbo-1m-close" / f"{d}.dbn.zst", "cbbo-1m", d, ids, recs, start=ny(d, "16:00")
        )
    for d in (date(2024, 2, 16), date(2024, 3, 15)):
        nxt = "240315" if d.month == 2 else "240419"
        eleven = ny(d, "11:00")
        spx_ids = {
            1: f"SPX   {nxt}P04995000",
            2: f"SPX   {nxt}P05000000",
            3: f"SPX   {nxt}P05005000",
        }
        write_dbn(
            spx / "cbbo-1m-1100" / f"{d}.dbn.zst",
            "cbbo-1m",
            d,
            spx_ids,
            [quote(i, eleven, (17 + i) * E9, (19 + i) * E9) for i in spx_ids],  # 5000: 19 x 21
            start=eleven,
        )
        w = {
            11: "SPXW  240216C04990000",
            12: "SPXW  240216P04990000",
            13: "SPXW  240216C05000000",
            14: "SPXW  240216P05000000",
            15: "SPXW  240216C05010000",
            16: "SPXW  240216P05010000",
        }
        mids = {11: 15.0, 12: 3.0, 13: 12.0, 14: 10.0, 15: 4.0, 16: 13.0}  # parity at 5000: 5002
        write_dbn(
            spxw / "cbbo-1m-1100" / f"{d}.dbn.zst",
            "cbbo-1m",
            d,
            w,
            [quote(i, eleven, round((mids[i] - 0.1) * E9), round((mids[i] + 0.1) * E9)) for i in w],
            start=eleven,
        )
        if noon:
            twelve = ny(d, "12:00")
            write_dbn(
                spx / "cbbo-1m-1200" / f"{d}.dbn.zst",
                "cbbo-1m",
                d,
                spx_ids,
                [quote(i, twelve, (15 + i) * E9, (17 + i) * E9) for i in spx_ids],  # 5000: 17
                start=twelve,
            )
        t0 = ny(d, "11:31")
        trades = (
            []
            if no_trades
            else [
                trade(traded, t0, 20 * E9, 1),
                trade(traded, t0 + pd.Timedelta(minutes=1), 21 * E9, 3),
            ]
        )
        if twin:  # a second fill of the first print: an identical record
            trades.insert(1, trade(2, t0, 20 * E9, 1))
        write_dbn(
            spx / "trades-1130" / f"{d}.dbn.zst",
            "trades",
            d,
            spx_ids,
            trades,
            start=ny(d, "11:30"),
            end=ny(d, "12:00"),
        )
    (inputs / "settlement").mkdir(parents=True)
    (inputs / "settlement" / "2024.json").write_text(
        json.dumps(
            {
                "data": [
                    {
                        "description": "S&P 500 (SET)",
                        "settlement_symbol": "SET",
                        "expiration_date": e,
                        "settlement_value": v,
                    }
                    for e, v in (("2024-02-16", 5010.0), ("2024-03-15", 5100.0))
                ]
            }
        )
    )
    (inputs / "treasury").mkdir()
    rows = "".join(
        f"{d:%m/%d/%Y},5.25,5.3,5.20,5.3\n" for d in pd.bdate_range("2024-02-01", "2024-03-29").date
    )
    (inputs / "treasury" / "bills-2024.csv").write_text(
        'Date,"4 WEEKS BANK DISCOUNT","4 WEEKS COUPON EQUIVALENT","13 WEEKS BANK DISCOUNT",'
        '"13 WEEKS COUPON EQUIVALENT"\n' + rows
    )
    for folder in (spx, spxw, inputs):
        sums(folder)
    return opra, inputs


def test_build_write_read(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    tables, source = build(opra, inputs, FIRST, END)
    sid = write_snapshot(tmp_path / "snap", tables, as_of=END, source=source)
    snap = read_snapshot(tmp_path / "snap")
    assert snap.snapshot_id == sid and snap.as_of == END
    t = snap.tables
    assert len(t.sessions) == 29  # 12 Feb to 22 Mar, less Presidents' Day
    assert t.sessions["close"].iloc[0] == ny(FIRST, "16:00")
    assert len(t.close_quotes) == 29 * 3
    assert sorted(t.roll_trades["date"].dt.date.unique()) == [date(2024, 2, 16), date(2024, 3, 15)]
    assert set(t.quotes_1100["root"]) == {"SPX", "SPXW"}
    assert t.settlements["set_value"].tolist() == ["5010.0", "5100.0"]
    assert source["half_days_closed_at_1300"] == [] and source["crossed_quotes_blanked"] == []


def test_data_end_cuts_everything(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    tables, _ = build(opra, inputs, FIRST, date(2024, 3, 1))
    for name, df in tables.items():
        col = "expiry" if name == "settlements" else "date"
        assert (df[col] <= pd.Timestamp("2024-03-01")).all(), name
    assert tables.settlements["expiry"].dt.date.tolist() == [date(2024, 2, 16)]


def test_a_close_stamped_at_another_minute_is_refused(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, close_hm="15:59")
    with pytest.raises(SnapshotError, match="no quotes stamped"):
        build(opra, inputs, FIRST, END)


def test_a_changed_raw_file_is_refused(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    f = opra / "SPX.OPT" / "cbbo-1m-close" / "2024-02-20.dbn.zst"
    data = f.read_bytes()
    write_dbn(
        f,
        "cbbo-1m",
        date(2024, 2, 20),
        {1: MAR_PUT},
        [quote(1, ny(date(2024, 2, 20), "16:00"), 1, 2)],
    )
    assert f.read_bytes() != data
    with pytest.raises(SnapshotError, match="SHA256SUMS"):
        build(opra, inputs, FIRST, END)


def test_a_roll_without_trades_is_refused(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, no_trades=True)
    with pytest.raises(SnapshotError, match="no SPX trades"):
        build(opra, inputs, FIRST, END)


def test_a_missing_set_is_refused(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    (inputs / "settlement" / "2024.json").write_text(json.dumps({"data": []}))
    with pytest.raises(SnapshotError, match="no SET"):
        build(opra, inputs, FIRST, END)


def test_snapshot_files_are_checked(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    tables, source = build(opra, inputs, FIRST, END)
    write_snapshot(tmp_path / "snap", tables, as_of=END, source=source)
    p = tmp_path / "snap" / "bill_rates.parquet"
    tables.bill_rates.head(3).to_parquet(p, index=False)
    with pytest.raises(SnapshotError, match="hash"):
        read_snapshot(tmp_path / "snap")
    with pytest.raises(SnapshotError, match="not empty"):
        write_snapshot(tmp_path / "snap", tables, as_of=END, source=source)
    with pytest.raises(SnapshotError, match="after as_of"):
        write_snapshot(tmp_path / "early", tables, as_of=date(2024, 3, 1), source=source)


def test_put_check_inputs(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path)
    tables, _ = build(opra, inputs, FIRST, END)
    (r,) = roll_details(tables)
    assert r.day == date(2024, 2, 16) and r.expiry == date(2024, 3, 15)
    assert r.spot == pytest.approx(5002.0)  # parity at 5000: 5000 + 12 - 10
    assert r.strike == 5000.0  # 5005 is above the spot
    assert r.price == pytest.approx(20.75)  # (20 x 1 + 21 x 3) / 4
    assert r.trades == 2 and r.spot_expiry == date(2024, 2, 16)
    days, _ = compute(tables, 100.0)
    assert days[0].date == date(2024, 2, 16) and days[-1].date == date(2024, 3, 14)
    # Valued at the SPX March put's mid every day, never the SPXW decoy's.
    for d in days:
        assert d.level == pytest.approx(d.m1 + d.m3 - d.n * put_mid(d.date), rel=1e-12)


def test_identical_trade_records_are_separate_fills(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, twin=True)
    tables, _ = build(opra, inputs, FIRST, END)
    feb = tables.roll_trades[tables.roll_trades["date"] == pd.Timestamp("2024-02-16")]
    assert feb["row"].tolist() == [0, 1, 2]
    (r,) = roll_details(tables)
    assert r.trades == 3 and r.price == pytest.approx(20.6)  # (20 x 2 + 21 x 3) / 5


def test_a_crossed_quote_is_blanked_and_listed(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, crossed=True)
    tables, source = build(opra, inputs, FIRST, END)
    q = tables.close_quotes
    decoy = q[(q["root"] == "SPXW") & (q["date"] == pd.Timestamp(CROSSED_DAY))]
    assert decoy["bid_e9"].isna().all() and decoy["ask_e9"].isna().all()
    assert q["bid_e9"].notna().sum() == len(q) - 1  # nothing else touched
    assert source["crossed_quotes_blanked"] == [
        {
            "table": "close_quotes",
            "date": "2024-02-20",
            "contract": "SPXW 2024-03-15 P 5000000",
            "bid_e9": 3 * E9,
            "ask_e9": 2 * E9,
        }
    ]
    write_snapshot(tmp_path / "snap", tables, as_of=END, source=source)  # validates


def test_a_roll_without_trades_in_its_put_takes_the_1200_bid(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, traded=1, noon=True)  # trades in the 4995 put only
    tables, _ = build(opra, inputs, FIRST, END)
    assert len(tables.quotes_1200) == 6  # both roll dates, three contracts
    (r,) = roll_details(tables)
    assert r.strike == 5000.0 and r.trades == 0
    assert r.price == pytest.approx(17.0)  # the 5000 put's 12:00 bid: not 11:00's, not 4995's


def test_a_roll_without_trades_or_a_1200_quote_is_refused(tmp_path: Path) -> None:
    opra, inputs = make_raw(tmp_path, traded=1)
    tables, _ = build(opra, inputs, FIRST, END)
    assert tables.quotes_1200.empty
    with pytest.raises(ValueError, match="no single 12:00 bid"):
        roll_details(tables)


def test_a_one_sided_close_leaves_that_day_unpriced(tmp_path: Path) -> None:
    gap, gap2 = date(2024, 2, 27), date(2024, 3, 5)
    opra, inputs = make_raw(tmp_path, one_sided=gap, no_bid=gap2)
    tables, _ = build(opra, inputs, FIRST, END)
    days, _ = compute(tables, 100.0)
    unpriced = [d.date for d in days if math.isnan(d.level)]
    assert unpriced == [gap, gap2]  # valued at neither half the bid nor half the ask
    base, _ = compute(build(*make_raw(tmp_path / "b"), FIRST, END)[0], 100.0)
    for d, b in zip(days, base, strict=True):
        if d.date not in (gap, gap2):
            assert d.level == b.level  # the mid feeds no state
    cboe = {b.date: b.level for b in base}
    result = compare(days, cboe)
    assert result["unpriced_days"] == 2 and result["days"] == len(days) - 2
    assert result["final_ratio"] == pytest.approx(1.0, abs=1e-12)


def test_monthly_expiry_matching() -> None:
    from pipeline.put_check import _monthly

    e = pd.Series(
        pd.to_datetime(["2013-05-18", "2013-05-17", "2013-05-20", "2014-04-19", "2024-03-15"])
    )
    # A Saturday listing date (to 2015) and the Friday itself match; the Monday after does not.
    assert _monthly(e, date(2013, 5, 17)).tolist() == [True, True, False, False, False]
    # Good Friday 2014: rolled Thursday 17 April, listed Saturday 19 April.
    assert _monthly(e, date(2014, 4, 17)).tolist() == [False, False, False, True, False]


BLACK_FRIDAY = date(2023, 11, 24)  # a half day: market close 13:00, SPX options 13:15


def write_half_day(spx: Path, *, at_1315: list[str], at_1300: list[str]) -> None:
    """The two closing files of BLACK_FRIDAY, each with one quote per stamp listed."""
    ids = {1: "SPX   231215P04500000"}
    for sub, stamps, start in (
        ("cbbo-1m-close-1315", at_1315, "13:15"),
        ("cbbo-1m-close", at_1300, "13:00"),
    ):
        recs = [quote(1, ny(BLACK_FRIDAY, hm), 9 * E9, 10 * E9) for hm in stamps]
        write_dbn(
            spx / sub / f"{BLACK_FRIDAY}.dbn.zst",
            "cbbo-1m",
            BLACK_FRIDAY,
            ids,
            recs,
            start=ny(BLACK_FRIDAY, start),
        )


def half_day_close(spx: Path) -> tuple[pd.DataFrame, pd.Timestamp, list[Path]]:
    cal = exchange_calendars.get_calendar("XNYS")
    return session_close(spx, pd.Timestamp(BLACK_FRIDAY), cal)


def test_a_half_day_closes_at_1315(tmp_path: Path) -> None:
    write_half_day(tmp_path, at_1315=["13:15"], at_1300=["13:00"])
    q, instant, paths = half_day_close(tmp_path)
    assert instant == ny(BLACK_FRIDAY, "13:15")
    assert len(q) == 1 and paths == [tmp_path / "cbbo-1m-close-1315" / f"{BLACK_FRIDAY}.dbn.zst"]


def test_an_empty_1315_file_falls_back_to_the_1300_close(tmp_path: Path) -> None:
    write_half_day(tmp_path, at_1315=[], at_1300=["13:00"])
    q, instant, paths = half_day_close(tmp_path)
    assert instant == ny(BLACK_FRIDAY, "13:00")
    assert len(q) == 1 and len(paths) == 2  # both files are checked against SHA256SUMS


def test_a_1315_file_with_other_stamps_is_refused_not_replaced(tmp_path: Path) -> None:
    write_half_day(tmp_path, at_1315=["13:14"], at_1300=["13:00"])
    with pytest.raises(SnapshotError, match="no quotes stamped"):
        half_day_close(tmp_path)


def test_no_close_at_all_on_a_half_day_is_refused(tmp_path: Path) -> None:
    write_half_day(tmp_path, at_1315=[], at_1300=[])
    with pytest.raises(SnapshotError, match="13:15 empty"):
        half_day_close(tmp_path)
