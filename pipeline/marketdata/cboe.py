"""Cboe volatility indices, daily closes, into a futures snapshot (decision 0073).

    uv run python -m pipeline.marketdata.cboe download <new folder>
    uv run python -m pipeline.marketdata.cboe snapshot <snapshot> <cboe folder> <new folder>

Cboe publishes each index's daily history as a free CSV (``DATE,OPEN,HIGH,LOW,CLOSE``,
dates as month/day/year). ``download`` keeps the files as they came, with
``SHA256SUMS`` and ``REQUEST.txt``, so a snapshot can name the exact files it was made
from. ``snapshot`` writes a new futures snapshot: the source's tables unchanged, plus the
``indices`` table of daily closes, cut at the source's as-of date. A snapshot cut before
a holdout so holds no index value from inside it.

History starts on 1 January 2000 (``FIRST_DAY``). Only NYSE trading days are kept:
since 2022 Cboe also prints VIX on US market holidays, from its overnight session, which
is not a regular close. Every day dropped is listed in the manifest. Between an index's
first and last day, a NYSE trading day with no close is an error, never filled.
"""

import argparse
import hashlib
import re
import sys
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import exchange_calendars
import pandas as pd

from pipeline.ledger.canonical import JSONValue, sha256_hex
from pipeline.marketdata.futures import read_futures_snapshot, write_futures_snapshot
from pipeline.marketdata.snapshot import SnapshotError

INDICES = ("VIX", "VXN", "VIX3M", "VIX9D")
URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{index}_History.csv"
HEADER = "DATE,OPEN,HIGH,LOW,CLOSE"
CALENDAR = "XNYS"  # the days Cboe computes a regular close
# History before this is not kept: VIX's file lacks four trading days in the 1990s (1991,
# 1997 twice, 31 Dec 1999), and the futures data starts in 2010.
FIRST_DAY = date(2000, 1, 1)
_DATE = re.compile(r"\d{2}/\d{2}/\d{4}")


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "algoverify-data"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 (fixed https URL)
        body: bytes = response.read()
    return body


