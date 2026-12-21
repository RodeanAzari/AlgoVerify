"""Databento CME futures (GLBX.MDP3) to a futures snapshot (decisions 0022, 0023, 0027).

Input is the owner's purchased files, kept outside the repo (never committed, never
shown to anyone else; CLAUDE.md rule 14):

    ohlcv-1m/*.csv      one-minute bars, CSV with integer prices (1e-9 dollars) and
                        ``symbol`` mapped, for the parent symbol (``NQ.FUT``)
    definition/all.csv  instrument definitions over the same range
    condition.json      Databento's per-date data condition
    SHA256SUMS          hashes of the files above, recorded in the snapshot

Rules:

- **Contracts.** Outright futures of the root only (instrument class ``F``). Databento
  reuses instrument ids over time (an id that was a calendar spread can later be an
  outright), so a bar is matched on its id *and* the symbol it had at that time, never
  the id alone. A bar whose (id, symbol) has no outright definition is an error.
  Calendar spreads are not stored; their count is recorded.
- **Prices** become ticks of the root's tick size; a price off the tick grid is an
  error, never rounded.
- **Tick changes.** The tick is the one the newest definition states (LEAN's is today's
  tick). An earlier tick that is a multiple of it leaves every old price on the grid,
  so nothing changes. An earlier tick that is not (ether: 0.25 until CME made it 0.50
  from the session opening 5 December 2021, decision 0074) would leave old prices off
  the grid, and keeping only the old bars that happen to lie on it would bias the
  sample, so every bar before the current tick took effect is excluded and recorded.
- **Contract life.** First trading session: the first session that closes after the
  contract's activation. Last: the last session that opens before its expiration
  (NQ expires at 09:30 New York on the third Friday; each root's expiration comes from
  its definitions, never from a rule written here).
- **Sessions** come from exchange_calendars (``CMES``). It applies today's hours to
  every year, so bars from CME's older or special hours (until about 2015 NQ traded to
  17:15 New York; shortened sessions on some Good Fridays and days of mourning) fall
  outside its sessions. Those bars, bars at or after expiry, and bars after the last
  complete session are excluded, and every exclusion is recorded in the manifest by
  reason and New York date. Nothing is dropped silently.
- Databento's degraded dates are recorded in the manifest so results can name them.
"""

import argparse
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path

import exchange_calendars
import numpy as np
import pandas as pd

from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.holdout_store import refuse_holdout_outside
from pipeline.ledger.canonical import JSONValue, sha256_hex
from pipeline.marketdata.futures import (
    FuturesTables,
    session_dates,
    write_futures_snapshot,
)

ADAPTER_VERSION = 1
# Dollars per point of price, from the exchange's contract terms (CME's contract
# specifications; LEAN's symbol properties agree, decision 0074): NQ $20 an index point;
# bitcoin 5 BTC and ether 50 ETH a contract; euro EUR 125,000 and yen JPY 12,500,000, so a
# price move of 1 (dollars per unit of currency) is worth that many dollars. Databento's
# ``min_price_increment_amount`` is not used: its scale is not the documented price
# scale (NQ's reads as 0.05 dollars a tick, not 5).
MULTIPLIERS = {"NQ": "20", "BTC": "5", "ETH": "50", "6E": "125000", "6J": "12500000"}
NANO = 10**9
NY = "America/New_York"
_BAR_COLUMNS = ["ts_event", "instrument_id", "open", "high", "low", "close", "volume", "symbol"]
_DEF_COLUMNS = ["ts_recv", "instrument_id", "raw_symbol", "instrument_class", "asset",
                "min_price_increment", "currency",
                "expiration", "activation", "maturity_year", "maturity_month"]  # fmt: skip


class AdapterError(ValueError):
    """The vendor files break a rule the adapter will not work around."""


@dataclass
class Exclusions:
    """Bars left out of the snapshot, by reason and New York date."""

    counts: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, reason: str, times_ns: np.ndarray) -> None:
        if len(times_ns) == 0:
            return
        days = pd.to_datetime(times_ns, utc=True).tz_convert(NY).strftime("%Y-%m-%d")
        by_day = self.counts.setdefault(reason, {})
        for day, n in pd.Series(days).value_counts().items():
            by_day[str(day)] = by_day.get(str(day), 0) + int(n)

    def as_json(self) -> dict[str, JSONValue]:
        return {
            reason: {"count": sum(days.values()), "by_ny_date": dict(sorted(days.items()))}
            for reason, days in sorted(self.counts.items())
        }


