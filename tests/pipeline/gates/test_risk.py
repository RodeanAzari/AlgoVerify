"""Gate 08 on futures: drawdown range, ruin, sizing, capacity (decision 0035).

Why it matters: gate 08's range is what the holdout (gate 09) and live monitoring
(gate 11) are later checked against, and its sizing and capacity are what the owner
would trade at. A drawdown that ignored the starting cash as a peak, a ruin level on the
wrong side, sizing that forgot the base position, or impact measured on the wrong
volume would all mislead in the direction that costs money.
"""

import math
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.runner import RunOutput
from pipeline.gates.baseline_futures import Market, market
from pipeline.gates.regimes import market_volatility
from pipeline.gates.risk import (
    RISK_CONFIG_VERSION,
    RiskConfig,
    load_risk_config,
    measure_risk,
    resampled_paths,
    session_pnl,
    session_volumes,
)
from pipeline.gates.runner import Gate, Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, roll_schedule
from pipeline.marketdata.synthetic_futures import generate
from tests.pipeline.gates.test_futures_gates import _reference_run

ROOT = "SYN_NQ"
CONFIG = load_risk_config(RISK_CONFIG_VERSION)


class _Draws:
    """Stands in for the generator: returns fixed resampling indices."""

    def __init__(self, rows: list[list[int]]) -> None:
        self.rows = np.array(rows)

    def integers(self, low: int, high: int, size: tuple[int, int]) -> np.ndarray:
        assert (low, high, size) == (0, self.rows.shape[1], self.rows.shape)
        return self.rows


def test_drawdown_counts_the_cash_as_the_first_peak() -> None:
    pnl = np.array([10.0, -30.0, 5.0, -10.0])
    # Path 1: 110, 80, 85, 75: peak 110, drawdown 35, low 75.
    # Path 2: 70, 40, 50, 60: peak is the cash 100, drawdown 60, low 40.
    # Path 3: 110, 120, 130, 140: no drawdown.
    dd, low = resampled_paths(pnl, 100.0, 3, _Draws([[0, 1, 2, 3], [1, 1, 0, 0], [0, 0, 0, 0]]))  # type: ignore[arg-type]
    assert dd.tolist() == [35.0, 60.0, 0.0]
    assert low.tolist() == [75.0, 40.0, 110.0]


def test_session_pnl_starts_from_the_cash() -> None:
    out = RunOutput([], [(1, Decimal(1010)), (2, Decimal(990)), (3, Decimal(1000))], "")
    assert session_pnl(out, Decimal(1000)).tolist() == [10.0, -20.0, 10.0]
    with pytest.raises(ValueError, match="no equity"):
        session_pnl(RunOutput([], [], ""), Decimal(1000))


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return generate(np.random.default_rng(1), date(2024, 1, 2), date(2024, 3, 22)).tables


@pytest.fixture(scope="module")
def mkt(tables: FuturesTables) -> Market:
    return market(tables, ROOT, roll_schedule(tables, ROOT, SessionsBeforeLastTrade(8)))


def _run(tables: FuturesTables, final: int) -> RunOutput:
    """The reference strategy's fills, with a two-session equity ending at ``final``."""
    out = _reference_run(tables)
    return replace(out, equity=[(out.equity[0][0], Decimal(100_000)),
                                (out.equity[1][0], Decimal(final))])  # fmt: skip


def test_ruin_sizing_and_percentiles(tables: FuturesTables, mkt: Market) -> None:
    out = _run(tables, 104_000)  # sessions earn 0 and +4,000 from cash 100,000
    vols = session_volumes(tables, ROOT, mkt)
    m = measure_risk(out, mkt, vols, Decimal(100_000), "NQ", 1, CONFIG, np.random.default_rng(0))
    assert m.statistic == "drawdown_p05_p95" and m.value is None
    d = m.details
    assert d["n_paths"] == 10_000 and d["n_sessions"] == 2 and d["risk_config_version"] == 1
    # Neither session loses: every path's drawdown is zero; nothing is ruined; sizing has
    # no drawdown to size against.
    assert d["drawdown"] == {k: {"dollars": "0.0", "share_of_cash": "0.0"}
                             for k in ("p05", "p50", "p95")}  # fmt: skip
    assert d["ruin"] == {"level_share_of_cash": "0.5", "share_of_paths": "0.0"}
    assert d["sizing"] == {"drawdown_budget_share_of_cash": "0.2", "base_contracts": 1,
                           "max_contracts": None}  # fmt: skip


