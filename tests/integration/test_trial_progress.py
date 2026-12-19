"""A trial's progress as it runs (decision 0068).

Why it matters: the owner watches a two-hour trial from this. Each event must tell the
truth about the record: "recorded" only once the ledger holds the trial (rule 1), each
gate's result exactly the one the verdict keeps, extra runs counted as they finish
however many run at once, and the ending only once the ledger has closed the run, with
an error or a cancel reported as such. Progress must change nothing the ledger sees.
"""

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from engine.runner import RunOutput
from pipeline.gates.runner import Gate, Measurement, Mode
from pipeline.gates.thresholds import load_thresholds
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.progress import (
    ExtraRun,
    GateJudged,
    ProgressEvent,
    ProgressFile,
    Stage,
    TrialEnded,
    TrialStarted,
)
from pipeline.runs import GateInputs, Market, TrialResult, run_trial
from tests.integration.conftest import Databases
from tests.integration.test_futures_trial import AFTER_DATA, _clock, _params, _window_closes
from tests.integration.test_futures_trial import algorithm as algorithm  # fixture
from tests.integration.test_futures_trial import snapshot_dir as snapshot_dir  # fixture
from tests.integration.test_parallel_trial import _DataDependent


def _gates(inputs: GateInputs) -> list[Gate]:
    """Gates 04 to 06 read their extra runs, as the real ones do, and judge made-up values:
    04 passes, 05 fails, 06 measures nothing it is configured for (an error)."""

    def g04() -> Measurement:
        assert len(inputs.neighbours) == 2
        return Measurement("profitable_neighbours_share", Decimal("1"))

    def g05() -> Measurement:
        assert len(inputs.grid) == 3
        return Measurement("probability_of_backtest_overfitting", Decimal("0.6"))

    def g06() -> Measurement:
        assert len(inputs.permutations) == 4
        return Measurement("not_the_statistic", Decimal("0.99"))

    return [Gate("04", g04), Gate("05", g05), Gate("06", g06)]


def _closed(dbs: Databases, ws: str) -> list[str]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return [r.kind.value for r in load_chain(conn, ws)]


def _trial(dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp: Path, *, workers: int = 1,
           sink: Callable[[ProgressEvent], None] | None = None, backtest: Any = None,
           gates: Callable[[GateInputs], list[Gate]] = _gates, ws: str | None = None
           ) -> TrialResult:  # fmt: skip
    params = _params(snapshot_dir)
    return run_trial(
        dbs.app, workspace_id=ws or f"ws-{uuid4()}", strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=7, pipeline_version="test",
        work=tmp / uuid4().hex, clock=_clock(), thresholds=load_thresholds(2),
        mode=Mode.DIAGNOSTIC, gates=gates, applies=lambda _g: True,
        backtest=backtest or _DataDependent(_window_closes(snapshot_dir)),
        market=Market.FUTURES,
        grid=tuple({**params, "range_minutes": str(m)} for m in (20, 25, 35)),
        neighbours=tuple({**params, "range_minutes": str(m)} for m in (27, 33)),
        permutations=4, holdout=AFTER_DATA, workers=workers, progress=sink,
    )  # fmt: skip