def outright_pattern(root: str) -> re.Pattern[str]:
    """Outright contract symbols of ``root``: NQH4, NQZ24 and the like."""
    return re.compile(rf"{re.escape(root)}[FGHJKMNQUVXZ]\d{{1,2}}")


@dataclass(frozen=True)
class Tick:
    """The root's tick in 1e-9 dollars, as its newest definition states it; ``since_ns``,
    when an earlier tick was not a multiple of it, is when it took effect: the first
    definition stating it after the last that stated an incompatible tick."""

    e9: int
    since_ns: int | None
    earlier_e9: tuple[int, ...]


def read_definitions(path: Path, root: str) -> tuple[pd.DataFrame, Tick]:
    """One row per outright contract of ``root``, keyed by (instrument_id, raw_symbol),
    from its latest definition: month (YYYYMM), activation and expiration (ns UTC),
    tick (1e-9 dollars) and currency; and the root's current ``Tick``."""
    d = pd.read_csv(path, usecols=_DEF_COLUMNS)
    d = d[(d["instrument_class"] == "F") & (d["asset"] == root)]
    d = d[d["raw_symbol"].str.fullmatch(outright_pattern(root))]
    if d.empty:
        raise AdapterError(f"no outright {root} definitions")
    d = d.sort_values("ts_recv", kind="stable")
    latest = d.groupby(["instrument_id", "raw_symbol"]).last()
    latest["month"] = latest["maturity_year"] * 100 + latest["maturity_month"]
    if latest["month"].duplicated().any():
        raise AdapterError("two outright definitions share a contract month")
    if latest["currency"].nunique() != 1:
        raise AdapterError("currency differs between contracts")
    columns = ["month", "activation", "expiration", "min_price_increment", "currency"]
    return latest[columns], _tick(d)


def _tick(d: pd.DataFrame) -> Tick:
    """``d``: every outright definition of the root, oldest first."""
    ticks = d["min_price_increment"].astype("int64")
    current = int(ticks.iloc[-1])
    earlier = tuple(sorted(int(t) for t in set(ticks) - {current}))
    incompatible = d["ts_recv"][(ticks % current != 0).to_numpy()]
    if incompatible.empty:
        return Tick(current, None, earlier)
    after = d["ts_recv"][(ticks == current).to_numpy() & (d["ts_recv"] > incompatible.max())]
    return Tick(current, int(after.min()), earlier)


def _sessions(calendar: str, first: pd.Timestamp, last: pd.Timestamp) -> pd.DataFrame:
    cal = exchange_calendars.get_calendar(calendar, start=first, end=last)
    labels = cal.sessions  # every session from ``first`` to ``last``
    return pd.DataFrame(
        {
            "calendar": pd.Series([calendar] * len(labels), dtype="str"),
            "date": pd.Series(pd.DatetimeIndex(labels).as_unit("ns")),
            "open": pd.Series(
                pd.DatetimeIndex([cal.session_open(s) for s in labels])
                .tz_convert("UTC")
                .as_unit("ns")
            ),
            "close": pd.Series(
                pd.DatetimeIndex([cal.session_close(s) for s in labels])
                .tz_convert("UTC")
                .as_unit("ns")
            ),
        }
    )


@dataclass(frozen=True)
class Converted:
    tables: FuturesTables
    exclusions: Exclusions
    spreads_not_stored: int


