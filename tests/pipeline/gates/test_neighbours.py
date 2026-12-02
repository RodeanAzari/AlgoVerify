"""Gate 04: neighbouring parameter values and the share that is profitable (0031, 0010).

Why it matters: a strategy profitable only at a narrow peak of its parameters is likely
fitted to noise. The owner set a neighbour as one declared parameter moved 10% of its
range either way, the others held (integer parameters by whole units, at least one),
and the mark as at least 70% profitable net of costs. Neighbours outside the declared
range are not invented. The values must be the trial's own, or the gate tests some
other point. A share that cannot be computed is an error, never a pass.
"""

from decimal import Decimal

import pytest

from engine.runner import RunOutput
from pipeline.gates.neighbours import gate_04, measure_neighbours, neighbour_parameters
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.runs import GridRun
from pipeline.spec.schema import Parameter


def _p(value: object, low: object, high: object) -> Parameter:
    return Parameter.model_validate({"value": value, "range": [low, high]})


RUN = {"start": "2024-01-02", "cash": "100000", "range_minutes": "30", "band": "1.5"}


def test_integer_and_decimal_parameters_move_ten_percent_of_their_range() -> None:
    # band's range ends are whole numbers but its value is not: a decimal parameter.
    declared = {"range_minutes": _p(30, 10, 60), "band": _p(Decimal("1.5"), 1, 2)}
    # band: range 1, step 0.1; range_minutes: range 50, step 5. Name order, down then up.
    assert neighbour_parameters(declared, RUN) == [
        {**RUN, "band": "1.4"},
        {**RUN, "band": "1.6"},
        {**RUN, "range_minutes": "25"},
        {**RUN, "range_minutes": "35"},
    ]


@pytest.mark.parametrize(
    ("param", "value", "want"),
    [
        (_p(10, 10, 60), "10", ["15"]),  # at the low end: no neighbour below
        (_p(60, 10, 60), "60", ["55"]),
        (_p(2, 1, 3), "2", ["1", "3"]),  # 10% of 2 is 0.2: an integer moves at least 1
        (_p(10, 0, 25), "10", ["7", "13"]),  # 2.5 rounds half up to 3
        (_p(14, 0, 24), "14", ["12", "16"]),  # 2.4 rounds to 2
    ],
)
def test_steps_stay_in_range_and_integers_move_whole_units(
    param: Parameter, value: str, want: list[str]
) -> None:
    got = neighbour_parameters({"x": param}, {"x": value})
    assert [n["x"] for n in got] == want


def test_a_value_that_is_not_the_trials_is_refused() -> None:
    with pytest.raises(ValueError, match="not the trial's value"):
        neighbour_parameters({"range_minutes": _p(30, 10, 60)}, {**RUN, "range_minutes": "31"})
    with pytest.raises(ValueError, match="not the trial's value"):
        neighbour_parameters({"other": _p(30, 10, 60)}, RUN)


def _run(final: str, cash: str = "100000") -> GridRun:
    return GridRun({"cash": cash}, RunOutput([], [(1, Decimal(cash)), (2, Decimal(final))], ""))


def test_share_of_neighbours_with_final_equity_above_starting_cash() -> None:
    m = measure_neighbours([_run("100001"), _run("150000"), _run("100000"), _run("99000")])
    # Breaking even is not a profit.
    assert m.value == Decimal("0.5")
    assert m.details == {"n_neighbours": 4, "n_profitable": 2, "step_fraction_of_range": "0.1"}


@pytest.mark.parametrize(("profitable", "result"), [(7, Outcome.PASS), (6, Outcome.FAIL)])
def test_runner_judges_it_against_the_owners_mark(profitable: int, result: Outcome) -> None:
    runs = [_run("100500")] * profitable + [_run("99500")] * (10 - profitable)
    verdict = run_gates([gate_04(runs)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    assert verdict.results[0].result is result


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [GridRun({}, RunOutput([], [(1, Decimal(1))], ""))],  # no starting cash
        [GridRun({"cash": "x"}, RunOutput([], [(1, Decimal(1))], ""))],
        [GridRun({"cash": "1"}, RunOutput([], [], ""))],  # no equity
    ],
)
def test_what_cannot_be_measured_is_an_error(runs: list[GridRun]) -> None:
    verdict = run_gates([gate_04(runs)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    assert verdict.results[0].result is Outcome.ERROR
