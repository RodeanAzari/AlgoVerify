"""Phase A3's exit test, on synthetic data in LEAN (docs/12: "A second read of the holdout
is refused; two strategies show combined drawdown and correlation"; decision 0049).

Why it matters: this is the whole A3 path end to end, with the real engine where the
holdout is concerned. Two opening-range strategies are gated trials on development data
cut before the holdout; one opens the holdout through gate 09, which runs LEAN on the
holdout store's data with the window rederived; then every way of reading it again is
refused (the same strategy, a new trial of it, the same code under another name), and
the two strategies' kept results make a portfolio with a defined combined drawdown and
correlation.

Gates 00 to 08 are stand-ins that report: run for real they need about 150 LEAN runs a
trial. Their verdicts are tested elsewhere (gate 01's on known answers in
test_gate_01.py, 0050); here they only let a trial reach gate 09. Gate 09's own mark is
the owner's (thresholds version 3).
"""

import itertools
import shutil
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.reads import Reader
from pipeline.futures_trial import (
    ALGORITHM,
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
)
from pipeline.gate_09 import run_gate_09
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.runner import Gate, Measurement, Mode, Outcome
from pipeline.gates.thresholds import GateThreshold, Op, Thresholds, load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.holdout_store import HOLDOUT_DIR_ENV
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.runs import GateInputs, Market, TrialResult, run_trial
from tests.integration.conftest import Databases, Storage, new_bucket

DATA_START, DATA_END = date(2024, 2, 12), date(2024, 3, 22)
START, END = date(2024, 2, 13), date(2024, 3, 7)
HOLDOUT = HoldoutWindows(version=1, note="test", starts={"SYN_NQ": date(2024, 3, 11)})
OWNER = load_thresholds(3)
# The owner's gate 09 mark; gates 00 to 08 report (see the module docstring).
MARKS = Thresholds(
    version=95, published=True, published_at=date(2026, 12, 8), note="A3 exit check only",
    gates={**{g: GateThreshold(statistic=t.statistic, op=Op.REPORT)
              for g, t in OWNER.gates.items() if g != "09"}, "09": OWNER.gates["09"]},
)  # fmt: skip


def _clock() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: datetime(2026, 12, 8, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))


def _reporting(_inputs: GateInputs) -> list[Gate]:
    return [Gate(g, lambda g=g: Measurement(MARKS.gates[g].statistic, None))  # type: ignore[misc]
            for g in MARKS.gates if g != "09"]  # fmt: skip


def _window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
    return opening_range_window(tables, opening_range_spec(), start=first, end=last)


@pytest.mark.lean
def test_a3_exit_a_second_read_is_refused_and_two_strategies_combine(
    dbs: Databases, storage: Storage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "snapshots" / "syn"
    build_futures_snapshot(snapshot, seed=1, start=DATA_START, end=DATA_END)
    store = tmp_path / "holdout"
    shutil.copytree(snapshot, store / "syn")
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(store))
    config = tmp_path / "thresholds"
    config.mkdir()
    (config / "95.json").write_text(MARKS.model_dump_json())
    ws = f"ws-{uuid4()}"
    publish_thresholds(dbs.app, ws, MARKS, _clock())
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    tables = read_futures_snapshot(snapshot).tables

    def trial(strategy: str, **changes: str) -> TrialResult:
        params = opening_range_parameters(tables, opening_range_spec(), start=START, end=END,
                                          cash=1_000_000, margin=(20_000, 18_000),
                                          lean_future="NQ")  # fmt: skip
        return run_trial(
            dbs.app, workspace_id=ws, strategy_id=strategy, algorithm=ALGORITHM,
            snapshot_dir=snapshot, parameters={**params, **changes}, seed=11,
            pipeline_version="test", work=tmp_path / uuid4().hex, clock=_clock(),
            thresholds=MARKS, mode=Mode.STANDARD, gates=_reporting, applies=lambda _g: True,
            market=Market.FUTURES, holdout=HOLDOUT, outputs=outputs,
        )  # fmt: skip

    def gate_09(run_id: str) -> object:
        return run_gate_09(
            dbs.app, workspace_id=ws, run_id=run_id, algorithm=ALGORITHM,
            holdout_snapshot=store / "syn", holdout=HOLDOUT, outputs=outputs,
            work=tmp_path / uuid4().hex, clock=_clock(), thresholds_directory=config,
            window=_window,
        )  # fmt: skip

    a = trial("orb-30")
    b = trial("orb-45", range_minutes="45")
    for t in (a, b):
        assert t.verdict is not None and t.verdict.first_failed is None
        assert t.record.data_until == date(2024, 3, 8)

    # The first read: gate 09 runs LEAN on the holdout and records a real verdict.
    result = run_gate_09(
        dbs.app, workspace_id=ws, run_id=a.record.run_id, algorithm=ALGORITHM,
        holdout_snapshot=store / "syn", holdout=HOLDOUT, outputs=outputs,
        work=tmp_path / "gate09", clock=_clock(), thresholds_directory=config, window=_window,
    )  # fmt: skip
    assert result.result in (Outcome.PASS, Outcome.FAIL), result.details
    holdout_sessions = [d for d in read_futures_snapshot(snapshot).tables.sessions["date"]
                        if d.date() >= HOLDOUT.starts["SYN_NQ"]]  # fmt: skip
    assert result.details["holdout_returns"] == len(holdout_sessions) - 1

    # Every second read is refused, and nothing is written for it.
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        before = load_chain(conn, ws)
    again = trial("orb-30")  # a new trial of the same strategy
    renamed = trial("orb-30-renamed")  # the same code under another name
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        after_trials = load_chain(conn, ws)
    for run_id in (
        a.record.run_id,
        again.record.run_id,
        renamed.record.run_id,
        b.record.run_id,
    ):  # b shares the template's code, so it is refused too
        with pytest.raises(ValueError, match="already read the holdout"):
            gate_09(run_id)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    assert chain == after_trials and len(after_trials) > len(before)
    assert [r.kind for r in chain].count(EventKind.HOLDOUT_READ) == 1

    # Two strategies show combined drawdown and correlation.
    client = TestClient(create_app(Reader(dbs.app, outputs, ws, OWNER)))
    body = client.get(f"/api/portfolio?member={a.record.run_id}&weight=1"
                      f"&member={b.record.run_id}&weight=1").json()  # fmt: skip
    assert [m["strategy_id"] for m in body["members"]] == ["orb-30", "orb-45"]
    shown = "passed 09" if result.result is Outcome.PASS else "failed 09"
    assert [m["status"] for m in body["members"]] == [shown, "cleared 00-08"]
    assert 0.0 <= body["combined"]["max_drawdown"] < 1.0
    assert body["correlation"][0][1] is not None and -1.0 <= body["correlation"][0][1] <= 1.0
    assert body["average_correlation"] == body["correlation"][0][1]
    assert len(body["dates"]) >= 10
