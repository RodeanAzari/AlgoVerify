"""The gate 05 grid follows the owner's rule (decision 0017).

Why it matters: the grid decides which configurations PBO compares. Too few and the
statistic is meaningless (the paper wants N well above 10); a grid that missed a range end
or drifted from even spacing would test something other than what the report says.
"""

import itertools
from decimal import Decimal

import numpy as np
import pytest

from pipeline.gates.grid import GRID_SIZE, configuration_grid
from pipeline.spec.schema import Parameter


def _p(low: int | str, high: int | str, value: int | str | None = None) -> Parameter:
    return Parameter.model_validate({"value": low if value is None else value,
                                     "range": [low, high]})  # fmt: skip


def _grid(n: int, low: int = 0, high: int = 1000, seed: int = 0) -> list[dict[str, str]]:
    params = {f"p{i}": _p(low, high) for i in range(n)}
    return configuration_grid(params, np.random.default_rng(seed))


@pytest.mark.parametrize(("p", "size"), [(1, 50), (2, 49), (3, 27), (4, 16), (5, 32),
                                         (6, 50), (7, 50)])  # fmt: skip
def test_grid_size_by_parameter_count(p: int, size: int) -> None:
    grid = _grid(p)
    assert len(grid) == size
    assert len({tuple(sorted(g.items())) for g in grid}) == size  # all distinct


def test_one_parameter_is_evenly_spaced_with_both_ends() -> None:
    values = [Decimal(g["x"]) for g in configuration_grid({"x": _p("0.5", "5.4")},
                                                          np.random.default_rng(0))]  # fmt: skip
    assert values[0] == Decimal("0.5") and values[-1] == Decimal("5.4")
    assert values[1] == Decimal("0.6")  # step (5.4 - 0.5) / 49 = 0.1, exact
    assert all(b - a == Decimal("0.1") for a, b in itertools.pairwise(values))


def test_three_parameters_take_low_middle_high() -> None:
    grid = configuration_grid({"a": _p(10, 20), "b": _p("0.1", "0.3", "0.2"), "c": _p(1, 2)},
                              np.random.default_rng(0))  # fmt: skip
    assert sorted({g["a"] for g in grid}, key=int) == ["10", "15", "20"]
    assert sorted({g["b"] for g in grid}) == ["0.1", "0.2", "0.3"]
    assert sorted({g["c"] for g in grid}) == ["1", "2"]  # 1, 1.5 -> 2, 2: repeats dropped
    assert len(grid) == 3 * 3 * 2


def test_integer_parameter_rounds_half_up_and_drops_repeats() -> None:
    grid = configuration_grid({"n": _p(1, 4)}, np.random.default_rng(0))
    assert [g["n"] for g in grid] == ["1", "2", "3", "4"]  # 50 points over [1, 4]
    grid = configuration_grid({"a": _p(0, 3), "b": _p(0, 1)}, np.random.default_rng(0))
    # 7 points over [0, 3] step 0.5: 0, 0.5, 1, 1.5, 2, 2.5, 3 -> 0, 1, 1, 2, 2, 3, 3.
    assert sorted({g["a"] for g in grid}, key=int) == ["0", "1", "2", "3"]


def test_decimal_value_makes_a_decimal_parameter_even_with_integer_range_ends() -> None:
    # The spec stores 2.0 as 2, so the range ends alone cannot tell; the value can.
    p = Parameter.model_validate_json('{"value": 1.5, "range": [1, 2.0]}')
    grid = configuration_grid({"a": p, "b": _p(0, 1), "c": _p(0, 1)}, np.random.default_rng(0))
    assert sorted({g["a"] for g in grid}) == ["1", "1.5", "2"]


def test_sampled_grid_is_reproducible_and_seeded() -> None:
    assert _grid(7, seed=5) == _grid(7, seed=5)
    assert _grid(7, seed=5) != _grid(7, seed=6)
    assert all(set(g.values()) <= {"0", "1000"} for g in _grid(7))  # corners only
    assert len(_grid(8)) == GRID_SIZE


def test_no_parameters_raises() -> None:
    with pytest.raises(ValueError, match="parameter"):
        configuration_grid({}, np.random.default_rng(0))


def test_halves_round_up() -> None:
    grid = configuration_grid({"a": _p(0, 5), "b": _p(0, 1), "c": _p(0, 1)},
                              np.random.default_rng(0))  # fmt: skip
    assert sorted({g["a"] for g in grid}, key=int) == ["0", "3", "5"]  # 2.5 -> 3, not 2


def test_grid_does_not_depend_on_declaration_order() -> None:
    names = [f"p{i}" for i in range(7)]
    forward = {n: _p(0, 10) for n in names}
    backward = {n: _p(0, 10) for n in reversed(names)}
    rng = np.random.default_rng
    assert configuration_grid(forward, rng(3)) == configuration_grid(backward, rng(3))
