"""Price bars for a run's chart (decision 0066).

The chart shows the contract the run held in each session, as its ``contracts``
parameter states (``first session:expiry`` for each roll), from the run's own snapshot,
cut to the run's window. A roll is a jump from one contract's prices to the next; it is
marked, never smoothed. Bars are summed to the finest resolution that keeps a view
under ``MAX_BARS``: one-minute bars for a few days, daily bars for years.

Never holdout data (CLAUDE.md rule 6): a snapshot in the holdout store is never found,
and bars on or after the root's holdout start are never served, whatever the run says.
Vendor data shown to the owner alone, on this machine (docs/09, personal-use data).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.holdout import HoldoutWindows
from pipeline.holdout_store import in_holdout_store
from pipeline.ledger.canonical import sha256_hex
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot

MAX_BARS = 1500
RESOLUTIONS = (1, 5, 15, 30, 60, 240)  # minutes; beyond these, one bar a session
SESSION = 0  # the resolution value meaning one bar per session


_EPOCH = pd.Timestamp(0, tz="UTC")


def _seconds(times: pd.Series) -> np.ndarray:
    """UTC seconds, whatever unit pandas stores the times in."""
    return ((times - _EPOCH) // pd.Timedelta(seconds=1)).to_numpy()


class BarsError(ValueError):
    """The run's bars cannot be shown as it stands."""


@dataclass(frozen=True)
class ChartBar:
    time: int  # UTC seconds at the bar's start; for session bars, 00:00 UTC of the session date
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Roll:
    time: int  # UTC seconds of the first bar of the new contract
    month: int  # its contract month, e.g. 202406


@dataclass(frozen=True)
class BarsView:
    resolution: int  # minutes, or SESSION
    bars: list[ChartBar]
    rolls: list[Roll]
    first: int  # the run's whole window, UTC seconds, so the chart knows its bounds
    last: int


class SnapshotIndex:
    """Finds a snapshot by its id (the SHA-256 of its manifest) under the given folders,
    one level down. The holdout store is never searched."""

    def __init__(self, roots: Sequence[Path]) -> None:
        self._roots = [r for r in roots if r.is_dir()]  # each folder is checked below
        self._found: dict[str, Path] = {}

    def names(self) -> list[str]:
        """The folder names of the snapshots found, for the home page (decision 0069)."""
        return sorted(
            folder.name
            for root in self._roots
            for folder in root.iterdir()
            if folder.is_dir() and (folder / "manifest.json").is_file()
            and not in_holdout_store(folder)
        )  # fmt: skip

    def find(self, snapshot_id: str) -> Path | None:
        if snapshot_id not in self._found:
            for root in self._roots:
                for folder in sorted(p for p in root.iterdir() if p.is_dir()):
                    manifest = folder / "manifest.json"
                    if manifest.is_file() and not in_holdout_store(folder):
                        self._found.setdefault(sha256_hex(manifest.read_bytes()), folder)
        return self._found.get(snapshot_id)


def parse_contracts(parameter: str) -> list[tuple[date, date]]:
    """``first session:expiry`` pairs, in order."""
    out = []
    for item in parameter.split(","):
        first, _, expiry = item.partition(":")
        out.append((date.fromisoformat(first), date.fromisoformat(expiry)))
    if not out or [f for f, _ in out] != sorted({f for f, _ in out}):
        raise BarsError("the run's contracts parameter is not in session order")
    return out


def held_bars(
    tables: FuturesTables, root: str, contracts: str, start: date, end: date
) -> pd.DataFrame:
    """The held contract's one-minute bars in sessions ``start`` to ``end``: columns
    ``time`` (UTC), ``session`` (date), ``month``, and prices in ticks."""
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise BarsError(f"root {root} is not in the run's snapshot")
    c = tables.contracts[tables.contracts["root"] == root]
    expiry_month: dict[date, int] = dict(
        zip(c["last_trade"].dt.date.tolist(), c["month"].astype(int).tolist(), strict=True)
    )
    held: list[tuple[date, int]] = []
    for first, expiry in parse_contracts(contracts):
        if expiry not in expiry_month:
            raise BarsError(f"no {root} contract expires on {expiry}")
        held.append((first, expiry_month[expiry]))
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    s = s[(s["date"].dt.date >= start) & (s["date"].dt.date <= end)].sort_values("open")
    bars = tables.bars[tables.bars["root"] == root]
    if s.empty:
        return bars.iloc[0:0].assign(session=pd.Series(dtype=object))
    # Plain integers throughout: tz-aware times and dates as numpy objects made this
    # searchsorted take over 30 seconds on 13 years of minutes (decision 0070).
    times = bars["time"].astype("int64").to_numpy()  # UTC nanoseconds
    opens = s["open"].astype("int64").to_numpy()
    i = np.searchsorted(opens, times, side="right") - 1
    inside = i >= 0
    i = np.where(inside, i, 0)
    inside &= times < s["close"].astype("int64").to_numpy()[i]
    sessions = s["date"].to_numpy().astype("datetime64[D]")[i]
    firsts = np.array([np.datetime64(f, "D") for f, _ in held])
    months = np.array([m for _, m in held])
    k = np.searchsorted(firsts, sessions, side="right") - 1
    want = np.where(k >= 0, months[np.maximum(k, 0)], -1)
    keep = inside & (k >= 0) & (bars["month"].to_numpy() == want)
    out: pd.DataFrame = bars[keep].assign(session=sessions[keep].astype(object))
    out = out.sort_values("time").reset_index(drop=True)
    return out


