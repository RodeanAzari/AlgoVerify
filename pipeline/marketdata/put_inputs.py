"""The free inputs of Cboe's PutWrite index (PUT), as fetched (decision 0077).

The folder holds files as they came (``REQUEST.txt`` names each source, ``SHA256SUMS``
their bytes):

- ``settlement/<year>.json``: Cboe's Index Settlement Values data. ``S&P 500 (SET)`` is the
  Special Opening Quotation (SOQ) that settles the AM monthly SPX options. Up to 2019 each
  month is an HTML table under a "<Month> <year> Settlement Values" heading; from 2020 a
  list of records with an expiration date.
- ``treasury/bills-<year>.csv``: the Treasury's daily bill rates; the 4-week and 13-week
  bank discount rates, in percent, are the methodology's USBR.
- ``SPX_History.csv`` and ``PUT_History.csv``: Cboe's daily closes.

Roll dates follow the methodology: the third Friday of the month, or the preceding
business day when that Friday is an exchange holiday (``roll_date``, XNYS sessions).
Values stay as decimal text; nothing is filled. A malformed or missing value raises.
"""

import calendar
import csv
import html
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import exchange_calendars

CALENDAR = "XNYS"
_MONTHS = {name: i for i, name in enumerate(calendar.month_name) if name}
_TAGS = r"(?:\s|<[^>]+>)*"  # a heading may wrap its text in tags (December 2014 does)
_HEADING = re.compile(rf"<h4[^>]*>{_TAGS}(\w+) (\d{{4}}) Settlement Values{_TAGS}</h4>")
_SET_CELL = re.compile(r"S&amp;P 500 \(SET\):?\s*</td>\s*<td>\s*([^<]+?)\s*</td>")


class PutInputError(ValueError):
    """A free input that breaks a rule."""


def _decimal(text: str, what: str) -> Decimal:
    try:
        value = Decimal(text.replace(",", "").strip())
    except InvalidOperation as exc:
        raise PutInputError(f"{what}: not a number: {text!r}") from exc
    if not value.is_finite():
        raise PutInputError(f"{what}: not finite: {text!r}")
    return value


def roll_date(year: int, month: int) -> date:
    """The third Friday of the month, or the preceding XNYS session if it is closed."""
    cal = exchange_calendars.get_calendar(CALENDAR)
    d = date(year, month, 15)
    d += timedelta(days=(4 - d.weekday()) % 7)
    while not cal.is_session(d.isoformat()):
        d -= timedelta(days=1)
    return d


def read_settlements(folder: Path, first: int, last: int) -> dict[date, Decimal]:
    """SET value by expiry date, for every month of years ``first`` to ``last``. Each
    expiry must be that month's roll date, and each month needs exactly one SET value."""
    out: dict[date, Decimal] = {}

    def put(expiry: date, value: Decimal) -> None:
        if expiry != roll_date(expiry.year, expiry.month):
            raise PutInputError(f"SET on {expiry} is not a monthly roll date")
        if expiry in out and out[expiry] != value:
            raise PutInputError(f"two SET values for {expiry}")
        if value <= 0:
            raise PutInputError(f"SET on {expiry} is not positive")
        out[expiry] = value

    for year in range(first, last + 1):
        data = json.loads((folder / "settlement" / f"{year}.json").read_text())["data"]
        if isinstance(data, str):
            blocks = _HEADING.split(data)
            if (
                "Settlement Values" in blocks[0]
                or data.count("Settlement Values") != len(blocks) // 3
            ):
                raise PutInputError(f"{year}.json: a heading the parser does not read")
            blocks = blocks[1:]
            for name, y, body in zip(blocks[::3], blocks[1::3], blocks[2::3], strict=True):
                if int(y) != year or name not in _MONTHS:
                    raise PutInputError(f"{year}.json: heading {name} {y}")
                cells = _SET_CELL.findall(body)
                if len(cells) != 1:
                    raise PutInputError(f"{name} {y}: {len(cells)} SET values")
                put(roll_date(year, _MONTHS[name]), _decimal(html.unescape(cells[0]), "SET"))
        elif isinstance(data, list):
            for r in data:
                # SET also settles other AM products (SPXO weeklies, 2026): the monthly
                # SPX row is the one described as S&P 500 (SET).
                if r.get("settlement_symbol") == "SET" and r.get("description") == "S&P 500 (SET)":
                    put(
                        date.fromisoformat(r["expiration_date"]),
                        _decimal(str(r["settlement_value"]), "SET"),
                    )
        else:
            raise PutInputError(f"{year}.json: unexpected data")
    return out


def read_bill_rates(folder: Path, first: int, last: int) -> dict[date, tuple[Decimal, Decimal]]:
    """(4-week, 13-week) bank discount rates in percent, by date."""
    out: dict[date, tuple[Decimal, Decimal]] = {}
    for year in range(first, last + 1):
        with (folder / "treasury" / f"bills-{year}.csv").open(newline="") as f:
            for row in csv.DictReader(f):
                d = datetime.strptime(row["Date"], "%m/%d/%Y").date()
                if d.year != year or d in out:
                    raise PutInputError(f"bills-{year}.csv: date {d}")
                out[d] = (
                    _decimal(row["4 WEEKS BANK DISCOUNT"], f"4-week rate on {d}"),
                    _decimal(row["13 WEEKS BANK DISCOUNT"], f"13-week rate on {d}"),
                )
    return out


def read_daily_closes(path: Path, column: str) -> dict[date, Decimal]:
    """A Cboe ``DATE,<INDEX>`` history: close by date."""
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["DATE", column]:
            raise PutInputError(f"{path.name}: header {reader.fieldnames}")
        out: dict[date, Decimal] = {}
        for row in reader:
            d = datetime.strptime(row["DATE"], "%m/%d/%Y").date()
            if d in out:
                raise PutInputError(f"{path.name}: {d} twice")
            out[d] = _decimal(row[column], f"{column} on {d}")
    return out
