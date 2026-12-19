"""The progress file's edges (decision 0068).

Why it matters: progress is a convenience. A disk problem must not end a two-hour
trial, but it must be said, not swallowed; and the file must stay small however many
extra runs a trial makes.
"""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.gates.runner import GateResult, Outcome
from pipeline.gates.thresholds import Op
from pipeline.progress import (
    LOG_LINES,
    ExtraRun,
    GateJudged,
    ProgressFile,
    Stage,
    TrialEnded,
    TrialStarted,
)

T0 = datetime(2026, 12, 19, 12, tzinfo=UTC)
START = TrialStarted(T0, "run-1", "nq", 3, "standard", "2", None)


def test_nothing_is_written_before_the_trial_is_recorded(tmp_path: Path) -> None:
    sink = ProgressFile(tmp_path / "p")
    sink(Stage(T0, None))
    assert sink.path is None and not (tmp_path / "p").exists()


def test_an_unwritable_folder_is_said_once_and_the_trial_goes_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "p"
    blocker.write_text("a file where the folder should be")
    sink = ProgressFile(blocker)
    sink(START)
    sink(Stage(T0, "00"))
    err = capsys.readouterr().err
    assert err.count("progress: cannot write") == 1 and "the trial goes on" in err


def test_the_log_keeps_the_newest_lines_and_the_state_the_latest(tmp_path: Path) -> None:
    sink = ProgressFile(tmp_path)
    sink(START)
    for i in range(1, 501):
        sink(ExtraRun(T0 + timedelta(seconds=i), "permutations", i, 500))
    result = GateResult("06", Outcome.FAIL, "deflated_sharpe", Decimal("0.1610781543"),
                        Op.GE, "0.95", {}, "2")  # fmt: skip
    sink(GateJudged(T0 + timedelta(seconds=600), result))
    sink(TrialEnded(T0 + timedelta(seconds=601), "completed", first_failed="06"))
    body = json.loads((tmp_path / "run-1.json").read_text())
    assert len(body["log"]) == LOG_LINES
    assert body["log"][-2]["text"] == "gate 06: fail, deflated_sharpe 0.1611 (mark ≥ 0.95)"
    assert body["log"][-3]["text"] == "permuted markets: 500 of 500 done"
    assert body["updated_at"] == (T0 + timedelta(seconds=601)).isoformat()
    assert body["started_at"] == T0.isoformat()
    assert (body["status"], body["extra"]) == ("completed", None)
