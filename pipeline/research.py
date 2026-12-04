"""What a research run reports (docs/12-owner-first.md, "Research mode"; decision 0036).

Statistics of a recorded research run's session-close equity, with the costs it ran
with, and what the trial count now costs:

- ``trials``: the strategy's trials so far, research runs and gated trials together
  (``next_trial_number`` less one).
- ``required_sharpe``: the smallest per-period Sharpe at which the strategy's next
  gated trial would reach gate 06's mark. That trial will be number ``trials + 1``
  (a gated run is always a new trial, decision 0036). V follows gate 06's rule
  (decision 0015) over the Sharpes of every trial so far, this run's included. T,
  skewness and kurtosis are this run's, standing in for those of the trial to come. None
  when this run's Sharpe is undefined; its ``sharpe`` is None when no Sharpe reaches the
  mark at this length and shape.

Sharpes are per period; ``annualised`` multiplies by the square root of 252 (decision
0013). Drawdown is the largest fall of session-close equity from a peak, the starting
cash (the ``cash`` parameter) counting as the first peak, as a share of that peak.
"""

import math
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Engine

from pipeline.gates.significance import sharpe_variance
from pipeline.gates.thresholds import Op, Thresholds
from pipeline.ledger.store import next_trial_number, set_workspace
from pipeline.runs import ExplorationResult, sharpes_by_trial, trial_sharpe
from pipeline.stats.annualisation import PERIODS_PER_YEAR, simple_returns
from pipeline.stats.deflated_sharpe import (
    expected_max_sharpe,
    required_sharpe,
    skewness_kurtosis,
)


def annualised(sharpe: float | None) -> float | None:
    return None if sharpe is None else sharpe * math.sqrt(PERIODS_PER_YEAR)


@dataclass(frozen=True)
class RequiredSharpe:
    """Gate 06's bar for the next gated trial, with the inputs it was computed from."""

    n_trials: int
    sharpe_variance: float
    expected_max_sharpe: float
    mark: Decimal
    sharpe: float | None  # per period; None if no Sharpe reaches the mark


@dataclass(frozen=True)
class ResearchStats:
    sharpe: float | None  # per period
    n_returns: int
    net_pnl: Decimal
    max_drawdown: Decimal
    fills: int
    trials: int
    rerun: bool
    required: RequiredSharpe | None


def gate_06_mark(thresholds: Thresholds) -> Decimal:
    """Gate 06's mark; it must be a >= mark."""
    gate = thresholds.gates["06"]
    if gate.op is not Op.GE or gate.mark is None:
        raise ValueError("gate 06's threshold must be a >= mark")
    return Decimal(gate.mark)


def gate_06_bar(
    sharpes: list[float], n_trials: int, n_returns: int, skewness: float, kurtosis: float,
    mark: Decimal,
) -> RequiredSharpe:  # fmt: skip
    """The smallest per-period Sharpe at which trial number ``n_trials`` would reach
    gate 06's ``mark``, with V by gate 06's rule over ``sharpes`` (decision 0015)."""
    variance = sharpe_variance(sharpes, n_returns)
    benchmark = expected_max_sharpe(n_trials, variance)
    return RequiredSharpe(
        n_trials, variance, benchmark, mark,
        required_sharpe(benchmark, n_returns, skewness, kurtosis, float(mark)),
    )  # fmt: skip


def max_drawdown(equity: list[Decimal], cash: Decimal) -> Decimal:
    """Largest fall from a peak as a share of that peak; ``cash`` is the first peak."""
    if cash <= 0:
        raise ValueError("cash must be positive")
    peak, worst = cash, Decimal(0)
    for value in equity:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak)
    return worst


def research_statistics(
    db: Engine, result: ExplorationResult, thresholds: Thresholds
) -> ResearchStats:
    """Statistics of a completed research run. Read after it is recorded, so the trial
    count includes it."""
    mark = gate_06_mark(thresholds)
    record, output = result.record, result.output
    equity = [v for _, v in output.equity]
    cash = Decimal(record.parameters["cash"])
    sharpe, n_returns = trial_sharpe(output)

    with db.begin() as conn:
        set_workspace(conn, record.workspace_id)
        trials = next_trial_number(conn, record.workspace_id, record.strategy_id) - 1
        by_trial = sharpes_by_trial(conn, record.workspace_id, record.strategy_id)

    required = None
    if sharpe is not None:
        # A defined Sharpe means the returns vary, so the moments are defined too.
        skew, kurt = skewness_kurtosis(simple_returns([float(v) for v in equity]))
        by_trial[record.trial_number] = sharpe  # this run's, for a rerun too
        required = gate_06_bar(list(by_trial.values()), trials + 1, n_returns, skew, kurt, mark)

    return ResearchStats(
        sharpe=sharpe,
        n_returns=n_returns,
        net_pnl=equity[-1] - cash,
        max_drawdown=max_drawdown(equity, cash),
        fills=len(output.fills),
        trials=trials,
        rerun=record.rerun_of is not None,
        required=required,
    )