@pytest.mark.parametrize("workers", [1, 4])
def test_events_follow_the_record_in_order(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path, workers: int
) -> None:
    ws = f"ws-{uuid4()}"
    events: list[ProgressEvent] = []
    ledger_at: dict[str, list[str]] = {}

    def sink(e: ProgressEvent) -> None:
        events.append(e)
        if isinstance(e, TrialStarted | TrialEnded):
            ledger_at[type(e).__name__] = _closed(dbs, ws)

    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, workers=workers, sink=sink, ws=ws)

    # Recorded before it is said to be; ended only after the ledger closed it.
    assert ledger_at["TrialStarted"] == ["trial_started"]
    assert ledger_at["TrialEnded"][-1] == "run_finished"
    first, *middle, last = events
    assert isinstance(first, TrialStarted) and first.run_id == result.record.run_id
    assert first.trial_number == result.record.trial_number and first.mode == "diagnostic"
    assert last == TrialEnded(last.at, "completed", first_failed="05")
    assert middle[0] == Stage(middle[0].at, None)

    # Each gate: started, its extra runs counted 1..n as they finish, then judged.
    shape = [
        (type(e).__name__, getattr(e, "gate", None) or getattr(e, "kind", None)) for e in middle[1:]
    ]
    assert [s for s in shape if s[0] != "ExtraRun"] == [
        ("Stage", "04"), ("GateJudged", None), ("Stage", "05"), ("GateJudged", None),
        ("Stage", "06"), ("GateJudged", None),
    ]  # fmt: skip
    extra = [(e.kind, e.done, e.total) for e in middle if isinstance(e, ExtraRun)]
    assert extra == (
        [("neighbours", i, 2) for i in (1, 2)]
        + [("grid", i, 3) for i in (1, 2, 3)]
        + [("permutations", i, 4) for i in (1, 2, 3, 4)]
    )
    stages = [e for e in middle if isinstance(e, Stage | GateJudged)]
    for i in range(1, len(stages), 2):  # extra runs fall between their gate's two events
        start, end = middle.index(stages[i - 1]), middle.index(stages[i])
        kinds = {e.kind for e in middle[start:end] if isinstance(e, ExtraRun)}
        assert len(kinds) <= 1

    # Judged results are the verdict's own, in order; times come from the trial's clock.
    judged = [e.result for e in middle if isinstance(e, GateJudged)]
    assert judged == result.verdict.results
    assert [r.result.value for r in judged] == ["pass", "fail", "error"]
    times = [e.at for e in events]
    assert times == sorted(times)


def test_progress_changes_nothing_the_ledger_sees(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    quiet = _trial(dbs, snapshot_dir, algorithm, tmp_path)
    loud = _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=lambda _e: None)
    assert quiet.verdict == loud.verdict
    assert quiet.result_hash == loud.result_hash


def test_an_error_and_a_cancel_are_reported_after_the_ledger_closes_them(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    def broken(**_kw: object) -> RunOutput:
        raise RuntimeError("engine fell over")

    ws = f"ws-{uuid4()}"
    events: list[ProgressEvent] = []
    seen: list[str] = []

    def sink(e: ProgressEvent) -> None:
        events.append(e)
        if isinstance(e, TrialEnded):
            seen.extend(_closed(dbs, ws))

    with pytest.raises(RuntimeError):
        _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=sink, backtest=broken, ws=ws)
    assert isinstance(events[-1], TrialEnded) and events[-1].status == "error"
    assert "RuntimeError" in (events[-1].error or "")
    assert seen[-1] == "run_finished"

    def interrupted(_inputs: GateInputs) -> list[Gate]:
        def stop() -> Measurement:
            raise KeyboardInterrupt

        return [Gate("04", stop)]

    events.clear()
    with pytest.raises(KeyboardInterrupt):
        _trial(dbs, snapshot_dir, algorithm, tmp_path, sink=events.append, gates=interrupted)
    assert events[-1] == TrialEnded(events[-1].at, "cancelled")
    assert isinstance(events[-2], Stage) and events[-2].gate == "04"


def test_the_progress_file_ends_as_the_record_does(
    dbs: Databases, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "progress"
    sink = ProgressFile(folder)
    result = _trial(dbs, snapshot_dir, algorithm, tmp_path, workers=4, sink=sink)
    path = folder / f"{result.record.run_id}.json"
    assert sink.path == path
    body = json.loads(path.read_text())
    assert [p.name for p in folder.iterdir()] == [path.name]  # no half-written file left
    assert (body["status"], body["first_failed"], body["gate"], body["extra"]) == (
        "completed", "05", None, None,
    )  # fmt: skip
    assert [(g["gate"], g["result"], g["value"]) for g in body["gates"]] == [
        ("04", "pass", "1"), ("05", "fail", "0.6"), ("06", "error", None),
    ]  # fmt: skip
    assert body["log"][0]["text"] == f"trial {result.record.trial_number} recorded, diagnostic run"
    assert body["log"][-1]["text"] == "run finished: verdict gate 05"
    assert "permuted markets: 4 of 4 done" in [line["text"] for line in body["log"]]
    # Never the strategy's parameters or code (rule 9).
    for secret in ("range_minutes", "contracts", str(algorithm)):
        assert secret not in path.read_text()
