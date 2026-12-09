"""Gate 01 for hand-written strategies: known-answer tests (docs/03; decision 0050).

A hand-written strategy has no approved spec built twice, so gate 01's second build
cannot run on it. The owner chose known answers instead (8 Dec 2026): a few short
sessions of hand-shaped prices, each with the exact trades the strategy's written rules
make on them, worked out by hand from the rules and never by running the code. Gate 01
runs the trial's own code on each case in the engine and compares the trades.

**Case file** (``KnownAnswers``, JSON): the contract the cases trade, and the cases.
Each case is one or more sessions of the root's calendar, the parameters it changes
from the trial's, and the trades it must make. A session's prices are keypoints:
``["10:11", "17002.00"]`` is the close of the one-minute bar *ending* at 10:11 New York
on the session's date. Between keypoints the close moves in a straight line, rounded
half up to the nearest tick; before the first it stays at the first, after the last at
the last. Each bar opens at the previous bar's close (the session's first bar at its
own close), unless its keypoint gives a third price, its open: ``["09:31", "17000.00",
"17000.00"]`` is a gap, so a spike in one bar need not reach the next bar's range. Its
high and low are the larger and smaller of open and close, and its volume is 1,000.
A trade is the bar end at which it fills (New York), the signed quantity and the fill
price, costs included.

**Statistic** ``trade_list_match``: trades found in both lists, as a share of trades in
either, over all cases (each trade matched once, on time, quantity and price). It is 1
only if every case's trades are exactly the expected ones. The mark is in the thresholds
config. Cases that expect no trade at all cannot show the code trades, so they are an
error, as is a run count that differs from the case count.
"""

import itertools
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import exchange_calendars
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from engine.runner import RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.marketdata.futures import FuturesTables, validate

NY = ZoneInfo("America/New_York")
STATISTIC = "trade_list_match"
VOLUME = 1000
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T([01]\d|2[0-3]):[0-5]\d$")


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Contract(_Strict):
    month: int = Field(ge=190001, le=220012)  # YYYYMM
    last_trade: date


Keypoint = tuple[str, Decimal] | tuple[str, Decimal, Decimal]  # time, close[, open]


class CaseSession(_Strict):
    date: date
    prices: list[Keypoint] = Field(min_length=1)

    @field_validator("prices")
    @classmethod
    def _ascending(cls, v: list[Keypoint]) -> list[Keypoint]:
        if any(not _CLOCK.match(k[0]) for k in v):
            raise ValueError("a keypoint's time is HH:MM")
        times = [k[0] for k in v]
        if times != sorted(set(times)):
            raise ValueError("keypoint times must rise")
        return v


class ExpectedTrade(_Strict):
    time: str  # YYYY-MM-DDTHH:MM, New York: the end of the bar it fills at
    quantity: int
    price: Decimal

    @field_validator("time")
    @classmethod
    def _stamp(cls, v: str) -> str:
        if not _STAMP.match(v):
            raise ValueError("a trade's time is YYYY-MM-DDTHH:MM, New York")
        return v

    @field_validator("quantity")
    @classmethod
    def _nonzero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("a trade's quantity is not zero")
        return v


class KnownAnswerCase(_Strict):
    sessions: list[CaseSession] = Field(min_length=1)
    parameters: dict[str, str] = Field(default_factory=dict)
    trades: list[ExpectedTrade]

    @model_validator(mode="after")
    def _ordered(self) -> "KnownAnswerCase":
        days = [s.date for s in self.sessions]
        if days != sorted(set(days)):
            raise ValueError("a case's sessions must be distinct and in order")
        return self


class KnownAnswers(_Strict):
    format: Literal[1]
    contract: Contract
    cases: list[KnownAnswerCase] = Field(min_length=1)


def load_known_answers(path: Path) -> KnownAnswers:
    return KnownAnswers.model_validate_json(path.read_text())