def test_sizing_and_ruin_by_hand(tables: FuturesTables, mkt: Market) -> None:
    # Sessions lose 60,000 then gain 4,000: half the paths start with the loss.
    out = _run(tables, 44_000)
    out = replace(out, equity=[(out.equity[0][0], Decimal(40_000)), out.equity[1]])
    vols = session_volumes(tables, ROOT, mkt)
    m = measure_risk(out, mkt, vols, Decimal(100_000), "NQ", 1, CONFIG, np.random.default_rng(0))
    d = m.details
    # Paths: (-60k, -60k) drawdown 120k, low -20k; (-60k, +4k) or (+4k, -60k) drawdown
    # 60k, low 40k or 44k; (+4k, +4k) none. p95 = 120k; every path but the last is ruined
    # (low <= 50k); the share is the draws' share of paths with a loss, near 3/4.
    drawdown = d["drawdown"]
    assert isinstance(drawdown, dict)
    assert drawdown["p95"] == {"dollars": repr(120_000.0), "share_of_cash": repr(1.2)}
    ruin = d["ruin"]
    assert isinstance(ruin, dict)
    assert float(str(ruin["share_of_paths"])) == pytest.approx(0.75, abs=0.02)
    # 20% of 100,000 against 120,000 per contract: zero whole contracts.
    sizing = d["sizing"]
    assert isinstance(sizing, dict) and sizing["max_contracts"] == 0
    # Capacity needs a net profit.
    capacity = d["capacity"]
    assert isinstance(capacity, dict) and capacity["contracts"] is None


def test_sizing_divides_by_the_base_position(tables: FuturesTables, mkt: Market) -> None:
    out = _run(tables, 44_000)
    out = replace(out, equity=[(out.equity[0][0], Decimal(40_000)), out.equity[1]],
                  fills=[replace(f, quantity=f.quantity * 3) for f in out.fills])  # fmt: skip
    config = CONFIG.model_copy(update={"drawdown_budget": Decimal("0.9")})
    m = measure_risk(out, mkt, session_volumes(tables, ROOT, mkt), Decimal(100_000), "NQ", 1,
                     config, np.random.default_rng(0))  # fmt: skip
    # 120,000 over 3 contracts = 40,000 per contract; 90,000 / 40,000 -> 2 contracts.
    assert m.details["sizing"] == {"drawdown_budget_share_of_cash": "0.9", "base_contracts": 3,
                                   "max_contracts": 2}  # fmt: skip


def test_session_volumes_match_the_bars(tables: FuturesTables, mkt: Market) -> None:
    vols = session_volumes(tables, ROOT, mkt)
    s = tables.sessions.sort_values("date").reset_index(drop=True)
    b = tables.bars[tables.bars["root"] == ROOT]
    for c, k in [(0, 10), (1, 40), (0, 54)]:
        month = mkt.months[c]
        want = b[(b["month"] == month) & (b["time"] >= s["open"][k])
                 & (b["time"] < s["close"][k])]["volume"].sum()  # fmt: skip
        assert vols[c, k] == want
    assert vols.sum() == b["volume"].sum()  # every synthetic bar is inside a session


def test_capacity_by_hand(tables: FuturesTables, mkt: Market) -> None:
    out = _run(tables, 104_000)
    vols = session_volumes(tables, ROOT, mkt)
    m = measure_risk(out, mkt, vols, Decimal(100_000), "NQ", 1, CONFIG, np.random.default_rng(0))
    cap = m.details["capacity"]
    assert isinstance(cap, dict) and cap["model"] == "square_root"
    # Independently: impact of each fill at its session's sigma and the filled contract's
    # mean volume over the 20 sessions before, then (net / impact) ** 2.
    sigma = market_volatility(mkt)
    opens = pd.DatetimeIndex(tables.sessions.sort_values("date")["open"]).asi8
    impact, prices = 0.0, []
    for f in out.fills:
        t = pd.Timestamp(f.time_utc)
        k = int(np.searchsorted(opens, t.value, "left")) - 1  # fills are after the open
        c = mkt.months.index(202403 if "H24" in f.symbol else 202406)
        adv = vols[c, k - 20 : k].mean()
        price = float(f.price) * 20
        prices.append(price)
        impact += (
            float(sigma[k])
            * math.sqrt(abs(float(f.quantity)) / adv)
            * price
            * abs(float(f.quantity))
        )
    multiple = (4_000 / impact) ** 2
    assert cap["fills_left_out"] == 0
    assert float(str(cap["contracts"])) == pytest.approx(multiple, rel=1e-12)
    assert float(str(cap["notional"])) == pytest.approx(multiple * np.mean(prices), rel=1e-12)