def download(
    dest: Path, clock: Callable[[], datetime], fetch: Callable[[str], bytes] = _fetch
) -> list[Path]:
    """Download every index's history into ``dest``, a new or empty folder."""
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise SnapshotError(f"{dest} is not empty; downloads are never overwritten")
    paths: list[Path] = []
    sums: list[str] = []
    urls: list[str] = []
    for index in INDICES:
        url = URL.format(index=index)
        body = fetch(url)
        if not body.decode("utf-8", "replace").lstrip("﻿").startswith(HEADER):
            raise SnapshotError(f"{index}: Cboe did not return its CSV history")
        path = dest / f"{index}.csv"
        path.write_bytes(body)
        paths.append(path)
        sums.append(f"{hashlib.sha256(body).hexdigest()}  {path.name}")
        urls.append(url)
    (dest / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    request = [f"downloaded {clock().isoformat()}", *urls]
    (dest / "REQUEST.txt").write_text("\n".join(request) + "\n")
    return paths


def _check_sums(raw: Path) -> None:
    lines = (raw / "SHA256SUMS").read_text().splitlines()
    listed: dict[str, str] = {}
    for line in filter(None, lines):
        digest, _, name = line.partition("  ")
        listed[name] = digest
    if set(listed) != {f"{i}.csv" for i in INDICES}:
        raise SnapshotError("SHA256SUMS must list exactly the four index files")
    for name, digest in listed.items():
        if hashlib.sha256((raw / name).read_bytes()).hexdigest() != digest:
            raise SnapshotError(f"{name}: hash does not match SHA256SUMS")


def _plain(text: str) -> str:
    """A positive decimal written plainly, without trailing zeros: '17.390000' -> '17.39'."""
    try:
        d = Decimal(text)
    except InvalidOperation:
        raise SnapshotError("a close that is not a number") from None
    if not d.is_finite() or d <= 0:
        raise SnapshotError("a close that is not a positive number")
    return format(d.normalize(), "f")


def read_index(path: Path, index: str) -> pd.DataFrame:
    """One index file as rows of (index, date, close), checked: the header, every date,
    every close positive, dates rising with no repeats."""
    lines = path.read_text().lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != HEADER:
        raise SnapshotError(f"{index}: the header must be {HEADER}")
    dates, closes = [], []
    for n, line in enumerate(lines[1:], start=2):
        cells = line.strip().split(",")
        if len(cells) != 5 or not _DATE.fullmatch(cells[0]):
            raise SnapshotError(f"{index}: line {n} is not a date and four prices")
        dates.append(datetime.strptime(cells[0], "%m/%d/%Y"))
        try:
            closes.append(_plain(cells[4]))
        except SnapshotError as exc:
            raise SnapshotError(f"{index}: line {n}: {exc}") from None
    when = pd.Series(pd.DatetimeIndex(dates).as_unit("ns"))
    if when.empty:
        raise SnapshotError(f"{index}: no rows")
    if not when.is_monotonic_increasing or when.duplicated().any():
        raise SnapshotError(f"{index}: dates must rise with no repeats")
    return pd.DataFrame({"index": pd.Series([index] * len(when), dtype="str"), "date": when,
                         "close": pd.Series(closes, dtype="str")})  # fmt: skip


def index_table(raw: Path) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Every index's closes on NYSE trading days, and the days dropped from each."""
    _check_sums(raw)
    tables, dropped = [], {}
    for index in INDICES:
        t = read_index(raw / f"{index}.csv", index)
        t = t[t["date"] >= pd.Timestamp(FIRST_DAY)].reset_index(drop=True)
        if t.empty:
            raise SnapshotError(f"{index}: no close from {FIRST_DAY}")
        first, last = t["date"].iloc[0], t["date"].iloc[-1]
        sessions = exchange_calendars.get_calendar(
            CALENDAR, start=first.date().isoformat(), end=last.date().isoformat()
        ).sessions_in_range(first, last)
        trading = pd.DatetimeIndex(sessions).tz_localize(None).as_unit("ns")
        keep = t["date"].isin(trading)
        dropped[index] = [d.date().isoformat() for d in t.loc[~keep, "date"]]
        t = t[keep]
        missing = trading.difference(pd.DatetimeIndex(t["date"]))
        if len(missing):
            raise SnapshotError(f"{index}: {len(missing)} NYSE trading day(s) without a close, "
                                f"first {missing[0].date()}")  # fmt: skip
        tables.append(t)
    return pd.concat(tables, ignore_index=True), dropped


def build(source: Path, raw: Path, out: Path) -> str:
    """Write ``source``'s snapshot with the indices from ``raw`` added, cut at its as-of."""
    snap = read_futures_snapshot(source)
    if snap.tables.indices is not None:
        raise SnapshotError("the source snapshot already holds indices")
    as_of = date.fromisoformat(str(snap.manifest["as_of"]))
    table, dropped = index_table(raw)
    end = pd.Timestamp(as_of)
    table = table[table["date"] <= end].reset_index(drop=True)
    kept: dict[str, JSONValue] = {
        i: list[JSONValue]([d for d in days if date.fromisoformat(d) <= as_of])
        for i, days in dropped.items()
    }
    return write_futures_snapshot(
        out,
        replace(snap.tables, indices=table),
        as_of=as_of,
        source={
            "derived_from": snap.snapshot_id,
            "indices": {
                "vendor": "Cboe daily index history",
                "raw_files_sha256": sha256_hex((raw / "SHA256SUMS").read_bytes()),
                "calendar": CALENDAR,
                "from": FIRST_DAY.isoformat(),
                "dropped_not_trading_days": kept,
            },
            "rule": "source tables unchanged; daily index closes added, cut at as_of; "
            "decision 0073",
        },
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("download", help="download every index's history")
    d.add_argument("dest", type=Path)
    s = sub.add_parser("snapshot", help="a snapshot with the indices added")
    s.add_argument("source", type=Path)
    s.add_argument("raw", type=Path, help="a folder written by download")
    s.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "download":
            for p in download(args.dest, lambda: datetime.now(UTC)):
                print(f"{p.name}: {len(p.read_text().splitlines()) - 1} days")
        else:
            sid = build(args.source, args.raw, args.out)
            print(f"snapshot {sid} written to {args.out}")
    except SnapshotError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