def known_answers_hash(answers: KnownAnswers) -> str:
    """The case file's hash, recorded in gate 01's result (so in the ledger)."""
    return payload_hash(answers.model_dump(mode="json"))


@dataclass(frozen=True)
class KnownAnswerSetup:
    """What a trial needs to run gate 01's cases: the cases, and the strategy's window
    callback, which derives the parameters that depend on the data (``start``, ``end``,
    contracts held, sessions skipped) for a case's first and last session."""

    answers: KnownAnswers
    window: Callable[[FuturesTables, date, date], dict[str, str]]


@dataclass(frozen=True)
class KnownAnswerRun:
    """One case run with the trial's code. Part of the trial, not a trial."""

    index: int
    parameters: dict[str, str]
    output: RunOutput


def _ticks(price: Decimal, tick: Decimal) -> int:
    n = price / tick
    if n != n.to_integral_value():
        raise ValueError("a keypoint price is off the tick grid")
    return int(n)


def _bars(
    session: CaseSession, minutes: pd.DatetimeIndex, tick: Decimal
) -> tuple[np.ndarray, np.ndarray]:
    """The open and close of each bar starting at ``minutes`` (UTC), in ticks."""
    ends = minutes + pd.Timedelta(minutes=1)
    first, last = ends[0], ends[-1]
    points: list[tuple[int, int]] = []
    opens: dict[int, int] = {}
    for clock, price, *bar_open in session.prices:
        h, m = (int(x) for x in clock.split(":"))
        at = pd.Timestamp(datetime.combine(session.date, time(h, m), NY)).tz_convert(UTC)
        if not first <= at <= last:
            raise ValueError(f"keypoint {clock} on {session.date} is not a bar end of the session")
        k = int((at - first) // pd.Timedelta(minutes=1))
        points.append((k, _ticks(price, tick)))
        if bar_open:
            opens[k] = _ticks(bar_open[0], tick)
    out = np.empty(len(ends), dtype=np.int64)
    for k in range(len(ends)):
        if k <= points[0][0]:
            out[k] = points[0][1]
        elif k >= points[-1][0]:
            out[k] = points[-1][1]
        else:
            (k0, p0), (k1, p1) = next(
                (a, b) for a, b in itertools.pairwise(points) if a[0] <= k <= b[0]
            )
            out[k] = floor(Fraction(p0) + Fraction(p1 - p0) * Fraction(k - k0, k1 - k0)
                           + Fraction(1, 2))  # fmt: skip
    open_ = np.concatenate([out[:1], out[:-1]])
    for k, o in opens.items():
        open_[k] = o
    return open_, out


def case_tables(
    case: KnownAnswerCase, contract: Contract, root: str, roots: pd.DataFrame
) -> FuturesTables:
    """A case's prices as a futures snapshot's tables: ``root``'s row of ``roots`` (the
    trial's snapshot, so calendar, tick size and multiplier are the trial's), the case's
    sessions from the exchange calendar, the one contract, and a bar every minute."""
    row = roots[roots["root"] == root]
    if len(row) != 1:
        raise ValueError("root is not in the trial's snapshot")
    calendar = str(row["calendar"].iloc[0])
    tick = Decimal(str(row["tick_size"].iloc[0]))
    days = [s.date for s in case.sessions]
    cal = exchange_calendars.get_calendar(
        calendar, start=(days[0] - timedelta(days=7)).isoformat(),
        end=(days[-1] + timedelta(days=7)).isoformat(),
    )  # fmt: skip
    sessions, parts = [], []
    for s in case.sessions:
        label = pd.Timestamp(s.date)
        if not cal.is_session(label):
            raise ValueError(f"{s.date} is not a {calendar} session")
        opens, closes = cal.session_open(label), cal.session_close(label)
        sessions.append((label, opens.tz_convert(UTC), closes.tz_convert(UTC)))
        minutes = pd.date_range(opens.tz_convert(UTC), closes.tz_convert(UTC), freq="1min",
                                inclusive="left")  # fmt: skip
        open_, close = _bars(s, minutes, tick)
        parts.append(pd.DataFrame({
            "root": pd.Series([root] * len(minutes), dtype="str"),
            "month": np.full(len(minutes), contract.month, dtype="int64"),
            "time": minutes, "open": open_, "high": np.maximum(open_, close),
            "low": np.minimum(open_, close), "close": close,
            "volume": np.full(len(minutes), VOLUME, dtype="int64"),
        }))  # fmt: skip
    bars = pd.concat(parts, ignore_index=True)
    bars["time"] = bars["time"].astype("datetime64[ns, UTC]")
    tables = FuturesTables(
        roots=row.reset_index(drop=True),
        sessions=pd.DataFrame({
            "calendar": pd.Series([calendar] * len(sessions), dtype="str"),
            "date": pd.Series([d for d, _, _ in sessions], dtype="datetime64[ns]"),
            "open": pd.Series([o for _, o, _ in sessions]).astype("datetime64[ns, UTC]"),
            "close": pd.Series([c for _, _, c in sessions]).astype("datetime64[ns, UTC]"),
        }),
        contracts=pd.DataFrame({
            "root": pd.Series([root], dtype="str"),
            "month": np.array([contract.month], dtype="int64"),
            "first_trade": pd.Series([pd.Timestamp(days[0])], dtype="datetime64[ns]"),
            "last_trade": pd.Series([pd.Timestamp(contract.last_trade)], dtype="datetime64[ns]"),
        }),
        bars=bars,
    )  # fmt: skip
    validate(tables)
    return tables


def case_parameters(
    trial: dict[str, str], case: KnownAnswerCase, window: dict[str, str]
) -> dict[str, str]:
    """A case's run parameters: the trial's, then the case's changes, then the window
    derived from the case's data. A case may change only parameters the trial has."""
    unknown = sorted(set(case.parameters) - set(trial))
    if unknown:
        raise ValueError(f"a case changes parameters the trial does not have: {unknown}")
    return {**trial, **case.parameters, **window}


def _key(t: datetime, quantity: Decimal, price: Decimal) -> tuple[datetime, Decimal, Decimal]:
    return t.astimezone(UTC), quantity.normalize(), price.normalize()


def expected_keys(case: KnownAnswerCase) -> Counter[tuple[datetime, Decimal, Decimal]]:
    return Counter(
        _key(datetime.fromisoformat(t.time).replace(tzinfo=NY), Decimal(t.quantity), t.price)
        for t in case.trades
    )


def produced_keys(output: RunOutput) -> Counter[tuple[datetime, Decimal, Decimal]]:
    return Counter(
        _key(datetime.fromisoformat(f.time_utc.replace("Z", "+00:00")), f.quantity, f.price)
        for f in output.fills
    )


def gate_01(answers: KnownAnswers, runs: Sequence[KnownAnswerRun]) -> Gate:
    """Gate 01 on known answers. ``runs`` are read only when the gate measures."""

    def measure() -> Measurement:
        if len(runs) != len(answers.cases):
            raise ValueError("one run per case")
        per_case: list[JSONValue] = []
        matched = either = expected_total = 0
        for case, run in zip(answers.cases, runs, strict=True):
            want, got = expected_keys(case), produced_keys(run.output)
            m = sum((want & got).values())
            e, p = sum(want.values()), sum(got.values())
            per_case.append({"expected": e, "produced": p, "matched": m})
            matched, either, expected_total = matched + m, either + e + p - m, expected_total + e
        if expected_total == 0:
            raise ValueError("the cases expect no trade, so they cannot show the code trades")
        details: dict[str, JSONValue] = {
            "known_answers_hash": known_answers_hash(answers),
            "cases": per_case,
        }
        return Measurement(STATISTIC, Decimal(matched) / Decimal(either), details)

    return Gate("01", measure)
