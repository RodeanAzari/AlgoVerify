"""Explicit roll rules: which futures contract a strategy holds in each session.

Phase A1 (docs/12-owner-first.md). A strategy on a futures root states its roll rule;
there is no default. The rule turns a futures snapshot (decision 0022) into a schedule:
one row per session of the root's calendar, with the contract month held and why.

Rules:

``SessionsBeforeLastTrade(n)``
    Hold the nearest listed contract with more than ``n`` sessions after the current
    one up to and including its last trading session. The calendar is known in
    advance, so this uses no market data. With n = 8, NQ March 2024 (last trade
    15 March) is held up to 4 March and June from 5 March.

``VolumeCrossover()``
    Hold the current contract until the next contract month traded more volume than it
    in the previous session; then hold the next one from this session on. Only
    completed sessions are used, so the decision for a session never sees that
    session's own bars. The first session holds the nearest listed contract, chosen by
    the calendar alone. A contract is never held on its last trading session (it stops
    trading during it); the rule rolls on that session at the latest. It never rolls
    back to an earlier month.

Either rule may name the calendar ``months`` it holds, e.g. (3, 6, 9, 12): contracts of
other months are then never held, as if not listed (CME FX futures list thin serial
months besides the quarterly ones; decision 0074). Without ``months`` every listed
contract counts.

``reason`` in the schedule is ``start`` for the first session, ``rule`` when the rule
rolled, ``expiry`` when the last-session limit forced a roll, and ``hold`` otherwise.

Sessions after the snapshot's last session, needed when an expiry lies beyond it, come
from exchange_calendars for the root's calendar: the exchange publishes its calendar in
advance, so this is not market data. If the library cannot answer, the schedule raises
rather than guessing.
"""

from dataclasses import dataclass

import exchange_calendars
import pandas as pd

from pipeline.marketdata.futures import FuturesTables, session_dates


class RollError(ValueError):
    """The roll schedule cannot be determined from the snapshot."""


def _check_months(months: tuple[int, ...] | None) -> None:
    if months is not None and (
        not months or list(months) != sorted(set(months)) or not 1 <= months[0] <= months[-1] <= 12
    ):
        raise ValueError("months must be calendar months 1 to 12, in order, without repeats")


@dataclass(frozen=True)
class SessionsBeforeLastTrade:
    sessions: int
    months: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        if self.sessions < 0:
            raise ValueError("sessions must not be negative")
        _check_months(self.months)


@dataclass(frozen=True)
class VolumeCrossover:
    months: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        _check_months(self.months)


RollRule = SessionsBeforeLastTrade | VolumeCrossover


