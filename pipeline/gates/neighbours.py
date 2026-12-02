"""Gate 04's neighbouring parameter values and its statistic (docs/03, decision 0031).

A neighbour moves one declared parameter one step either way from its chosen value and
holds the others (owner, 2 Dec 2026). A step is 10% of the parameter's declared range;
an integer parameter (value and range ends all integers) moves a whole number of units,
rounded half up and at least 1. A neighbour outside the declared range is dropped. Arithmetic is
exact (Decimal); values are formatted as the run's parameter strings, as the gate 05
grid does: integers plain, decimals fixed-point.

The statistic is the share of neighbours that are profitable net of costs (decision
0010): final session-close equity above the run's starting cash.
"""

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal

from pipeline.gates.runner import Gate, Measurement
from pipeline.runs import GridRun
from pipeline.spec.schema import Parameter

STEP_FRACTION = Decimal("0.1")


def _text(value: Decimal, integer: bool) -> str:
    return str(int(value)) if integer else format(value.normalize(), "f")


def neighbour_parameters(
    declared: Mapping[str, Parameter], run_parameters: Mapping[str, str]
) -> list[dict[str, str]]:
    """The trial's parameters with one declared parameter moved one step, for each
    parameter (in name order) and each direction (down, then up) that stays in range."""
    out: list[dict[str, str]] = []
    for name in sorted(declared):
        p = declared[name]
        low, high = (Decimal(v) for v in p.range)
        integer = all(isinstance(v, int) for v in (*p.range, p.value))
        value = Decimal(p.value)
        if run_parameters.get(name) != _text(value, integer):
            raise ValueError("a declared parameter is not the trial's value")
        step = (high - low) * STEP_FRACTION
        if integer:
            step = max(Decimal(1), step.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        for moved in (value - step, value + step):
            if low <= moved <= high:
                out.append({**run_parameters, name: _text(moved, integer)})
    return out


def measure_neighbours(neighbours: Sequence[GridRun]) -> Measurement:
    """Share of neighbour runs whose final equity exceeds their starting cash."""
    if not neighbours:
        raise ValueError("no neighbour runs: no declared parameter could move")
    profitable = 0
    for run in neighbours:
        if not run.output.equity:
            raise ValueError("a neighbour run has no equity")
        try:
            cash = Decimal(run.parameters["cash"])
        except (KeyError, ArithmeticError) as exc:
            raise ValueError("a neighbour run has no starting cash") from exc
        profitable += run.output.equity[-1][1] > cash
    return Measurement(
        "profitable_neighbours_share",
        Decimal(profitable) / Decimal(len(neighbours)),
        {
            "n_neighbours": len(neighbours),
            "n_profitable": profitable,
            "step_fraction_of_range": str(STEP_FRACTION),
        },
    )


def gate_04(neighbours: Sequence[GridRun]) -> Gate:
    """Gate 04 for one run, for a gate builder passed to ``run_trial``."""
    return Gate("04", lambda: measure_neighbours(neighbours))
