"""Gate 08, risk sizing, for futures trials (docs/03, decision 0035). Reports; no mark.

Settings come from versioned config (``risk_config/<n>.json``); the details record the
version and every setting used.

- **Drawdown range.** The trial's per-session net P&L in dollars (session-close equity
  from the starting cash, flat sessions included) is resampled with replacement into
  ``n_paths`` paths of the same length. Each path's drawdown is its largest fall from a
  peak, the starting cash counting as the first peak. Reported at the 5th, 50th and
  95th percentiles in dollars and as a share of the cash. Resampling treats sessions as
  independent; streaks of losses are not kept, so the range can be too narrow when
  results cluster.
- **Risk of ruin.** The share of paths whose equity ever falls to ``ruin_fraction`` of
  the cash or below.
- **Position sizing.** P&L scales with the number of contracts (costs per contract
  included, market impact not), so the 95th-percentile drawdown per contract of the
  trial's largest position gives the largest whole number of contracts whose
  drawdown stays within ``drawdown_budget`` of the cash. Null when that drawdown is
  zero.
- **Capacity** (square-root impact, docs/10). Each fill of q contracts costs an extra
  Y * sigma * sqrt(q / V) of its notional: Y the coefficient, sigma the market's daily
  volatility before the fill's session (gate 07's measure), V the filled contract's
  mean session volume over the previous ``volume_lookback_sessions`` sessions. With
  every position scaled k times, net P&L grows as k and impact as k ** 1.5, so impact
  uses up the net P&L N at k = (N / I) ** 2, I being the impact at k = 1. Reported in
  contracts (k times the largest position) and in dollars of notional at the mean fill
  price. Null with no net profit. Fills without sigma or with V = 0 are left out of I
  and counted, which makes the estimate optimistic.

Details hold only the strategy's own results and the settings, never prices or
parameters.
"""

import math
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from engine.runner import RunOutput
from pipeline.gates.baseline_futures import Market, contract_index, fill_point, market
from pipeline.gates.regimes import VOLATILITY_LOOKBACK, market_volatility
from pipeline.gates.runner import Gate, Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import RollRule, roll_schedule

RISK_CONFIG_DIR = Path(__file__).parent / "risk_config"
RISK_CONFIG_VERSION = 1
_NS_PER_MINUTE = 60 * 10**9


