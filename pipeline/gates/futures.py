"""The gate builder for futures trials (phase A2, docs/12-owner-first.md).

``futures_gates`` turns a futures spec and the trial's parameters into the ``gates``
argument of ``run_trial``. Everything a gate needs comes from the spec (roll rule,
costs), the trial's parameters (root, LEAN ticker), the snapshot the trial ran on and
its recorded seed, so a rerun from the run record builds the same gates.

Gates built so far: 00 (decision 0029; the trial must be run with ``lookahead=True``),
02 (decision 0028), 03 (decision 0030), 04 (decision 0031; the trial must be run
with ``neighbours=neighbour_parameters(...)``), 05 (decisions 0016, 0017, 0032; run with
``grid=``, the ``configuration_grid`` sets merged into the trial's parameters) and 06
(decisions 0014, 0015, 0033; run with ``permutations=``), 07 (decision 0034) and 08
(decision 0035) on the session-close equity, and 01 on known answers (decision 0050)
when the trial was run with ``known_answers=``; without them gate 01 is absent, so the
trial can never read the holdout (decision 0046). Gate 08 draws from its own stream of
the run's seed (``GATE_08_STREAM``), so its paths do not depend on whether gate 02 ran.
"""

from collections.abc import Callable, Sequence
from decimal import Decimal

import numpy as np

from pipeline.gates.audit import gate_00_futures
from pipeline.gates.baseline_futures import gate_02_futures
from pipeline.gates.costs import gate_03_futures
from pipeline.gates.known_answers import gate_01
from pipeline.gates.neighbours import gate_04
from pipeline.gates.overfitting import gate_05
from pipeline.gates.regimes import gate_07_futures
from pipeline.gates.risk import gate_08_futures
from pipeline.gates.runner import Gate
from pipeline.gates.significance import gate_06
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import (
    RollRule,
    SessionsBeforeLastTrade,
    VolumeCrossover,
)
from pipeline.runs import GateInputs
from pipeline.spec.schema import FuturesCosts, FuturesUniverse, SessionsBeforeLastTradeRoll, Spec

GATE_08_STREAM = 8


def roll_rule(spec: Spec) -> RollRule:
    """The spec's stated roll rule as a ``pipeline.marketdata.rolls`` rule."""
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    roll = spec.universe.roll
    months = None if roll.months is None else tuple(roll.months)
    if isinstance(roll, SessionsBeforeLastTradeRoll):
        return SessionsBeforeLastTrade(roll.sessions, months)
    return VolumeCrossover(months)


def futures_gates(spec: Spec, parameters: dict[str, str]) -> Callable[[GateInputs], Sequence[Gate]]:
    """A gate builder for a futures trial of ``spec`` run with ``parameters``."""
    if not isinstance(spec.universe, FuturesUniverse) or not isinstance(spec.costs, FuturesCosts):
        raise ValueError("not a futures spec")
    root, rule = spec.universe.root, roll_rule(spec)
    slippage = spec.costs.slippage_ticks
    commission = Decimal(spec.costs.commission_per_contract)
    if parameters.get("root") != root:
        raise ValueError("the trial's root is not the spec's")
    lean_future = parameters["lean_future"]
    n_parameters = len(spec.parameters)
    weighting = spec.weighting.get("scheme")
    cash = Decimal(parameters["cash"])

    def build(inputs: GateInputs) -> Sequence[Gate]:
        if not isinstance(inputs.tables, FuturesTables):
            raise ValueError("a futures trial needs a futures snapshot")
        rng = np.random.default_rng(inputs.seed)
        fidelity = ([] if inputs.known_answers is None
                    else [gate_01(inputs.known_answers, inputs.known_answer_runs)])  # fmt: skip
        return [
            gate_00_futures(inputs.output, inputs.lookahead, inputs.tables, root, n_parameters),
            *fidelity,
            gate_02_futures(inputs.output, inputs.tables, root, rule, lean_future, slippage,
                            commission, rng),
            gate_03_futures(inputs.output, inputs.tables, root, rule, lean_future, slippage,
                            commission, weighting),
            gate_04(inputs.neighbours),
            gate_05(inputs.grid),
            gate_06(inputs.output, inputs.history, inputs.permutations),
            gate_07_futures(inputs.output, inputs.tables, root, rule, cash),
            gate_08_futures(inputs.output, inputs.tables, root, rule, cash, lean_future,
                            slippage, np.random.default_rng([inputs.seed, GATE_08_STREAM])),
        ]  # fmt: skip

    return build
