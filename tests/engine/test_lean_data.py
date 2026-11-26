"""Snapshot to LEAN files: formats checked against LEAN's own sample files.

Why it matters: LEAN pays dividends and applies splits from the factor files we write
(decision 0007), so a wrong factor silently changes every result. The layout follows
LEAN's AAPL sample: a row dated the session before each ex-date, carrying that
session's close and the cumulative factors of every later action.
"""

import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.lean_data import factor_rows, write_lean_data
from pipeline.marketdata.adjust import adjusted_close
from pipeline.marketdata.snapshot import Snapshot
from pipeline.marketdata.synthetic import SyntheticParams, generate, xnys_sessions

D = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]).as_unit(
    "ns"
)


def _prices(closes: list[int]) -> pd.DataFrame:
    return pd.DataFrame({"date": D[: len(closes)], "close_e4": [c * 10_000 for c in closes]})


def _splits(rows: list[tuple[int, int, int]]) -> pd.DataFrame:
    return pd.DataFrame(
        [(D[i], t, f) for i, t, f in rows], columns=["ex_date", "ratio_to", "ratio_from"]
    )


def _dividends(rows: list[tuple[int, int]]) -> pd.DataFrame:
    return pd.DataFrame([(D[i], a) for i, a in rows], columns=["ex_date", "amount_e4"])


def test_factor_rows_by_hand() -> None:
    # 2:1 split ex day 2 (previous close 102); $1 dividend ex day 4 (previous close 52).
    rows = factor_rows(
        _prices([100, 102, 51, 52, 50]), _splits([(2, 2, 1)]), _dividends([(4, 10_000)])
    )
    p = "0.9807692307692307692307692308"  # 51/52 to 28 significant digits
    assert rows == [
        f"20200102,{p},0.5,1",
        f"20200103,{p},0.5,102",
        f"20200107,{p},1,52",
        "20501231,1,1,0",
    ]


def test_no_actions_gives_neutral_factors() -> None:
    assert factor_rows(_prices([10, 11]), _splits([]), _dividends([])) == [
        "20200102,1,1,1",
        "20501231,1,1,0",
    ]


def test_action_on_second_session_has_no_duplicate_first_row() -> None:
    rows = factor_rows(_prices([30, 10]), _splits([(1, 1, 10)]), _dividends([]))
    assert rows == ["20200102,1,10,30", "20501231,1,1,0"]


def test_split_and_dividend_on_one_day_multiply() -> None:
    rows = factor_rows(_prices([100, 49]), _splits([(1, 2, 1)]), _dividends([(1, 20_000)]))
    assert rows[0] == "20200102,0.98,0.5,100"


@pytest.fixture(scope="module")
def snapshot() -> Snapshot:
    sessions = xnys_sessions(date(2010, 1, 4), date(2013, 12, 31))
    params = SyntheticParams(n_securities=25, index_size=5, bankruptcy_share=0.3)
    data = generate(np.random.default_rng(11), sessions, params)
    return Snapshot("test", {}, data.tables)


def _factor_at(rows: list[str], day: pd.Timestamp) -> Decimal:
    """LEAN's lookup: the first row dated on or after ``day``."""
    key = day.strftime("%Y%m%d")
    for row in rows:
        d, price, split, _ = row.split(",")
        if d >= key:
            return Decimal(price) * Decimal(split)
    raise AssertionError("no row")


def test_factor_files_agree_with_the_independent_adjustment(
    snapshot: Snapshot, tmp_path: Path
) -> None:
    write_lean_data(snapshot, tmp_path)
    adj = adjusted_close(snapshot.tables)
    t = snapshot.tables
    checked = 0
    for sid, symbol in zip(t.securities["security_id"], t.securities["symbol"], strict=True):
        rows = (tmp_path / "equity/usa/factor_files" / f"{symbol.lower()}.csv").read_text().split()
        mine = adj[adj["security_id"] == sid]
        for day, close_e4, adj_close in zip(
            mine["date"], mine["close_e4"], mine["adj_close"], strict=True
        ):
            expected = adj_close / (close_e4 / 10_000)
            assert float(_factor_at(rows, day)) == pytest.approx(expected, rel=1e-12)
            checked += 1
    assert checked == len(t.prices)


def test_map_files_mark_delisting_on_the_last_trading_session(
    snapshot: Snapshot, tmp_path: Path
) -> None:
    write_lean_data(snapshot, tmp_path)
    t = snapshot.tables
    gone = t.securities[t.securities["delisted_on"].notna()]
    staying = t.securities[t.securities["delisted_on"].isna()]
    assert len(gone) > 0 and len(staying) > 0
    for sid, symbol, listed in zip(
        gone["security_id"], gone["symbol"], gone["listed_on"], strict=True
    ):
        last = t.prices[t.prices["security_id"] == sid]["date"].max()
        text = (tmp_path / "equity/usa/map_files" / f"{symbol.lower()}.csv").read_text()
        tk = symbol.lower()
        assert text == f"{listed:%Y%m%d},{tk}\n{last:%Y%m%d},{tk}\n"
    symbol = staying["symbol"].iloc[0]
    text = (tmp_path / "equity/usa/map_files" / f"{symbol.lower()}.csv").read_text()
    assert text.splitlines()[-1] == f"20501231,{symbol.lower()}"


def test_daily_files_hold_as_traded_prices_in_lean_format(
    snapshot: Snapshot, tmp_path: Path
) -> None:
    write_lean_data(snapshot, tmp_path)
    t = snapshot.tables
    sid, symbol = t.securities["security_id"].iloc[0], t.securities["symbol"].iloc[0]
    with zipfile.ZipFile(tmp_path / "equity/usa/daily" / f"{symbol.lower()}.zip") as zf:
        assert zf.namelist() == [f"{symbol.lower()}.csv"]
        lines = zf.read(f"{symbol.lower()}.csv").decode().splitlines()
    first = t.prices[t.prices["security_id"] == sid].sort_values("date").iloc[0]
    assert lines[0] == (
        f"{first['date']:%Y%m%d} 00:00,{first['open_e4']},{first['high_e4']},"
        f"{first['low_e4']},{first['close_e4']},{first['volume']}"
    )
    assert len(lines) == (t.prices["security_id"] == sid).sum()


def test_output_is_byte_for_byte_reproducible(snapshot: Snapshot, tmp_path: Path) -> None:
    write_lean_data(snapshot, tmp_path / "a")
    write_lean_data(snapshot, tmp_path / "b")
    files = sorted(
        p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file()
    )
    assert files
    for f in files:
        assert (tmp_path / "a" / f).read_bytes() == (tmp_path / "b" / f).read_bytes(), f


def test_refuses_to_write_into_existing_output(snapshot: Snapshot, tmp_path: Path) -> None:
    write_lean_data(snapshot, tmp_path)
    with pytest.raises(FileExistsError):
        write_lean_data(snapshot, tmp_path)


def test_two_securities_with_one_ticker_are_refused(snapshot: Snapshot, tmp_path: Path) -> None:
    t = snapshot.tables
    clash = t.securities.copy()
    clash.loc[1, "symbol"] = str(clash.loc[0, "symbol"]).lower()
    broken = Snapshot("x", {}, type(t)(**{**dict(t.items()), "securities": clash}))
    with pytest.raises(ValueError, match="share a LEAN ticker"):
        write_lean_data(broken, tmp_path)
