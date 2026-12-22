"""OPRA files: OSI symbols, quotes and trades, and the refusals (decision 0077)."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.marketdata.opra import OpraError, parse_osi, read_quotes, read_trades
from tests.pipeline.marketdata.opra_files import UNDEF, quote, trade, write_dbn

DAY = date(2024, 6, 21)
CLOSE = pd.Timestamp("2024-06-21 20:00", tz="UTC")
PUT = "SPX   240719P05490000"
CALL = "SPXW  240621C05475500"


def test_osi_symbols() -> None:
    p = parse_osi(PUT)
    assert (p.root, p.expiry, p.right, p.strike_e3) == ("SPX", date(2024, 7, 19), "P", 5_490_000)
    c = parse_osi(CALL)
    assert (c.root, c.expiry, c.right, c.strike_e3) == ("SPXW", date(2024, 6, 21), "C", 5_475_500)
    assert parse_osi("SPX   130518P01600000").expiry == date(2013, 5, 18)  # a Saturday, as listed


@pytest.mark.parametrize(
    "bad",
    [
        "SPX 240719P05490000",  # root not padded to six
        "SPX   240719X05490000",  # neither call nor put
        "SPX   240719P5490000",  # strike not eight digits
        "SPX   241319P05490000",  # month 13
        " SPX  240719P05490000",  # root not at the start
    ],
)
def test_bad_osi_symbols_raise(bad: str) -> None:
    with pytest.raises((OpraError, ValueError)):
        parse_osi(bad)


def test_quotes_carry_contract_and_prices(tmp_path: Path) -> None:
    f = write_dbn(
        tmp_path / "q.dbn.zst",
        "cbbo-1m",
        DAY,
        {7: PUT, 8: CALL},
        [
            quote(7, CLOSE, 64_100_000_000, 65_000_000_000, 41, 42),
            quote(8, CLOSE, UNDEF, 50_000_000),
        ],
        start=CLOSE,
    )
    q = read_quotes(f)
    assert q["root"].tolist() == ["SPX", "SPXW"]
    assert q["strike_e3"].tolist() == [5_490_000, 5_475_500]
    assert q["bid_e9"].iloc[0] == 64_100_000_000 and q["ask_e9"].iloc[0] == 65_000_000_000
    assert (q["bid_size"].iloc[0], q["ask_size"].iloc[0]) == (41, 42)
    assert pd.isna(q["bid_e9"].iloc[1])  # no bid is missing, not zero
    assert (q["ts_recv"] == CLOSE).all()


def test_a_zero_bid_stays_zero(tmp_path: Path) -> None:
    f = write_dbn(
        tmp_path / "q.dbn.zst", "cbbo-1m", DAY, {7: PUT}, [quote(7, CLOSE, 0, 50_000_000)]
    )
    assert read_quotes(f)["bid_e9"].iloc[0] == 0


def test_an_empty_side_is_missing_not_zero(tmp_path: Path) -> None:
    # OPRA shows no offer as price 0 with size 0; read as 0 it would halve the mid.
    f = write_dbn(
        tmp_path / "q.dbn.zst",
        "cbbo-1m",
        DAY,
        {7: PUT, 8: CALL},
        [quote(7, CLOSE, 450_000_000, 0, 5, 0), quote(8, CLOSE, 0, 50_000_000, 0, 3)],
    )
    q = read_quotes(f)
    assert q["bid_e9"].iloc[0] == 450_000_000 and pd.isna(q["ask_e9"].iloc[0])
    assert pd.isna(q["bid_e9"].iloc[1]) and q["ask_e9"].iloc[1] == 50_000_000


def test_a_priced_side_with_size_zero_raises(tmp_path: Path) -> None:
    f = write_dbn(
        tmp_path / "q.dbn.zst",
        "cbbo-1m",
        DAY,
        {7: PUT},
        [quote(7, CLOSE, 450_000_000, 500_000_000, 5, 0)],
    )
    with pytest.raises(OpraError, match="ask of 500000000 with size 0"):
        read_quotes(f)


def test_an_unmapped_instrument_raises(tmp_path: Path) -> None:
    f = write_dbn(tmp_path / "q.dbn.zst", "cbbo-1m", DAY, {7: PUT}, [quote(9, CLOSE, 1, 2)])
    with pytest.raises(OpraError, match="no symbol"):
        read_quotes(f)


def test_a_mapping_for_another_day_is_not_used(tmp_path: Path) -> None:
    f = write_dbn(
        tmp_path / "q.dbn.zst",
        "cbbo-1m",
        DAY,
        {7: PUT},
        [quote(7, CLOSE, 1, 2)],
        mapping_day=date(2024, 6, 20),
    )
    with pytest.raises(OpraError, match="no symbol"):
        read_quotes(f)


def test_wrong_schema_raises(tmp_path: Path) -> None:
    f = write_dbn(tmp_path / "t.dbn.zst", "trades", DAY, {7: PUT}, [trade(7, CLOSE, 1, 1)])
    with pytest.raises(OpraError, match="schema"):
        read_quotes(f)
    q = write_dbn(tmp_path / "q.dbn.zst", "cbbo-1m", DAY, {7: PUT}, [quote(7, CLOSE, 1, 2)])
    with pytest.raises(OpraError, match="schema"):
        read_trades(q)


def test_a_file_over_two_days_raises(tmp_path: Path) -> None:
    f = write_dbn(
        tmp_path / "q.dbn.zst",
        "cbbo-1m",
        DAY,
        {7: PUT},
        [quote(7, CLOSE, 1, 2)],
        end=pd.Timestamp("2024-06-22 00:00:01", tz="UTC"),
    )
    with pytest.raises(OpraError, match="one UTC day"):
        read_quotes(f)


def test_trades(tmp_path: Path) -> None:
    t0 = pd.Timestamp("2024-06-21 15:30:01", tz="UTC")
    f = write_dbn(
        tmp_path / "t.dbn.zst",
        "trades",
        DAY,
        {7: PUT},
        [
            trade(7, t0, 64_500_000_000, 3),
            trade(7, t0 + pd.Timedelta(seconds=5), 64_600_000_000, 2),
        ],
        start=t0,
    )
    t = read_trades(f)
    assert t["price_e9"].tolist() == [64_500_000_000, 64_600_000_000]
    assert t["size"].tolist() == [3, 2]
    assert t["ts_event"].iloc[0] == t0
    assert t["expiry"].iloc[0] == pd.Timestamp("2024-07-19")