def resolution_for(bars: pd.DataFrame) -> int:
    """The finest resolution that keeps the view under MAX_BARS."""
    for minutes in RESOLUTIONS:
        if len(bars) / minutes <= MAX_BARS:
            return minutes
    return SESSION


def summed(bars: pd.DataFrame, resolution: int, tick: Decimal) -> list[ChartBar]:
    """Open of the first bar, high and low over all, close of the last, per bucket."""
    if bars.empty:
        return []
    if resolution == SESSION:
        key = bars["session"]
    else:
        key = bars["time"].dt.floor(f"{resolution}min")
    g = bars.groupby(key, sort=True)
    frame = pd.DataFrame({
        "time": g["time"].first(), "open": g["open"].first(), "high": g["high"].max(),
        "low": g["low"].min(), "close": g["close"].last(),
    })  # fmt: skip
    t = float(tick)
    if resolution == SESSION:  # labelled by the trading date: a session opens the evening before
        frame["time"] = pd.to_datetime(frame.index.to_series(), utc=True)
    else:
        frame["time"] = frame.index.to_series()
    seconds = _seconds(frame["time"])
    return [
        ChartBar(int(s), o * t, h * t, lo * t, c * t)
        for s, o, h, lo, c in zip(
            seconds, frame["open"], frame["high"], frame["low"], frame["close"], strict=True
        )
    ]


def rolls_of(bars: pd.DataFrame) -> list[Roll]:
    months = bars["month"].to_numpy()
    changed = np.flatnonzero(months[1:] != months[:-1]) + 1
    times = _seconds(bars["time"])
    return [Roll(int(times[i]), int(months[i])) for i in changed]


def window_of(parameters: dict[str, str], data_until: date | None,
              holdout: HoldoutWindows) -> tuple[str, date, date]:  # fmt: skip
    """The root and the sessions a run's chart may show: its own window, never past the
    data the run saw (``data_until``) or into the root's holdout. A root with no holdout
    window is shown only up to the run's ``data_until``."""
    try:
        root, start, end = (parameters["root"], date.fromisoformat(parameters["start"]),
                            date.fromisoformat(parameters["end"]))  # fmt: skip
    except (KeyError, ValueError):
        raise BarsError("the run does not state a futures window") from None
    if data_until is not None:
        end = min(end, data_until)
    if root in holdout.starts:
        end = min(end, date.fromordinal(holdout.starts[root].toordinal() - 1))
    elif data_until is None:
        # No window to stop at, and no record of where the run's own data stopped.
        raise BarsError(f"no holdout window is set for {root}: its bars are not shown")
    if end < start:
        raise BarsError("the run's window is all holdout")
    return root, start, end


def view(
    tables: FuturesTables, parameters: dict[str, str], data_until: date | None,
    holdout: HoldoutWindows, *, frm: datetime | None = None, to: datetime | None = None,
) -> BarsView:  # fmt: skip
    """The bars of the run's window from ``frm`` up to, not including, ``to`` (UTC),
    summed to fit."""
    root, start, end = window_of(parameters, data_until, holdout)
    if "contracts" not in parameters:
        raise BarsError("the run does not state its contracts")
    whole = held_bars(tables, root, parameters["contracts"], start, end)
    if whole.empty:
        raise BarsError("no bars in the run's window")
    part = whole
    if frm is not None:
        part = part[part["time"] >= pd.Timestamp(frm)]
    if to is not None:
        part = part[part["time"] < pd.Timestamp(to)]
    resolution = resolution_for(part)
    tick = Decimal(str(tables.roots.set_index("root").loc[root, "tick_size"]))
    seconds = _seconds(whole["time"])
    return BarsView(resolution, summed(part, resolution, tick), rolls_of(whole),
                    int(seconds[0]), int(seconds[-1]))  # fmt: skip


class BarsReader:
    """Reads and keeps the last snapshot asked for: a real one takes seconds to read."""

    def __init__(self, index: SnapshotIndex) -> None:
        self._index = index
        self._kept: tuple[str, FuturesTables] | None = None

    def snapshot_names(self) -> list[str]:
        return self._index.names()

    def tables(self, snapshot_id: str) -> FuturesTables:
        if self._kept is not None and self._kept[0] == snapshot_id:
            return self._kept[1]
        folder = self._index.find(snapshot_id)
        if folder is None:
            raise BarsError("the run's data snapshot is not on this machine")
        tables = read_futures_snapshot(folder).tables  # checks every hash; refuses holdout
        self._kept = (snapshot_id, tables)
        return tables
