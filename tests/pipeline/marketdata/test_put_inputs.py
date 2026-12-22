"""PUT's free inputs: roll dates, SET values, bill rates, Cboe closes (decision 0077)."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.marketdata.put_inputs import (
    PutInputError,
    read_bill_rates,
    read_daily_closes,
    read_settlements,
    roll_date,
)


def test_roll_dates() -> None:
    assert roll_date(2024, 3) == date(2024, 3, 15)
    assert roll_date(2014, 4) == date(2014, 4, 17)  # Good Friday 18 April: the Thursday
    assert roll_date(2026, 6) == date(2026, 6, 18)  # Juneteenth on the third Friday
    assert roll_date(2024, 11) == date(2024, 11, 15)


def _html_month(name: str, year: int, cells: dict[str, str], tagged: bool = False) -> str:
    heading = (
        f'<span style="x">{name} {year} Settlement Values</span>'
        if tagged
        else f"{name} {year} Settlement Values"
    )
    rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in cells.items())
    return f"<h4>{heading}</h4><table><tbody>{rows}</tbody></table>"


def _write(folder: Path, year: int, data: object) -> None:
    (folder / "settlement").mkdir(parents=True, exist_ok=True)
    (folder / "settlement" / f"{year}.json").write_text(json.dumps({"data": data}))


def test_settlements_from_both_formats(tmp_path: Path) -> None:
    html = _html_month(
        "December",
        2014,
        {"S&amp;P 100 (OEX)": "915.23", "S&amp;P 500 (SET)": "2061.01"},
        tagged=True,
    )
    html += _html_month("November", 2014, {"S&amp;P 500 (SET):": "2,050.50"})
    _write(tmp_path, 2014, html)
    _write(
        tmp_path,
        2020,
        [
            {
                "description": "S&P 500 (SET)",
                "settlement_symbol": "SET",
                "expiration_date": "2020-03-20",
                "settlement_value": 2318.73,
            },
            {
                "description": "SPXO AM Settled",
                "settlement_symbol": "SET",
                "expiration_date": "2020-03-18",
                "settlement_value": 1.0,
            },  # another product settled by SET: ignored
            {
                "description": "S&P 100 (OEX)",
                "settlement_symbol": "OEX",
                "expiration_date": "2020-03-20",
                "settlement_value": 9.0,
            },
        ],
    )
    for y in range(2015, 2020):
        _write(tmp_path, y, "")
    s = read_settlements(tmp_path, 2014, 2020)
    assert s == {
        date(2014, 12, 19): Decimal("2061.01"),
        date(2014, 11, 21): Decimal("2050.50"),
        date(2020, 3, 20): Decimal("2318.73"),
    }


def test_settlement_refusals(tmp_path: Path) -> None:
    _write(
        tmp_path,
        2014,
        _html_month("May", 2014, {"S&amp;P 500 (SET)": "1.0", "S&amp;P 500 (SET):": "2.0"}),
    )
    with pytest.raises(PutInputError, match="2 SET values"):
        read_settlements(tmp_path, 2014, 2014)
    _write(tmp_path, 2014, "<h3>May 2014 Settlement Values</h3>")
    with pytest.raises(PutInputError, match="heading"):
        read_settlements(tmp_path, 2014, 2014)
    _write(
        tmp_path,
        2020,
        [
            {
                "description": "S&P 500 (SET)",
                "settlement_symbol": "SET",
                "expiration_date": "2020-03-19",
                "settlement_value": 1.0,
            }
        ],
    )
    with pytest.raises(PutInputError, match="not a monthly roll date"):
        read_settlements(tmp_path, 2020, 2020)
    _write(
        tmp_path,
        2020,
        [
            {
                "description": "S&P 500 (SET)",
                "settlement_symbol": "SET",
                "expiration_date": "2020-03-20",
                "settlement_value": "x",
            }
        ],
    )
    with pytest.raises(PutInputError, match="not a number"):
        read_settlements(tmp_path, 2020, 2020)


def test_bill_rates(tmp_path: Path) -> None:
    (tmp_path / "treasury").mkdir()
    header = (
        'Date,"4 WEEKS BANK DISCOUNT","4 WEEKS COUPON EQUIVALENT","13 WEEKS BANK DISCOUNT",'
        '"13 WEEKS COUPON EQUIVALENT"\n'
    )
    (tmp_path / "treasury" / "bills-2024.csv").write_text(header + "12/31/2024,4.13,4.2,4.34,4.4\n")
    assert read_bill_rates(tmp_path, 2024, 2024) == {
        date(2024, 12, 31): (Decimal("4.13"), Decimal("4.34"))
    }
    (tmp_path / "treasury" / "bills-2024.csv").write_text(header + "12/31/2024,N/A,4.2,4.34,4.4\n")
    with pytest.raises(PutInputError, match="not a number"):
        read_bill_rates(tmp_path, 2024, 2024)
    (tmp_path / "treasury" / "bills-2024.csv").write_text(header + "12/31/2023,4.1,4.2,4.34,4.4\n")
    with pytest.raises(PutInputError, match="date"):
        read_bill_rates(tmp_path, 2024, 2024)


def test_daily_closes(tmp_path: Path) -> None:
    p = tmp_path / "PUT_History.csv"
    p.write_text("DATE,PUT\n03/04/1991,153.500000\n12/21/2026,3631.510000\n")
    assert read_daily_closes(p, "PUT") == {
        date(1991, 3, 4): Decimal("153.5"),
        date(2026, 12, 21): Decimal("3631.51"),
    }
    with pytest.raises(PutInputError, match="header"):
        read_daily_closes(p, "BXM")
    p.write_text("DATE,PUT\n03/04/1991,1\n03/04/1991,2\n")
    with pytest.raises(PutInputError, match="twice"):
        read_daily_closes(p, "PUT")
