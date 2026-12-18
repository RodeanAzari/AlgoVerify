"""The rule sheet through the ledger (decision 0062).

Why it matters: a sheet for a trial that has not met every condition must be refused
unless asked for as a draft, and a draft must say what is missing; the sheet is written
on this machine only, and nothing is written to the ledger.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from live.exit_check import load_exit_config
from live.reconcile import RefusedError, reconcile
from live.rule_sheet import main, rule_sheet
from pipeline.marketdata.futures import FuturesTables
from pipeline.outputs import OutputStore
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_live_monitor import _kinds, _trial, _ws
from tests.integration.test_live_reconcile import NQ, _deployed, _reference_rerun
from tests.integration.test_live_reconcile import tables as tables  # the module fixture
from tests.integration.test_research import snapshot_dir as snapshot_dir  # the module fixture

T = datetime(2026, 12, 18, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture
def outputs(storage: Storage) -> OutputStore:
    return OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))


def test_an_unready_trial_is_refused_or_drafted_and_nothing_is_written(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    ws, root, deployment_id, _ = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
              rerun=_reference_rerun([], dbs, ws), clock=lambda: datetime.now(UTC))  # fmt: skip
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs).record.run_id
    before = _kinds(dbs, ws)
    config = load_exit_config(1)
    with pytest.raises(RefusedError, match=r"not ready to hand over: .*gate 09"):
        rule_sheet(dbs.app, ws, trial, spec=NQ, exit_config=config, draft=False, root=root,
                   clock=lambda: T)  # fmt: skip
    assert not (root / "handover").exists()
    sheet = rule_sheet(dbs.app, ws, trial, spec=NQ, exit_config=config, draft=True, root=root,
                       clock=lambda: T)  # fmt: skip
    assert sheet.path == root / "handover" / trial / "rule-sheet-DRAFT.md"
    assert _kinds(dbs, ws) == before
    text = sheet.path.read_text()
    assert text.startswith("**DRAFT: NOT A HAND-OVER.**")
    for why in sheet.missing:
        assert f"- {why}\n" in text
    assert "the paper exit check is incomplete" in sheet.missing  # 3 sessions of 30
    assert "monitoring has not been run for this trial" in sheet.missing
    assert "a paper deployment ran under risk limits not set by the owner" in sheet.missing
    assert "Exit check: incomplete. 3 session(s) reconciled" in text
    assert "Deployments counted: 1." in text
    assert "Live version paper traded: code hash " in text


def test_the_command_refuses_an_unknown_trial_with_code_2(
    dbs: Databases, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("pipeline.futures_trial.local_engines", lambda name: (dbs.app, dbs.app))
    assert main(["--database", "unused", "--workspace", _ws(dbs), "--trial", "nope"]) == 2
    assert capsys.readouterr().err.startswith("REFUSED: no trial nope")


def test_the_program_is_not_built_for_an_unready_trial(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, outputs: OutputStore,
    snapshot_dir: Path,
) -> None:  # fmt: skip
    from live.config import load_live_config
    from live.handover import handover

    ws, root, _, _ = _deployed(dbs, tmp_path, tables, ws=_ws(dbs))
    trial = _trial(dbs, ws, snapshot_dir, tmp_path, outputs).record.run_id
    with pytest.raises(RefusedError, match="not ready to hand over"):
        handover(dbs.app, ws, trial, spec=NQ, exit_config=load_exit_config(1),
                 config=load_live_config(1), root=root, clock=lambda: T)  # fmt: skip
    assert not (root / "handover").exists()
