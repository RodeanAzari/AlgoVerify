"""Gate 01 on known answers, in LEAN (decision 0050).

Why it matters: the gate is only worth having if the real engine, running the trial's
own code on the cases, reproduces the trades the owner worked out by hand, and if a
small slip in the code (here a breakout taken on a touch of the range, ``>=`` for
``>``) makes it fail, so a standard trial stops at gate 01. Five more planted slips
were caught the same way when the gate was built (decision 0050).
"""

import itertools
import shutil
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from pipeline.futures_trial import (
    ALGORITHM,
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
)
from pipeline.gates.known_answers import KnownAnswerSetup, gate_01, load_known_answers
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import Gate, Mode, Outcome
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.runs import GateInputs, Market, TrialResult, run_trial
from tests.integration.conftest import Databases

KNOWN_ANSWERS = Path(__file__).resolve().parents[2] / "engine/known_answers/nq_opening_range.json"
OWNER = load_thresholds(3)
AFTER_DATA = HoldoutWindows(version=1, note="test", starts={"SYN_NQ": date(2024, 3, 1)})


def _clock() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: datetime(2026, 12, 8, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))


def _window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
    return opening_range_window(tables, opening_range_spec(), start=first, end=last)


def _gate_01_only(inputs: GateInputs) -> list[Gate]:
    assert inputs.known_answers is not None
    return [gate_01(inputs.known_answers, inputs.known_answer_runs)]


@pytest.mark.lean
def test_the_template_passes_its_known_answers_and_a_planted_slip_fails(
    dbs: Databases, tmp_path: Path
) -> None:
    snapshot = tmp_path / "snapshot"
    build_futures_snapshot(snapshot, seed=1, start=date(2024, 2, 12), end=date(2024, 2, 23))
    tables = read_futures_snapshot(snapshot).tables
    params = opening_range_parameters(tables, opening_range_spec(), start=date(2024, 2, 13),
                                      end=date(2024, 2, 22), cash=1_000_000,
                                      margin=(20_000, 18_000), lean_future="NQ")  # fmt: skip
    ws = f"ws-{uuid4()}"
    publish_thresholds(dbs.app, ws, OWNER, _clock())
    answers = load_known_answers(KNOWN_ANSWERS)

    def trial(algorithm: Path) -> TrialResult:
        return run_trial(
            dbs.app, workspace_id=ws, strategy_id="orb", algorithm=algorithm,
            snapshot_dir=snapshot, parameters=params, seed=0, pipeline_version="test",
            work=tmp_path / uuid4().hex, clock=_clock(), thresholds=OWNER,
            mode=Mode.STANDARD, gates=_gate_01_only, applies=lambda _g: True,
            market=Market.FUTURES, holdout=AFTER_DATA,
            known_answers=KnownAnswerSetup(answers, _window),
        )  # fmt: skip

    good = trial(ALGORITHM).verdict.results[0]
    assert good.result is Outcome.PASS, good.details
    assert good.value == 1
    assert good.details["cases"] == [{"expected": n, "produced": n, "matched": n}
                                     for n in (2, 2, 4)]  # fmt: skip

    slipped = tmp_path / "slipped"
    shutil.copytree(ALGORITHM, slipped)
    main = slipped / "main.py"
    text = main.read_text()
    assert text.count("if bar.close > self.high:") == 1
    main.write_text(text.replace("if bar.close > self.high:", "if bar.close >= self.high:"))
    bad = trial(slipped).verdict
    assert bad.first_failed == "01"
    assert bad.results[0].result is Outcome.FAIL
    assert bad.results[0].value is not None and bad.results[0].value < 1