def convert(
    bar_files: Sequence[Path],
    definitions: pd.DataFrame,
    *,
    root: str,
    calendar: str,
    data_end: pd.Timestamp,
    tick: Tick,
) -> Converted:
    """Bars from ``bar_files`` (any order) as a futures snapshot's tables.

    ``data_end`` is the exclusive end of the purchased range (UTC); sessions run from
    the one holding the first bar kept to the last that closes by ``data_end``.
    """
    if root not in MULTIPLIERS:
        raise AdapterError(f"no contract multiplier known for {root}")
    tick_e9 = tick.e9
    tick_size = Decimal(tick_e9) / NANO
    pattern = outright_pattern(root)
    exclusions = Exclusions()
    spreads = 0
    parts: list[pd.DataFrame] = []
    for path in sorted(bar_files):
        b = pd.read_csv(path, usecols=_BAR_COLUMNS)
        outright = b["symbol"].str.fullmatch(pattern)
        spreads += int((~outright & b["symbol"].str.contains("-", regex=False)).sum())
        other = ~outright & ~b["symbol"].str.contains("-", regex=False)
        if other.any():
            raise AdapterError(f"{path.name}: symbols that are neither outrights nor spreads")
        b = b[outright]
        key = pd.MultiIndex.from_arrays([b["instrument_id"], b["symbol"]])
        known = key.isin(definitions.index)
        if not known.all():
            raise AdapterError(f"{path.name}: outright bars with no definition")
        parts.append(b)
    bars = pd.concat(parts, ignore_index=True)
    if tick.since_ns is not None:
        before = bars["ts_event"].to_numpy() < tick.since_ns
        exclusions.add("before_current_tick", bars["ts_event"].to_numpy()[before])
        bars = bars[~before].reset_index(drop=True)
    if bars.empty:
        raise AdapterError("no outright bars")
    key = pd.MultiIndex.from_arrays([bars["instrument_id"], bars["symbol"]])
    info = definitions.reindex(key)
    prices = bars[["open", "high", "low", "close"]].to_numpy()
    if (prices % tick_e9 != 0).any():
        raise AdapterError("a price is off the tick grid")

    t = bars["ts_event"].to_numpy()
    first_open = pd.Timestamp(int(t.min()), tz="UTC").tz_convert(NY).normalize().tz_localize(None)
    sessions = _sessions(calendar, first_open - pd.Timedelta(days=1), data_end.tz_localize(None))
    sessions = sessions[sessions["close"] <= data_end].reset_index(drop=True)
    sessions = sessions[sessions["close"].map(lambda c: c.value) > int(t.min())].reset_index(
        drop=True
    )

    keep = np.ones(len(bars), dtype=bool)
    after_end = t >= sessions["close"].iloc[-1].value
    exclusions.add("after_last_complete_session", t[after_end])
    keep &= ~after_end
    expired = keep & (t >= info["expiration"].to_numpy())
    exclusions.add("at_or_after_expiration", t[expired])
    keep &= ~expired
    early = keep & (t < info["activation"].to_numpy())
    exclusions.add("before_activation", t[early])
    keep &= ~early
    labels = session_dates(t, sessions)
    outside = keep & np.isnat(labels)
    exclusions.add("outside_calendar_sessions", t[outside])
    keep &= ~outside

    kept = bars[keep]
    month = info["month"].to_numpy()[keep]
    table = (
        pd.DataFrame(
            {
                "root": pd.Series([root] * len(kept), dtype="str"),
                "month": month.astype("int64"),
                "time": pd.Series(
                    pd.to_datetime(kept["ts_event"].to_numpy(), utc=True).as_unit("ns")
                ),
                "open": (kept["open"].to_numpy() // tick_e9).astype("int64"),
                "high": (kept["high"].to_numpy() // tick_e9).astype("int64"),
                "low": (kept["low"].to_numpy() // tick_e9).astype("int64"),
                "close": (kept["close"].to_numpy() // tick_e9).astype("int64"),
                "volume": kept["volume"].to_numpy().astype("int64"),
            }
        )
        .sort_values(["root", "month", "time"])
        .reset_index(drop=True)
    )

    contracts = _contracts(definitions, root, calendar, sessions)
    roots = pd.DataFrame(
        {
            "root": pd.Series([root], dtype="str"),
            "calendar": pd.Series([calendar], dtype="str"),
            "tick_size": pd.Series([format(tick_size.normalize(), "f")], dtype="str"),
            "multiplier": pd.Series([MULTIPLIERS[root]], dtype="str"),
            "currency": pd.Series([str(definitions["currency"].iloc[0])], dtype="str"),
        }
    )
    return Converted(FuturesTables(roots, sessions, contracts, table), exclusions, spreads)


def _contracts(
    definitions: pd.DataFrame, root: str, calendar: str, sessions: pd.DataFrame
) -> pd.DataFrame:
    """Each contract's first and last trading session from its activation and
    expiration, on the calendar extended beyond the snapshot; only contracts whose
    life overlaps the snapshot's sessions."""
    act = pd.to_datetime(definitions["activation"], utc=True)
    exp = pd.to_datetime(definitions["expiration"], utc=True)
    wide = _sessions(calendar, act.min().tz_convert(NY).tz_localize(None).normalize(),
                     exp.max().tz_convert(NY).tz_localize(None).normalize())  # fmt: skip
    closes, opens = wide["close"].to_numpy(), wide["open"].to_numpy()
    first = wide["date"].to_numpy()[np.searchsorted(closes, act.to_numpy(), side="right")]
    last = wide["date"].to_numpy()[np.searchsorted(opens, exp.to_numpy(), side="left") - 1]
    c = pd.DataFrame(
        {
            "root": pd.Series([root] * len(definitions), dtype="str"),
            "month": definitions["month"].to_numpy().astype("int64"),
            "first_trade": pd.Series(first).astype("datetime64[ns]"),
            "last_trade": pd.Series(last).astype("datetime64[ns]"),
        }
    )
    lo, hi = sessions["date"].min(), sessions["date"].max()
    overlapping: pd.DataFrame = c[(c["last_trade"] >= lo) & (c["first_trade"] <= hi)]
    return overlapping.sort_values("month").reset_index(drop=True)


def _decimal_text(e9: int) -> str:
    return format((Decimal(e9) / NANO).normalize(), "f")


def build_snapshot(raw: Path, out: Path, *, root: str, calendar: str, data_end: date,
                   holdout: HoldoutWindows) -> str:  # fmt: skip
    """Convert the purchased files under ``raw`` into a snapshot at ``out``.

    A snapshot whose sessions reach the root's holdout is written only into the holdout
    store (decision 0045); nothing is written if it is refused."""
    definitions, tick = read_definitions(raw / "definition/all.csv", root)
    converted = convert(sorted((raw / "ohlcv-1m").glob("*.csv")), definitions, root=root,
                        calendar=calendar, data_end=pd.Timestamp(data_end, tz="UTC"),
                        tick=tick)  # fmt: skip
    condition = json.loads((raw / "condition.json").read_text())
    degraded = sorted(x["date"] for x in condition if x["condition"] != "available")
    request = (raw / "REQUEST.txt").read_text() if (raw / "REQUEST.txt").is_file() else ""
    source: dict[str, JSONValue] = {
        "kind": "vendor",
        "vendor": "databento",
        "dataset": "GLBX.MDP3",
        "adapter_version": ADAPTER_VERSION,
        "raw_files_sha256": sha256_hex((raw / "SHA256SUMS").read_bytes()),
        "request": request,
        "data_end_exclusive": data_end.isoformat(),
        "degraded_dates": list(degraded),
        "excluded": converted.exclusions.as_json(),
        "calendar_spread_bars_not_stored": converted.spreads_not_stored,
        "exchange_calendars": version("exchange-calendars"),
        "licence": "personal use by the owner; never shown to anyone else",
    }
    if tick.since_ns is not None:  # absent when nothing was cut, as in every NQ snapshot
        source["tick_change"] = {
            "tick": _decimal_text(tick.e9),
            "earlier": [_decimal_text(t) for t in tick.earlier_e9],
            "in_effect_from_utc": pd.Timestamp(tick.since_ns, tz="UTC").isoformat(),
        }
    dates = [d.date() for d in converted.tables.sessions["date"]]
    refuse_holdout_outside(out, root, dates, holdout)
    last = max(dates)
    return write_futures_snapshot(out, converted.tables, as_of=last, source=source)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("raw", type=Path, help="folder of purchased Databento files")
    parser.add_argument("out", type=Path, help="new, empty folder for the snapshot")
    parser.add_argument("--root", default="NQ")
    parser.add_argument("--calendar", default="CMES")
    parser.add_argument("--data-end", type=date.fromisoformat, required=True,
                        help="exclusive end of the purchased range, YYYY-MM-DD")  # fmt: skip
    args = parser.parse_args(argv)
    sid = build_snapshot(args.raw, args.out, root=args.root, calendar=args.calendar,
                         data_end=args.data_end, holdout=load_holdout_windows())  # fmt: skip
    print(f"snapshot {sid} written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