def _root_frames(tables: FuturesTables, root: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise RollError(f"unknown root {root}")
    calendar = roots.loc[root, "calendar"]
    sessions = tables.sessions[tables.sessions["calendar"] == calendar].sort_values("date")
    contracts = tables.contracts[tables.contracts["root"] == root].sort_values("month")
    return sessions.reset_index(drop=True), contracts.reset_index(drop=True)


def _calendar(tables: FuturesTables, root: str) -> str:
    return str(tables.roots.set_index("root").loc[root, "calendar"])


def _frame(rows: list[tuple[pd.Timestamp, int, str]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.Series([r[0] for r in rows], dtype="datetime64[ns]"),
            "month": pd.Series([r[1] for r in rows], dtype="int64"),
            "reason": pd.Series([r[2] for r in rows], dtype="str"),
        }
    )


def roll_schedule(tables: FuturesTables, root: str, rule: RollRule) -> pd.DataFrame:
    """Columns ``date``, ``month``, ``reason``: one row per session of ``root``."""
    sessions, contracts = _root_frames(tables, root)
    if rule.months is not None:
        contracts = contracts[(contracts["month"] % 100).isin(rule.months)].reset_index(drop=True)
        if contracts.empty:
            raise RollError(f"no {root} contract in months {list(rule.months)}")
    if isinstance(rule, SessionsBeforeLastTrade):
        return _sessions_before(sessions, contracts, rule.sessions, _calendar(tables, root))
    return _volume_crossover(tables, root, sessions, contracts)


def _sessions_after_snapshot(calendar: str, end: pd.Timestamp, last_trade: pd.Timestamp) -> int:
    """Sessions in (end, last_trade] from exchange_calendars, for an expiry after the
    snapshot. The calendar is published in advance, so this is not market data."""
    try:
        cal = exchange_calendars.get_calendar(
            calendar, start=end.strftime("%Y-%m-%d"), end=last_trade.strftime("%Y-%m-%d")
        )
    except Exception as exc:  # unknown calendar or dates outside its range
        raise RollError(f"cannot count {calendar} sessions after the snapshot") from exc
    if not cal.is_session(last_trade):
        raise RollError(f"{last_trade.date()} is not a {calendar} session")
    return len(cal.sessions_in_range(end, last_trade)) - 1


def _sessions_before(
    sessions: pd.DataFrame, contracts: pd.DataFrame, n: int, calendar: str
) -> pd.DataFrame:
    labels = pd.DatetimeIndex(sessions["date"])
    end = labels[-1]
    # Index of each contract's last trading session on the snapshot's session axis,
    # extended past its end with the exchange calendar where the expiry is later.
    last_pos = {
        int(m): int(labels.searchsorted(t))
        if t <= end
        else len(labels) - 1 + _sessions_after_snapshot(calendar, end, t)
        for m, t in zip(contracts["month"], contracts["last_trade"], strict=True)
    }
    rows: list[tuple[pd.Timestamp, int, str]] = []
    for k, label in enumerate(labels):
        live = (
            int(m)
            for m, first, last in zip(
                contracts["month"], contracts["first_trade"], contracts["last_trade"], strict=True
            )
            if first <= label <= last and last_pos[int(m)] - k > n
        )
        held = next(live, None)
        if held is None:
            raise RollError(f"no contract to hold on {label.date()}")
        reason = "start" if k == 0 else ("rule" if held != rows[-1][1] else "hold")
        rows.append((label, held, reason))
    return _frame(rows)


def _volume_crossover(
    tables: FuturesTables, root: str, sessions: pd.DataFrame, contracts: pd.DataFrame
) -> pd.DataFrame:
    labels = pd.DatetimeIndex(sessions["date"])
    bars = tables.bars[tables.bars["root"] == root]
    dates = session_dates(pd.DatetimeIndex(bars["time"]).asi8, sessions)
    volume = (
        pd.DataFrame({"date": dates, "month": bars["month"].to_numpy(), "v": bars["volume"]})
        .groupby(["date", "month"])["v"]
        .sum()
    )
    months = list(contracts["month"])
    first = dict(zip(months, contracts["first_trade"], strict=True))
    last = dict(zip(months, contracts["last_trade"], strict=True))

    def next_month(month: int, label: pd.Timestamp) -> int | None:
        later = [m for m in months if m > month and first[m] <= label]
        return later[0] if later else None

    def traded(day: pd.Timestamp, month: int) -> int:
        return int(volume.get((day, month), 0))

    rows: list[tuple[pd.Timestamp, int, str]] = []
    for k, label in enumerate(labels):
        if k == 0:
            live = [m for m in months if first[m] <= label < last[m]]
            if not live:
                raise RollError(f"no contract to hold on {label.date()}")
            rows.append((label, live[0], "start"))
            continue
        held, reason = rows[-1][1], "hold"
        nxt = next_month(held, label)
        if nxt is not None and traded(labels[k - 1], nxt) > traded(labels[k - 1], held):
            held, reason = nxt, "rule"
        while last[held] <= label:
            forced = next_month(held, label)
            if forced is None:
                raise RollError(f"no contract after {held} listed on {label.date()}")
            held, reason = forced, "expiry"
        rows.append((label, held, reason))
    return _frame(rows)


def rolls(schedule: pd.DataFrame) -> pd.DataFrame:
    """The sessions on which the held contract changes: ``date``, ``from_month``,
    ``to_month``, ``reason``."""
    changed = schedule["month"] != schedule["month"].shift()
    changed.iloc[0] = False
    out = schedule[changed]
    return pd.DataFrame(
        {
            "date": out["date"].to_numpy(),
            "from_month": schedule["month"].shift()[changed].astype("int64").to_numpy(),
            "to_month": out["month"].to_numpy(),
            "reason": out["reason"].to_numpy(),
        }
    )
