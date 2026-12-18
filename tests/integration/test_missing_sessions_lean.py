"""A trial over a history with a session that has no bars, in LEAN, through every
futures gate (decision 0060).

Why it matters: the owner's NQ history has six sessions with no bars. A trial is
permanent, so before the real one runs, the whole path must be shown to cope with a
named hole: LEAN may fail to load exactly that day and nothing else, the strategy does
not trade it, and no gate errors because of it. Fewer grid configurations and permuted
markets than a real trial, to keep the test short; every gate still runs.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest

from pipeline.futures_trial import ALGORITHM
from pipeline.gates.futures import futures_gates
from pipeline.gates.known_answers import KnownAnswerSetup, load_known_answers
from pipeline.gates.runner import Mode, Outcome
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import read_futures_snapshot, write_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.nq_trial import KNOWN_ANSWERS, plan
from pipeline.runs import Market, run_trial
from pipeline.spec.schema import spec_hash
from tests.integration.conftest import Databases

pytestmark = pytest.mark.lean

AFTER = HoldoutWindows(version=1, note="t", starts={"SYN_NQ": date(2024, 7, 1)})


def _holed_snapshot(tmp: Path) -> tuple[Path, date]:
    whole = tmp / "whole"
    build_futures_snapshot(whole, seed=3, start=date(2024, 1, 2), end=date(2024, 6, 28))
    tables = read_futures_snapshot(whole).tables
    days = sorted(d.date() for d in tables.sessions["date"])
    hole = days[40]  # a mid-window weekday, no roll
    ny = tables.bars["time"].dt.tz_convert("America/New_York").dt.date
    keep = (ny != hole) & (tables.bars["time"].dt.date != hole)
    holed = tmp / "holed"
    write_futures_snapshot(holed, replace(tables, bars=tables.bars[keep]), as_of=days[-1],
                           source={"kind": "synthetic", "note": "one session removed"})  # fmt: skip
    return holed, hole


def test_a_named_hole_runs_through_every_gate_in_lean(dbs: Databases, tmp_path: Path) -> None:
    snapshot, hole = _holed_snapshot(tmp_path)
    tables = read_futures_snapshot(snapshot).tables
    p = plan(tables, AFTER, strategy_id="nq", range_minutes=30, cash=100_000,
             margin=(22_000, 18_000), seed=5, root="SYN_NQ", skip_missing=True)  # fmt: skip
    assert p.parameters["missing_sessions"] == hole.isoformat()
    spec = p.spec

    def case_window(t, first, last):  # type: ignore[no-untyped-def]
        from pipeline.futures_trial import opening_range_window

        return opening_range_window(t, spec, start=first, end=last)

    result = run_trial(
        dbs.app, workspace_id=f"ws-{uuid4()}", strategy_id="nq", algorithm=ALGORITHM,
        snapshot_dir=snapshot, parameters=p.parameters, seed=p.seed, pipeline_version="test",
        work=tmp_path / "w", clock=lambda: datetime.now(UTC), thresholds=load_thresholds(2),
        mode=Mode.DIAGNOSTIC, gates=futures_gates(spec, p.parameters), applies=spec.applies,
        spec_hash=spec_hash(spec), grid=p.grid[::10], market=Market.FUTURES, lookahead=True,
        neighbours=p.neighbours, permutations=3, holdout=AFTER,
        known_answers=KnownAnswerSetup(load_known_answers(KNOWN_ANSWERS), case_window),
    )  # fmt: skip
    errors = {g.gate: g.details for g in result.verdict.results if g.result is Outcome.ERROR}
    assert errors == {}, errors
    gates = [g.gate for g in result.verdict.results]
    assert gates == ["00", "01", "02", "03", "04", "05", "06", "07", "08"]
    fill_days = {pd.Timestamp(f.time_utc).tz_convert("America/New_York").date()
                 for f in result.output.fills}  # fmt: skip
    assert hole not in fill_days and len(fill_days) > 50
