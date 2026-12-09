"""Gate 02 on futures: the strategy against random entries (docs/03, decision 0028).

The futures form of decision 0019. Each trade keeps its direction, its number of
contracts, the number of sessions it was held, and its entry and exit time within the
session (minutes after the session's open). A draw moves the entry to a session chosen
uniformly from those where the trade can be priced, and trades the contract the
strategy's roll rule holds on that session. The statistic is the one-sided p-value of
the strategy's total net P&L in dollars among the draws, p = (k + 1) / (n + 1), where k
counts draws at or above it (decision 0010).

Pricing, the same for the strategy's trades and the draws (decision 0054's fill rule,
which replaced 0025's close of the signal bar):

- the price at a point is the open of the contract's first one-minute bar ending at or
  after it in the same session: a market order sent as the minute before the point
  began fills at the next trade; a session where the contract has no such bar cannot
  price the point;
- a buy pays that open plus the stated slippage in ticks, a sell receives it less the
  slippage, and each contract pays the stated commission on entry and on exit;
- net P&L = direction x contracts x multiplier x (exit price - entry price) - commission.

A fill must be at the end of one of the contract's bars, inside a session of the root's
calendar, and equal that bar's open plus or minus the slippage exactly; anything else (a
limit fill, a contract the data does not hold) raises. A trade runs from flat to flat
per contract; a fill through zero closes one and opens the next. Adding to or reducing
an open position raises. A position open at the window's last session is valued at the
close of the contract's last bar of that session, with costs: a valuation, not a fill.

A draw is eligible only if both its points can be priced and its exit session comes
before the contract's last trading session, so a draw never uses a stale price from a
contract that stopped trading. The window is the session-close equity's first to last
session (decision 0018).

Details hold counts and the stated costs only: P&L and prices are strategy content and
vendor data.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import numpy.typing as npt
import pandas as pd

from engine.runner import Fill, RunOutput
from pipeline.gates.runner import Gate, Measurement
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import RollRule, roll_schedule

N_DRAWS = 10_000
_MONTH_CODES = "FGHJKMNQUVXZ"
_NS_PER_MINUTE = 60 * 10**9
_KEY = 10**9  # bar key = contract index x _KEY + bar end in minutes since the epoch

Ints = npt.NDArray[np.int64]
Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Market:
    """One root's sessions, bars and held contract per session, for fast price lookup."""

    opens: Ints  # session open, minutes since the epoch
    closes: Ints  # session close, minutes since the epoch
    held: Ints  # contract index the roll schedule holds, per session
    last_trade: Ints  # per contract index: session index of its last trading session
    months: list[int]  # contract index -> YYYYMM
    expiry_days: list[int]  # contract index -> day of the month of its last trading day
    keys: Ints  # sorted bar keys
    bar_opens: Ints  # open in ticks, per bar
    bar_closes: Ints  # close in ticks, per bar
    tick: Decimal
    multiplier: Decimal


@dataclass(frozen=True)
class Trade:
    contract: int  # contract index
    sign: int  # +1 long, -1 short
    contracts: int  # positive
    entry: tuple[int, int]  # (session index, minutes after the session's open)
    exit: tuple[int, int]
    open_at_end: bool


def market(tables: FuturesTables, root: str, schedule: pd.DataFrame) -> Market:
    """``root``'s data, with ``schedule`` (``rolls.roll_schedule``) naming the held
    contract for every session of its calendar."""
    roots = tables.roots.set_index("root")
    if root not in roots.index:
        raise ValueError("root is not in the snapshot")
    s = tables.sessions[tables.sessions["calendar"] == roots.loc[root, "calendar"]]
    s = s.sort_values("date")
    opens = pd.DatetimeIndex(s["open"]).asi8 // _NS_PER_MINUTE
    closes = pd.DatetimeIndex(s["close"]).asi8 // _NS_PER_MINUTE
    labels = pd.DatetimeIndex(s["date"])

    c = tables.contracts[tables.contracts["root"] == root].sort_values("month")
    months = [int(m) for m in c["month"]]
    index = {m: i for i, m in enumerate(months)}
    # A contract trading past the snapshot's last session has its last trade after it.
    last_trade = np.searchsorted(labels.asi8, pd.DatetimeIndex(c["last_trade"]).asi8, "left")

    by_day = dict(zip(pd.DatetimeIndex(schedule["date"]), schedule["month"], strict=True))
    if set(by_day) != set(labels):
        raise ValueError("the roll schedule does not cover the root's sessions")
    held = np.array([index[int(by_day[d])] for d in labels], dtype=np.int64)

    b = tables.bars[tables.bars["root"] == root]
    ends = pd.DatetimeIndex(b["time"]).asi8 // _NS_PER_MINUTE + 1
    keys = b["month"].map(index).to_numpy(dtype=np.int64) * _KEY + ends
    order = np.argsort(keys, kind="stable")
    return Market(
        opens, closes, held, last_trade.astype(np.int64), months,
        [d.day for d in c["last_trade"]], keys[order],
        b["open"].to_numpy(dtype=np.int64)[order], b["close"].to_numpy(dtype=np.int64)[order],
        Decimal(str(roots.loc[root, "tick_size"])), Decimal(str(roots.loc[root, "multiplier"])),
    )  # fmt: skip


