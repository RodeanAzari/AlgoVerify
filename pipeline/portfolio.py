"""The portfolio view: how the owner's strategies behave together (docs/12; decision 0048).

Reported, never judged: there is no pass mark, and nothing here says to add, remove or
size a strategy (CLAUDE.md rule 11). Each member is one completed run of a strategy,
with a weight: its share of a stated capital. Rules:

- **Dates.** Only sessions every member has (overlapping dates, docs/12). A member's
  return on a session is its close over its previous close, minus one; its first
  session's return is counted from its starting cash, as gate 08 counts P&L.
- **Combined return** is the weighted sum of the members' returns, weights normalised to
  sum to one, so the combination is rebalanced to its weights every session.
- **Sharpe** is annualised (252 sessions, zero risk-free, decision 0013); **drawdown** is
  the largest fall from a peak as a share of it, the start counting as the first peak.
- **Drawdown range**: gate 08's method (decision 0035) on the combined returns: resample
  them i.i.d. into paths of the same length, compound, take each path's drawdown, report
  the 5th and 95th percentiles. Sessions are treated as independent.
- **Correlation**: Pearson, of session returns, each pair on the overlapping dates.
  None when a member's returns don't vary.
- **Share of risk**: each member's contribution to the variance of the combined return,
  ``w_i cov(r_i, R) / var(R)``; the shares sum to one.
- **Margin**: each session, the largest number of contracts a member held at any time in
  it (positions carried in included) times its initial margin per contract, as a share
  of its cash; the combination's is the weighted sum. Initial margin is used throughout,
  so overnight and day-trade margin are overstated, never understated.
- **What a member adds**: the combination's Sharpe, drawdown and peak margin without it
  (the others' weights renormalised) and with it, and its highest correlation.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

import numpy as np

from engine.runner import Fill
from pipeline.stats.annualisation import PERIODS_PER_YEAR

# Returns are fractions: a standard deviation below this is rounding noise, not variation
# (two opposite strategies cancel to about 1e-18), so the statistic is undefined.
FLAT = 1e-12


@dataclass(frozen=True)
class Member:
    name: str
    weight: Decimal
    cash: Decimal
    equity: Sequence[tuple[int, Decimal]]  # session-close equity: (unix seconds, value)
    fills: Sequence[Fill] = ()
    margin_per_contract: Decimal = Decimal(0)


@dataclass(frozen=True)
class MemberStats:
    name: str
    weight: float  # normalised
    sharpe: float | None
    max_drawdown: float
    share_of_risk: float | None
    peak_margin: float  # share of the member's own cash


@dataclass(frozen=True)
class Combined:
    sharpe: float | None
    max_drawdown: float
    peak_margin: float  # share of the stated capital


@dataclass(frozen=True)
class Addition:
    name: str
    without: Combined | None  # None for a portfolio of one
    with_it: Combined
    highest_correlation: tuple[str, float] | None


@dataclass(frozen=True)
class Portfolio:
    dates: list[date]  # overlapping sessions
    combined: Combined
    equity: list[float]  # combined equity on ``dates``, from 1.0
    member_equity: dict[str, list[float]]  # each member's on ``dates``, from 1.0
    drawdown_range: tuple[float, float]  # 5th and 95th percentile
    members: list[MemberStats]
    correlation: list[list[float | None]]
    average_correlation: float | None
    additions: list[Addition]


def _day(t: int) -> date:
    return datetime.fromtimestamp(t, UTC).date()


def _returns(m: Member) -> dict[date, float]:
    values = [float(m.cash)] + [float(v) for _, v in m.equity]
    if min(values) <= 0:
        raise ValueError(f"{m.name}: equity must stay above zero")
    days = [_day(t) for t, _ in m.equity]
    if len(set(days)) != len(days):
        raise ValueError(f"{m.name}: two equity points fall on one session")
    return {d: values[k + 1] / values[k] - 1 for k, d in enumerate(days)}


def session_peak_contracts(fills: Sequence[Fill], closes: Sequence[int]) -> list[int]:
    """The largest number of contracts held at any time in each session, all contracts
    of the member together. A session runs from the previous close (exclusive) to its own
    close (inclusive); a position held into a session counts from its start."""
    ordered = sorted(fills, key=lambda f: (f.time_utc, f.order_id))
    held: dict[str, Decimal] = {}
    peaks, i = [], 0
    for close in closes:
        peak = sum(abs(q) for q in held.values())
        while i < len(ordered) and _unix(ordered[i].time_utc) <= close:
            f = ordered[i]
            held[f.symbol] = held.get(f.symbol, Decimal(0)) + f.quantity
            peak = max(peak, sum(abs(q) for q in held.values()))
            i += 1
        peaks.append(int(peak))
    return peaks


def _unix(text: str) -> int:
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def _margins(m: Member) -> dict[date, float]:
    closes = [t for t, _ in m.equity]
    contracts = session_peak_contracts(m.fills, closes)
    per = float(m.margin_per_contract) / float(m.cash)
    return {_day(t): n * per for t, n in zip(closes, contracts, strict=True)}


def _sharpe(r: np.ndarray) -> float | None:
    if r.size < 2:
        return None
    sd = float(np.std(r, ddof=1))
    mean = float(np.mean(r))
    if sd <= FLAT or sd <= 1e-9 * abs(mean):
        return None
    return mean / sd * math.sqrt(PERIODS_PER_YEAR)


def _drawdown(r: np.ndarray) -> float:
    equity = np.cumprod(1 + r)
    peaks = np.maximum(np.maximum.accumulate(equity), 1.0)
    return float(np.max(1 - equity / peaks)) if r.size else 0.0


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    if np.std(a) <= FLAT or np.std(b) <= FLAT:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _combined(r: np.ndarray, w: np.ndarray, margin: np.ndarray) -> Combined:
    total = r @ w
    return Combined(_sharpe(total), _drawdown(total), float(np.max(margin @ w)))


def portfolio(members: Sequence[Member], rng: np.random.Generator, n_paths: int) -> Portfolio:
    """The portfolio view of ``members``. Raises on no members, a weight that isn't
    positive, duplicate names, or fewer than two overlapping sessions."""
    if not members:
        raise ValueError("a portfolio needs at least one member")
    names = [m.name for m in members]
    if len(set(names)) != len(names):
        raise ValueError("member names must be distinct")
    if any(m.weight <= 0 for m in members):
        raise ValueError("every weight must be above zero")
    returns = [_returns(m) for m in members]
    margins = [_margins(m) for m in members]
    dates = sorted(set.intersection(*(set(r) for r in returns)))
    if len(dates) < 2:
        raise ValueError("the members share fewer than two sessions")
    r = np.array([[ret[d] for ret in returns] for d in dates])  # sessions x members
    margin = np.array([[mg[d] for mg in margins] for d in dates])
    total_weight = sum(m.weight for m in members)
    w = np.array([float(m.weight / total_weight) for m in members])
    combined_returns = r @ w

    draws = combined_returns[rng.integers(0, len(dates), size=(n_paths, len(dates)))]
    paths = np.cumprod(1 + draws, axis=1)
    path_dd = np.max(1 - paths / np.maximum(np.maximum.accumulate(paths, axis=1), 1.0), axis=1)
    p05, p95 = (float(x) for x in np.percentile(path_dd, [5, 95]))

    var = float(np.var(combined_returns, ddof=1))
    cov = [float(np.cov(r[:, i], combined_returns, ddof=1)[0, 1]) for i in range(len(members))]
    stats = [
        MemberStats(
            m.name,
            float(w[i]),
            _sharpe(r[:, i]),
            _drawdown(r[:, i]),
            None if var <= FLAT**2 else float(w[i]) * cov[i] / var,
            float(np.max(margin[:, i])),
        )
        for i, m in enumerate(members)
    ]
    n = len(members)
    corr = [[1.0 if i == j else _corr(r[:, i], r[:, j]) for j in range(n)] for i in range(n)]
    pairs = [corr[i][j] for i in range(n) for j in range(i + 1, n)]
    defined = [c for c in pairs if c is not None]
    average = sum(defined) / len(defined) if pairs and len(defined) == len(pairs) else None

    whole = _combined(r, w, margin)
    additions = []
    for i, m in enumerate(members):
        others = [j for j in range(n) if j != i]
        without = None
        if others:
            ow = w[others] / w[others].sum()
            without = _combined(r[:, others], ow, margin[:, others])
        peers = [(names[j], c) for j in others if (c := corr[i][j]) is not None]
        highest = max(peers, key=lambda p: p[1]) if peers else None
        additions.append(Addition(m.name, without, whole, highest))

    return Portfolio(
        dates=dates, combined=whole, equity=[float(x) for x in np.cumprod(1 + combined_returns)],
        member_equity={m.name: [float(x) for x in np.cumprod(1 + r[:, i])]
                       for i, m in enumerate(members)},
        drawdown_range=(p05, p95), members=stats, correlation=corr,
        average_correlation=average, additions=additions,
    )  # fmt: skip
