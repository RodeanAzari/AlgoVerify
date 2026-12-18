"""A futures trial whose extra runs go side by side gives the same gate inputs and the
same record as one run at a time (decision 0064).

Why it matters: the gates and the ledger see each extra run in order; gate 06's
markets are drawn from one seeded generator. A stand-in backtest whose result depends
on the exact data and parameters it was given, and that finishes in a random order,
shows that ``workers`` changes nothing a gate or the ledger sees.
"""

import random
import threading
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from engine.runner import RunOutput
from pipeline.gates.runner import Gate, Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.runs import GateInputs, Market, run_trial
from tests.integration.conftest import Databases
from tests.integration.test_futures_trial import (
    AFTER_DATA,
    _clock,
    _digest,
    _params,
    _window_closes,
)
from tests.integration.test_futures_trial import algorithm as algorithm  # fixture
from tests.integration.test_futures_trial import snapshot_dir as snapshot_dir  # fixture


class _DataDependent:
    """Its equity is a number taken from the data's and the parameters' hash."""

    def __init__(self, closes: list[datetime]) -> None:
        self.closes = closes
        self.lock = threading.Lock()
        self.calls = 0

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        with self.lock:
            self.calls += 1
        mark = int(_digest(lean_data)[:8], 16) + sum(map(ord, str(sorted(parameters.items()))))
        time.sleep(random.random() / 50)  # noqa: S311 (finish out of order)
        return RunOutput([], [(int(c.timestamp()), Decimal(mark + k))
                              for k, c in enumerate(self.closes)], "")  # fmt: skip


def _trial(dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp: Path, workers: int
           ) -> tuple[list[list[Any]], list[str], int]:  # fmt: skip
    params = _params(snapshot_dir)
    grid = tuple({**params, "range_minutes": str(m)} for m in (20, 25, 35, 40, 45))
    neighbours = tuple({**params, "range_minutes": str(m)} for m in (27, 33))
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return []

    ws = f"ws-{uuid4()}"
    bt = _DataDependent(_window_closes(snapshot_dir))
    run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=7, pipeline_version="test",
        work=tmp / uuid4().hex, clock=_clock(), thresholds=load_thresholds(2),
        mode=Mode.STANDARD, gates=gates, applies=lambda _g: True, backtest=bt,
        market=Market.FUTURES, grid=grid, lookahead=True, neighbours=neighbours,
        permutations=6, holdout=AFTER_DATA, workers=workers,
    )  # fmt: skip
    [i] = seen
    runs: list[list[Any]] = [
        [(r.parameters, r.output.equity) for r in i.grid],
        [(r.cut, r.parameters, r.output.equity) for r in i.lookahead],
        [(r.parameters, r.output.equity) for r in i.neighbours],
        [(r.parameters, r.output.equity) for r in i.permutations],
    ]
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        kinds = [r.kind.value for r in load_chain(conn, ws)]
    return runs, kinds, bt.calls


def test_side_by_side_runs_change_nothing_the_gates_or_the_ledger_see(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    one = _trial(dbs, snapshot_dir, algorithm, tmp_path, workers=1)
    four = _trial(dbs, snapshot_dir, algorithm, tmp_path, workers=4)
    assert one == four
    runs, _, calls = one
    assert calls == 1 + 5 + 2 + 2 + 6
    permuted = [equity for _, equity in runs[3]]
    assert len({str(e) for e in permuted}) == 6  # six different markets, in draw order
