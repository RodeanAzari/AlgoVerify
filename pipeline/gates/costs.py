"""Gate 03 on futures: cost stress (docs/03, decision 0030).

The trial's own trades are kept and repriced (owner, 2 Dec 2026). Each fill must be the
open of the bar ending at its time plus the stated slippage (the gate 02 fill rule,
decisions 0028 and 0054). A stressed
run differs from the trial only by an amount charged at known times, so its equity at
each session close is the trial's equity less the running total of those amounts:

- **Costs at k times** (both slippage ticks and commission, docs/03): each fill of q
  contracts pays (k - 1) x q x (slippage ticks x tick x multiplier + commission) more.
- **One bar late**, at the stated costs: each fill moves to the open of the same
  contract's next bar in the same session (a quiet minute is skipped, not priced
  again), plus or minus slippage. It pays q x multiplier x the price difference against
  its side, at the later bar's time. A fill with no later bar in its session stays
  where it was and is counted.

The statistic is the annualised Sharpe of the session-close equity at twice the stated
costs (decisions 0010, 0013). Reported, with no mark: Sharpe at three times the costs,
Sharpe one bar late, and the break-even cost multiple, 1 + (net P&L over the window) /
(the stated costs of the window's fills): the multiple of the stated costs at which the
window's net P&L is zero.

Repricing is exact only if the trades do not depend on costs or equity, so the spec's
weighting must be ``fixed_contracts``; anything else raises (a gate error) until reruns
in the engine are built.
"""

from collections.abc import Sequence
from decimal import Decimal

import numpy as np
import pandas as pd

from engine.runner import RunOutput
from pipeline.gates.baseline_futures import (
    Market,
    contract_index,
    fill_point,
    market,
    next_bar_open,
)
from pipeline.gates.runner import Gate, Measurement
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import RollRule, roll_schedule
from pipeline.stats.annualisation import annualised_sharpe, simple_returns

FIXED_CONTRACTS = "fixed_contracts"


def _charged(equity: Sequence[tuple[int, Decimal]], charges: list[tuple[int, float]]) -> float:
    """Annualised Sharpe of ``equity`` less the running total of (unix second, amount)."""
    times = np.array([t for t, _ in equity], dtype=np.int64)
    values = np.array([float(v) for _, v in equity])
    if charges:
        when = np.array([t for t, _ in charges], dtype=np.int64)
        amount = np.array([a for _, a in charges])
        order = np.argsort(when, kind="stable")
        total = np.concatenate([[0.0], np.cumsum(amount[order])])
        values = values - total[np.searchsorted(when[order], times, "right")]
    return annualised_sharpe(simple_returns(values))


def _dec(x: float) -> Decimal:
    return Decimal(repr(x))


def measure_costs(
    output: RunOutput,
    m: Market,
    lean_future: str,
    slippage_ticks: int,
    commission: Decimal,
) -> Measurement:
    """Sharpe at twice the stated costs; Sharpe at three times and one bar late, and the
    break-even cost multiple, in details. Raises if it cannot be measured."""
    if len(output.equity) < 3:
        raise ValueError("too few session closes to measure Sharpe")
    point = float(m.tick * m.multiplier)
    per_contract = slippage_ticks * point + float(commission)
    first_close = output.equity[0][0]

    stated: list[tuple[int, float]] = []  # (unix second, stated cost of the fill)
    late: list[tuple[int, float]] = []
    not_delayed = 0
    for fill in sorted(output.fills, key=lambda f: (pd.Timestamp(f.time_utc), f.order_id)):
        if fill.quantity == 0 or fill.quantity != fill.quantity.to_integral_value():
            raise ValueError("a fill is not a whole number of contracts")
        contract = contract_index(m, lean_future, fill.symbol)
        session, offset = fill_point(m, fill, contract, slippage_ticks)
        q, side = abs(int(fill.quantity)), (1 if fill.quantity > 0 else -1)
        at = (int(m.opens[session]) + offset) * 60
        stated.append((at, q * per_contract))
        nxt = next_bar_open(m, contract, session, offset)
        if nxt is None:
            not_delayed += 1
            continue
        later_offset, later_open = nxt
        moved = (Decimal(later_open + side * slippage_ticks) * m.tick) - fill.price
        late.append(((int(m.opens[session]) + later_offset) * 60,
                     float(side * moved * q * m.multiplier)))  # fmt: skip

    at_2x = _charged(output.equity, stated)
    at_3x = _charged(output.equity, [(t, 2 * c) for t, c in stated])
    one_bar_late = _charged(output.equity, late)
    window_costs = sum(c for t, c in stated if t > first_close)
    net = float(output.equity[-1][1] - output.equity[0][1])
    break_even = None if window_costs == 0 else str(_dec(round(1 + net / window_costs, 2)))
    return Measurement(
        "sharpe_at_2x_cost",
        _dec(at_2x),
        {
            "sharpe_at_3x_cost": str(_dec(at_3x)),
            "sharpe_one_bar_late": str(_dec(one_bar_late)),
            "break_even_cost_multiple": break_even,
            "n_fills": len(stated),
            "fills_not_delayed": not_delayed,
            "slippage_ticks": slippage_ticks,
            "commission_per_contract": format(commission, "f"),
        },
    )


def gate_03_futures(
    output: RunOutput,
    tables: FuturesTables,
    root: str,
    rule: RollRule,
    lean_future: str,
    slippage_ticks: int,
    commission: Decimal,
    weighting_scheme: object,
) -> Gate:
    """Gate 03 for one futures run, for a gate builder passed to ``run_trial``."""

    def measure() -> Measurement:
        if weighting_scheme != FIXED_CONTRACTS:
            raise ValueError("repricing needs fixed-contract sizing")
        m = market(tables, root, roll_schedule(tables, root, rule))
        return measure_costs(output, m, lean_future, slippage_ticks, commission)

    return Gate("03", measure)