class RiskConfig(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: int = Field(ge=1)
    note: str
    n_paths: int = Field(ge=100)
    ruin_fraction: Decimal = Field(gt=0, lt=1)
    drawdown_budget: Decimal = Field(gt=0, lt=1)
    impact_coefficient: Decimal = Field(gt=0)
    volume_lookback_sessions: int = Field(ge=1)


def load_risk_config(version: int, directory: Path = RISK_CONFIG_DIR) -> RiskConfig:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    config = RiskConfig.model_validate_json((directory / f"{version}.json").read_bytes())
    if config.version != version:
        raise ValueError(f"{version}.json declares version {config.version}")
    return config


def session_pnl(output: RunOutput, cash: Decimal) -> np.ndarray:
    """Net P&L in dollars of each session, the first counted from the cash."""
    if not output.equity:
        raise ValueError("the run has no equity")
    equity = np.array([float(v) for _, v in output.equity])
    return np.diff(np.concatenate([[float(cash)], equity]))


def resampled_paths(pnl: np.ndarray, cash: float, n_paths: int,
                    rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """(drawdown in dollars, lowest equity) of each of ``n_paths`` resampled paths."""
    draws = pnl[rng.integers(0, len(pnl), size=(n_paths, len(pnl)))]
    equity = cash + np.cumsum(draws, axis=1)
    peaks = np.maximum(np.maximum.accumulate(equity, axis=1), cash)
    return np.max(peaks - equity, axis=1).clip(min=0.0), np.min(equity, axis=1)


def _largest_position(output: RunOutput) -> int:
    held: dict[str, Decimal] = {}
    largest = Decimal(0)
    for f in sorted(output.fills, key=lambda f: (f.time_utc, f.order_id)):
        held[f.symbol] = held.get(f.symbol, Decimal(0)) + f.quantity
        largest = max(largest, abs(held[f.symbol]))
    return int(largest)


def session_volumes(tables: FuturesTables, root: str, m: Market) -> np.ndarray:
    """(contracts x sessions) traded volume of each contract in each session."""
    b = tables.bars[tables.bars["root"] == root]
    index = {month: i for i, month in enumerate(m.months)}
    ends = pd.DatetimeIndex(b["time"]).asi8 // _NS_PER_MINUTE + 1
    session = np.searchsorted(m.opens, ends, "left") - 1
    inside = (session >= 0) & (ends <= m.closes[np.maximum(session, 0)])
    volumes = np.zeros((len(m.months), len(m.opens)))
    contract = b["month"].map(index).to_numpy(dtype=np.int64)
    np.add.at(volumes, (contract[inside], session[inside]),
              b["volume"].to_numpy(dtype=np.float64)[inside])  # fmt: skip
    return volumes


def _capacity(output: RunOutput, m: Market, volumes: np.ndarray, net: float, base: int,
              lean_future: str, slippage_ticks: int,
              config: RiskConfig) -> dict[str, JSONValue]:  # fmt: skip
    vol = market_volatility(m)
    k = config.volume_lookback_sessions
    y = float(config.impact_coefficient)
    impact, left_out, notional = 0.0, 0, []
    for f in output.fills:
        c = contract_index(m, lean_future, f.symbol)
        s, _ = fill_point(m, f, c, slippage_ticks)
        q = abs(float(f.quantity))
        price = float(f.price) * float(m.multiplier)
        notional.append(price)
        adv = float(np.mean(volumes[c, max(0, s - k) : s])) if s > 0 else 0.0
        if math.isnan(vol[s]) or adv == 0.0:
            left_out += 1
            continue
        impact += y * float(vol[s]) * math.sqrt(q / adv) * price * q
    out: dict[str, JSONValue] = {
        "model": "square_root", "coefficient": str(config.impact_coefficient),
        "volatility": "std of the held contract's log session returns, previous "
                      f"{VOLATILITY_LOOKBACK} sessions",
        "volume": f"filled contract's mean session volume, previous {k} sessions",
        "fills_left_out": left_out, "contracts": None, "notional": None,
    }  # fmt: skip
    if net > 0 and impact > 0:
        multiple = (net / impact) ** 2
        out["contracts"] = repr(multiple * base)
        out["notional"] = repr(multiple * base * float(np.mean(notional)))
    return out


def measure_risk(output: RunOutput, m: Market, volumes: np.ndarray, cash: Decimal,
                 lean_future: str, slippage_ticks: int, config: RiskConfig,
                 rng: np.random.Generator) -> Measurement:  # fmt: skip
    """Gate 08's reports for one futures run on ``m``."""
    pnl = session_pnl(output, cash)
    dd, lowest = resampled_paths(pnl, float(cash), config.n_paths, rng)
    p05, p50, p95 = (float(v) for v in np.quantile(dd, [0.05, 0.5, 0.95]))
    base = _largest_position(output)
    budget = float(config.drawdown_budget) * float(cash)
    per_contract = p95 / base if base else 0.0
    max_contracts = math.floor(budget / per_contract) if per_contract > 0 else None
    ruin = float(np.mean(lowest <= float(config.ruin_fraction) * float(cash)))
    return Measurement(
        "drawdown_p05_p95",
        None,
        {
            "risk_config_version": config.version,
            "n_paths": config.n_paths,
            "n_sessions": len(pnl),
            "drawdown": {name: {"dollars": repr(v), "share_of_cash": repr(v / float(cash))}
                         for name, v in (("p05", p05), ("p50", p50), ("p95", p95))},
            "ruin": {"level_share_of_cash": str(config.ruin_fraction),
                     "share_of_paths": repr(ruin)},
            "sizing": {"drawdown_budget_share_of_cash": str(config.drawdown_budget),
                       "base_contracts": base, "max_contracts": max_contracts},
            "capacity": _capacity(output, m, volumes, float(np.sum(pnl)), base, lean_future,
                                  slippage_ticks, config),
        },
    )  # fmt: skip


def gate_08_futures(output: RunOutput, tables: FuturesTables, root: str, rule: RollRule,
                    cash: Decimal, lean_future: str, slippage_ticks: int,
                    rng: np.random.Generator) -> Gate:  # fmt: skip
    """Gate 08 for one futures run, for a gate builder passed to ``run_trial``."""

    def measure() -> Measurement:
        m = market(tables, root, roll_schedule(tables, root, rule))
        config = load_risk_config(RISK_CONFIG_VERSION)
        return measure_risk(output, m, session_volumes(tables, root, m), cash, lean_future,
                            slippage_ticks, config, rng)  # fmt: skip

    return Gate("08", measure)