def closes_at(m: Market, contract: Ints, session: Ints, offset: Ints) -> tuple[Ints, Ints]:
    """(priced, close in ticks) at ``offset`` minutes after each session's open: the
    contract's latest bar ending at or before that minute, inside the same session."""
    at = m.opens[session] + offset
    i = np.searchsorted(m.keys, contract * _KEY + at, "right") - 1
    j = np.maximum(i, 0)
    key = m.keys[j]
    priced = (i >= 0) & (key // _KEY == contract) & (key % _KEY > m.opens[session])
    priced &= at <= m.closes[session]
    return priced, m.bar_closes[j]


def opens_from(m: Market, contract: Ints, session: Ints, offset: Ints) -> tuple[Ints, Ints, Ints]:
    """(priced, open in ticks, bar end in minutes after the open) at ``offset`` minutes
    after each session's open: the contract's first bar ending at or after that minute,
    inside the same session."""
    at = m.opens[session] + offset
    i = np.searchsorted(m.keys, contract * _KEY + at, "left")
    j = np.minimum(i, len(m.keys) - 1)
    key = m.keys[j]
    priced = (i < len(m.keys)) & (key // _KEY == contract) & (key % _KEY <= m.closes[session])
    priced &= at > m.opens[session]
    return priced, m.bar_opens[j], key % _KEY - m.opens[session]


def _net(
    m: Market, trade: Trade, contract: Ints, start: Ints, slippage_ticks: int, commission: float
) -> tuple[Ints, Floats]:
    """(priced, net P&L in dollars) of ``trade`` entered at sessions ``start`` on
    ``contract`` (vectorised)."""
    (a, ka), (b, kb) = trade.entry, trade.exit
    end = start + (b - a)
    priced_in, entry, _ = opens_from(m, contract, start, np.full_like(start, ka))
    if trade.open_at_end:  # valued at the last close, not filled
        priced_out, exit_ = closes_at(m, contract, end, np.full_like(start, kb))
    else:
        priced_out, exit_, _ = opens_from(m, contract, end, np.full_like(start, kb))
    priced = priced_in & priced_out
    point = float(m.tick * m.multiplier)
    moved = (exit_ - entry).astype(np.float64) * trade.sign - 2 * slippage_ticks
    net: Floats = trade.contracts * (moved * point - 2 * commission)
    return priced, net


def contract_index(m: Market, lean_future: str, symbol: str) -> int:
    """The contract index of a LEAN futures symbol such as NQ15H24 (expiry day, month
    code, two-digit year), checked against the contract's last trading day."""
    found = re.fullmatch(rf"{re.escape(lean_future)}(\d\d)([{_MONTH_CODES}])(\d\d)", symbol)
    if found is None:
        raise ValueError("a fill's symbol is not a contract of the trial's root")
    day, code, yy = int(found[1]), _MONTH_CODES.index(found[2]) + 1, int(found[3])
    hits = [
        i
        for i, month in enumerate(m.months)
        if (month % 100, month // 100 % 100, m.expiry_days[i]) == (code, yy, day)
    ]
    if len(hits) != 1:
        raise ValueError("a fill's contract is not in the snapshot")
    return hits[0]


def next_bar_open(m: Market, contract: int, session: int, offset: int) -> tuple[int, int] | None:
    """(minutes after the open, open in ticks) of the contract's first bar ending after
    ``offset`` minutes after the session's open, in the same session; None if none."""
    priced, open_, end = opens_from(m, np.array([contract]), np.array([session]),
                                    np.array([offset + 1]))  # fmt: skip
    return (int(end[0]), int(open_[0])) if priced[0] else None


def _session(m: Market, minute: int) -> int:
    """The session with open < minute <= close."""
    i = int(np.searchsorted(m.opens, minute, "left")) - 1
    if i < 0 or minute > m.closes[i]:
        raise ValueError("a time falls outside the root's sessions")
    return i


def fill_point(m: Market, fill: Fill, contract: int, slippage_ticks: int) -> tuple[int, int]:
    ns = pd.Timestamp(fill.time_utc).value
    if ns % _NS_PER_MINUTE:
        raise ValueError("a fill is not at a minute boundary")
    minute = ns // _NS_PER_MINUTE
    session = _session(m, minute)
    offset = minute - int(m.opens[session])
    priced, open_, end = opens_from(m, np.array([contract]), np.array([session]),
                                    np.array([offset]))  # fmt: skip
    side = 1 if fill.quantity > 0 else -1
    want = (int(open_[0]) + side * slippage_ticks) * m.tick
    if not priced[0] or end[0] != offset or fill.price != want:
        raise ValueError("a fill is not at the open of its bar plus the stated slippage")
    return session, offset


def trades_from_fills(
    fills: Sequence[Fill], m: Market, lean_future: str, slippage_ticks: int, last_session: int
) -> list[Trade]:
    """Round trips from fills, flat to flat per contract. Raises on anything else."""
    trades: list[Trade] = []
    open_: dict[int, tuple[int, int, tuple[int, int]]] = {}  # contract -> (sign, held, entry)
    ordered = sorted(fills, key=lambda f: (pd.Timestamp(f.time_utc), f.order_id))
    for fill in ordered:
        if fill.quantity != fill.quantity.to_integral_value() or fill.quantity == 0:
            raise ValueError("a fill is not a whole number of contracts")
        contract = contract_index(m, lean_future, fill.symbol)
        point = fill_point(m, fill, contract, slippage_ticks)
        qty = int(fill.quantity)
        if contract in open_:
            sign, held, entry = open_.pop(contract)
            after = held + qty
            if after != 0 and (after > 0) == (held > 0):
                raise ValueError("adding to or reducing an open position is not supported")
            trades.append(Trade(contract, sign, abs(held), entry, point, open_at_end=False))
            qty = after
        if qty != 0:
            open_[contract] = (1 if qty > 0 else -1, qty, point)
    end = (last_session, int(m.closes[last_session] - m.opens[last_session]))
    for contract, (sign, held, entry) in open_.items():
        trades.append(Trade(contract, sign, abs(held), entry, end, open_at_end=True))
    return trades


def trade_net_pnl(m: Market, trade: Trade, slippage_ticks: int, commission: Decimal) -> float:
    """Net P&L of the trade as it happened, by the same code as the draws."""
    start = np.array([trade.entry[0]])
    priced, net = _net(m, trade, np.array([trade.contract]), start, slippage_ticks,
                       float(commission))  # fmt: skip
    if not priced[0]:
        raise ValueError("a trade cannot be priced from the data")
    return float(net[0])


def measure_random_entries(
    output: RunOutput,
    m: Market,
    lean_future: str,
    slippage_ticks: int,
    commission: Decimal,
    rng: np.random.Generator,
    n_draws: int = N_DRAWS,
) -> Measurement:
    """p-value of the strategy's total net P&L among random-entry draws. Raises if it
    cannot run (no equity, no trades, a fill that does not match the data)."""
    if not output.equity:
        raise ValueError("no equity: the backtest window is unknown")
    first, last = (_session(m, t // 60) for t in (output.equity[0][0], output.equity[-1][0]))
    trades = trades_from_fills(output.fills, m, lean_future, slippage_ticks, last)
    if not trades:
        raise ValueError("no trades to compare with random entries")
    fee = float(commission)

    strategy = 0.0
    draws = np.zeros(n_draws)
    for trade in trades:
        a, b = trade.entry[0], trade.exit[0]
        if not first <= a <= b <= last:
            raise ValueError("a trade lies outside the backtest window")
        strategy += trade_net_pnl(m, trade, slippage_ticks, commission)
        starts = np.arange(first, last - (b - a) + 1, dtype=np.int64)
        held = m.held[starts]
        priced, net = _net(m, trade, held, starts, slippage_ticks, fee)
        eligible = priced & (starts + (b - a) < m.last_trade[held])
        if not eligible.any():
            raise ValueError("no session can hold a random entry for a trade")
        draws += rng.choice(net[eligible], size=n_draws)

    at_or_above = int(np.count_nonzero(draws >= strategy))
    return Measurement(
        "p_value_vs_random_entries",
        Decimal(at_or_above + 1) / Decimal(n_draws + 1),
        {
            "n_trades": len(trades),
            "n_draws": n_draws,
            "n_draws_at_or_above": at_or_above,
            "positions_open_at_end": sum(t.open_at_end for t in trades),
            "slippage_ticks": slippage_ticks,
            "commission_per_contract": format(commission, "f"),
        },
    )


def gate_02_futures(
    output: RunOutput,
    tables: FuturesTables,
    root: str,
    rule: RollRule,
    lean_future: str,
    slippage_ticks: int,
    commission: Decimal,
    rng: np.random.Generator,
) -> Gate:
    """Gate 02 for one futures run, for a gate builder passed to ``run_trial``. The
    data is prepared inside the measurement, so a problem with it is a gate error."""

    def measure() -> Measurement:
        m = market(tables, root, roll_schedule(tables, root, rule))
        return measure_random_entries(output, m, lean_future, slippage_ticks, commission, rng)

    return Gate("02", measure)
