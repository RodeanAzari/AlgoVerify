"""The futures gate builder (pipeline/gates/futures.py).

Why it matters: a rerun from the run record must build the same gates, so everything
comes from the spec, the trial's parameters, the snapshot and the recorded seed. A
builder handed the wrong kind of spec or data must refuse rather than test the wrong
thing, and gate 02's randomness must follow the recorded seed.
"""

from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from engine.runner import Fill, RunOutput
from pipeline.futures_trial import opening_range_spec, reference_fills
from pipeline.gates.futures import futures_gates
from pipeline.gates.overfitting import measure_pbo
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.significance import measure_deflated_sharpe
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.snapshot import SnapshotTables, empty_table
from pipeline.marketdata.synthetic_futures import generate
from pipeline.runs import GateInputs, GridRun, TrialHistory
from pipeline.spec.schema import Spec
from tests.pipeline.spec.test_schema import example

PARAMS = {"root": "SYN_NQ", "lean_future": "NQ", "cash": "100000"}


def _inputs(seed: int, tables: object, output: RunOutput | None = None) -> GateInputs:
    out = output or RunOutput([], [(0, Decimal(1))], "")
    return GateInputs(out, TrialHistory(1, ()), (), tables, seed)  # type: ignore[arg-type]


def _reference_run(tables: FuturesTables) -> RunOutput:
    """The opening-range strategy's fills from the reference simulator, which matches
    LEAN fill for fill (decision 0026), with its session-close window."""
    spec = opening_range_spec()
    start, end = date(2024, 2, 13), date(2024, 3, 21)
    ref, _ = reference_fills(tables, spec, start, end)
    fills = [Fill(i, f"NQ{15 if r.month == 202403 else 21}{'H' if r.month == 202403 else 'M'}24",
                  r.time_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), Decimal(r.quantity), r.price)
             for i, r in enumerate(ref)]  # fmt: skip
    closes = tables.sessions.set_index("date")["close"]
    window = [(int(closes[pd.Timestamp(d)].timestamp()), Decimal(1)) for d in (start, end)]
    return RunOutput(fills, window, "")


def test_builds_gate_02_seeded_from_the_run() -> None:
    tables = generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 3, 22)).tables
    build = futures_gates(opening_range_spec(), PARAMS)
    out = _reference_run(tables)

    def p(seed: int) -> Decimal | None:
        gates = build(_inputs(seed, tables, out))
        assert [g.id for g in gates] == ["00", "02", "03", "04", "05", "06", "07", "08"]
        return gates[1].measure().value

    assert p(3) == p(3)
    assert p(3) != p(4)


def test_a_run_with_no_fills_or_reruns_is_an_error_never_a_pass() -> None:
    tables = generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 2, 23)).tables
    gates = futures_gates(opening_range_spec(), PARAMS)(_inputs(3, tables))
    verdict = run_gates(gates, load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True)
    assert [r.result for r in verdict.results] == [Outcome.ERROR, *[Outcome.NOT_RUN] * 7]


def test_gates_05_and_06_measure_the_trials_grid_and_history() -> None:
    tables = generate(np.random.default_rng(1), date(2024, 2, 12), date(2024, 2, 23)).tables
    rng = np.random.default_rng(5)
    day = 86_400

    def run(returns: np.ndarray) -> RunOutput:
        equity = 100_000.0 * np.cumprod(np.concatenate([[1.0], 1.0 + returns]))
        return RunOutput([], [(i * day, Decimal(repr(float(v)))) for i, v in enumerate(equity)],
                         "")  # fmt: skip

    grid = tuple(GridRun({"x": str(j)}, run(rng.normal(0, 0.01, 64))) for j in range(4))
    output, history = run(rng.normal(0.001, 0.01, 64)), TrialHistory(7, (0.1, -0.05, 0.02))
    permuted = tuple(GridRun({}, run(rng.normal(0, 0.01, 64))) for _ in range(3))
    inputs = GateInputs(output, history, grid, tables, 3, permutations=permuted)
    gates = futures_gates(opening_range_spec(), PARAMS)(inputs)
    g05, g06 = gates[4], gates[5]
    assert (g05.id, g06.id) == ("05", "06")
    assert g05.measure() == measure_pbo(grid)
    assert g06.measure() == measure_deflated_sharpe(output, history, permuted)
    # A futures trial run without permutations cannot report the test: an error.
    bare = futures_gates(opening_range_spec(), PARAMS)(GateInputs(output, history, grid,
                                                                  tables, 3))  # fmt: skip
    with pytest.raises(ValueError, match="permutation"):
        bare[5].measure()


def test_refuses_a_root_other_than_the_specs() -> None:
    with pytest.raises(ValueError, match="root"):
        futures_gates(opening_range_spec(), {"root": "OTHER", "lean_future": "NQ"})


def test_refuses_a_stock_spec() -> None:
    with pytest.raises(ValueError, match="not a futures spec"):
        futures_gates(Spec.model_validate(example()), PARAMS)


def test_refuses_an_equity_snapshot() -> None:
    tables = SnapshotTables(**{n: empty_table(n) for n in SnapshotTables.__dataclass_fields__})
    with pytest.raises(ValueError, match="futures snapshot"):
        futures_gates(opening_range_spec(), PARAMS)(_inputs(3, tables))