def test_reported_not_judged(tables: FuturesTables, mkt: Market) -> None:
    m = measure_risk(_run(tables, 104_000), mkt, session_volumes(tables, ROOT, mkt),
                     Decimal(100_000), "NQ", 1, CONFIG, np.random.default_rng(0))  # fmt: skip
    verdict = run_gates([Gate("08", lambda: m)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    assert verdict.results[0].result is Outcome.REPORTED


def test_seeded_and_reproducible() -> None:
    pnl = np.random.default_rng(1).normal(0, 100, 250)
    a, _ = resampled_paths(pnl, 10_000.0, 500, np.random.default_rng(3))
    b, _ = resampled_paths(pnl, 10_000.0, 500, np.random.default_rng(3))
    c, _ = resampled_paths(pnl, 10_000.0, 500, np.random.default_rng(4))
    assert np.array_equal(a, b) and not np.array_equal(a, c)


def test_config_loads_and_refuses_bad_files(tmp_path: Path) -> None:
    assert isinstance(CONFIG, RiskConfig) and CONFIG.n_paths == 10_000
    base = ('"note": "", "n_paths": 10000, "ruin_fraction": "0.5", "drawdown_budget": "0.2",'
            ' "impact_coefficient": "1", "volume_lookback_sessions": 20')  # fmt: skip
    bad = {
        2: '{"version": 3, ' + base + "}",  # numbered wrongly
        4: '{"version": 4, ' + base.replace('"0.5"', '"1.5"') + "}",  # ruin above the cash
        5: '{"version": 5, ' + base.replace("10000", "10") + "}",  # too few paths
        6: '{"version": 6, ' + base + ', "extra": 1}',
    }
    for v, text in bad.items():
        (tmp_path / f"{v}.json").write_text(text)
        with pytest.raises(ValueError):
            load_risk_config(v, tmp_path)


def _contracts(m_details: Mapping[str, object]) -> float:
    cap = m_details["capacity"]
    assert isinstance(cap, dict)
    return float(str(cap["contracts"]))


def test_capacity_scales_with_the_size_of_each_fill(tables: FuturesTables, mkt: Market) -> None:
    # Every fill three times larger, same net P&L: impact grows 3 ** 1.5, the multiple
    # shrinks 3 ** 3, and contracts (multiple x base 3) by 9.
    out = _run(tables, 104_000)
    big = replace(out, fills=[replace(f, quantity=f.quantity * 3) for f in out.fills])
    vols = session_volumes(tables, ROOT, mkt)
    one, three = (measure_risk(o, mkt, vols, Decimal(100_000), "NQ", 1, CONFIG,
                               np.random.default_rng(0)).details for o in (out, big))  # fmt: skip
    assert _contracts(three) == pytest.approx(_contracts(one) / 9, rel=1e-12)


def test_base_position_is_the_largest_net_position(tables: FuturesTables, mkt: Market) -> None:
    # Enter twice and exit twice, one contract each: no fill is larger than 1, but the
    # position reaches 2 contracts.
    out = _run(tables, 104_000)
    entry, exit_ = out.fills[0], out.fills[1]
    assert entry.symbol == exit_.symbol and entry.quantity == -exit_.quantity
    fills = [entry, replace(entry, order_id=1000), exit_, replace(exit_, order_id=1001)]
    m = measure_risk(replace(out, fills=fills), mkt, session_volumes(tables, ROOT, mkt),
                     Decimal(100_000), "NQ", 1, CONFIG, np.random.default_rng(0))  # fmt: skip
    sizing = m.details["sizing"]
    assert isinstance(sizing, dict) and sizing["base_contracts"] == 2
