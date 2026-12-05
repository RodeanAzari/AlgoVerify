"""What the exit harness counts as a rejection (docs/12 A2 exit test; owner, 4 Dec).

Why it matters: "rejected every time" is only evidence if the rejection is on edge. A
strategy failing gate 00 for too little data, or a gate that errored, says nothing about
whether the gates catch a strategy with no edge; counting either would let the harness
pass while the pipeline is broken.
"""

from decimal import Decimal

import numpy as np
import pytest

from pipeline.exit_harness import (
    best_setting,
    judge_rejection,
    overfit_spec,
    random_entry_spec,
    random_settings,
)
from pipeline.gates.runner import GateResult, Mode, Outcome, Verdict
from pipeline.spec.schema import GateId


def _verdict(*results: tuple[GateId, Outcome]) -> Verdict:
    rows = [GateResult(g, o, None, Decimal(0) if o is not Outcome.ERROR else None, None, None,
                       {"error": "EngineError"} if o is Outcome.ERROR else {}, "2")
            for g, o in results]  # fmt: skip
    return Verdict(Mode.STANDARD, "2", rows)


P, F, E, N = Outcome.PASS, Outcome.FAIL, Outcome.ERROR, Outcome.NOT_RUN


@pytest.mark.parametrize(
    ("results", "ok", "reason"),
    [
        ((("00", P), ("02", F), ("03", N)), True, "failed gate 02"),
        ((("00", P), ("02", P), ("03", P), ("04", P), ("05", P), ("06", F)), True,
         "failed gate 06"),
        ((("00", F), ("02", N)), False, "gate 00 fail: not judged on edge"),
        ((("00", E), ("02", N)), False, "gate 00 error: not judged on edge"),
        ((("02", F),), False, "gate 00 absent: not judged on edge"),
        ((("00", P), ("02", P), ("03", P)), False, "no gate failed: accepted"),
        ((("00", P), ("02", P), ("05", E)), False, "gate 05 error: EngineError"),
    ],
)  # fmt: skip
def test_only_a_failure_after_gate_00_passed_is_a_rejection(
    results: tuple[tuple[GateId, Outcome], ...], ok: bool, reason: str
) -> None:
    rejection = judge_rejection(_verdict(*results))
    assert (rejection.ok, rejection.reason) == (ok, reason)


def test_fixture_spec_declares_one_parameter_and_every_gate() -> None:
    spec = random_entry_spec()
    assert set(spec.parameters) == {"hold_minutes"}
    assert all(spec.applies(g) for g in ("00", "02", "05", "06", "08"))


def test_settings_are_whole_numbers_inside_each_range_and_reach_both_ends() -> None:
    spec = overfit_spec()
    settings = random_settings(spec, np.random.default_rng(0), 2000)
    assert len(settings) == 2000
    for name, parameter in spec.parameters.items():
        values = [int(s[name]) for s in settings]
        low, high = parameter.range
        assert min(values) == low and max(values) == high  # inclusive at both ends
    assert random_settings(spec, np.random.default_rng(0), 5) == settings[:5]  # seeded
    assert len({tuple(sorted(s.items())) for s in settings[:300]}) == 300


def test_best_is_the_highest_defined_sharpe_first_on_a_tie() -> None:
    a, b, c, d = ({"k": str(i)} for i in range(4))
    assert best_setting([(a, 0.1), (b, None), (c, 0.3), (d, 0.3)]) == c
    assert best_setting([(a, -0.2), (b, -0.1)]) == b  # even when all lose
    with pytest.raises(ValueError, match="defined"):
        best_setting([(a, None)])
