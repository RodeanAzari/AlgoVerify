"""The configuration grid gate 05 runs (decision 0017).

From each parameter's declared range, k evenly spaced values including both ends, with
k the largest integer such that k ** p <= GRID_SIZE for p parameters (at least 2): 50
values for one parameter, 7 each for two, 3 for three, 2 for four or five. With six or
more parameters the 2 ** p corners exceed GRID_SIZE, and GRID_SIZE distinct corners are
sampled with the run's generator.

Arithmetic is exact (Decimal). A parameter whose value and range ends are all integers
is an integer parameter (decision 0032, as gate 04 does): its values are rounded half up
and repeats dropped, so a narrow range gives fewer values. Values are formatted as the
run's parameter strings: integers plain, decimals fixed-point.
"""

import itertools
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

import numpy as np

from pipeline.spec.schema import Parameter

GRID_SIZE = 50


def _values_per_parameter(p: int) -> int:
    k = 2
    while (k + 1) ** p <= GRID_SIZE:
        k += 1
    return k


def axis_values(param: Parameter, k: int) -> list[str]:
    """k evenly spaced values of the declared range, both ends included (module notes)."""
    low, high = (Decimal(v) for v in param.range)
    points = [low + (high - low) * i / (k - 1) for i in range(k)]
    if all(isinstance(v, int) for v in (*param.range, param.value)):
        ints = sorted({int(v.quantize(Decimal(1), rounding=ROUND_HALF_UP)) for v in points})
        return [str(v) for v in ints]
    return [format(v.normalize(), "f") for v in points]


def configuration_grid(
    parameters: Mapping[str, Parameter], rng: np.random.Generator
) -> list[dict[str, str]]:
    """Parameter sets to run, in grid order. Raises if there are no parameters."""
    if not parameters:
        raise ValueError("a grid needs at least one declared parameter")
    names = sorted(parameters)
    k = _values_per_parameter(len(names))
    axes = [axis_values(parameters[n], k) for n in names]
    points = list(itertools.product(*axes))
    if len(points) > GRID_SIZE:
        chosen = np.sort(rng.choice(len(points), size=GRID_SIZE, replace=False))
        points = [points[i] for i in chosen]
    return [dict(zip(names, point, strict=True)) for point in points]
