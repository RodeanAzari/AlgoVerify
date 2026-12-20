"""Reconciling a deployment (decision 0055, A4 step 3), through the ledger and LEAN.

Why it matters: reconciliation is how the owner learns whether paper or live trading
did what the backtest says the strategy does. It must be on the ledger before it reruns
anything, refuse a deployment whose code or parameters changed since it ran (a rerun
of other code proves nothing), and, with LEAN itself, pair a faithful deployment's
every fill with the rerun's.

The deployment is the runner with the fake broker on synthetic data across the March
2024 roll. LEAN knows NQ, not SYN_NQ, so the record is renamed to NQ before the rerun;
nothing else in it changes. The deployment is recorded as trading NQ to match.
"""

from collections import deque
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from engine.futures_reference import simulate
from engine.runner import Fill, RunOutput
from live.config import load_live_config
from live.ledger import Deployment, deployment_on_record, record_started
from live.reconcile import RefusedError, reconcile
from live.record import FILE
from live.run import ALGORITHM, Plan, deploy
from pipeline.futures_trial import opening_range_spec
from pipeline.gates.futures import roll_rule
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import roll_schedule
from tests.integration.conftest import Databases
from tests.live.test_runner import (
    MARKET,
    Clock,
    FakeBroker,
    at,
    five_second_bars,
    strategy,
    synthetic_tables,
)

FIRST, LAST = date(2024, 3, 4), date(2024, 3, 6)  # the roll to June is on 5 March
NQ = opening_range_spec("NQ")


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


@pytest.fixture(scope="module")
def tables() -> FuturesTables:
    return synthetic_tables()


def _deployed(
    dbs: Databases, tmp_path: Path, tables: FuturesTables, ws: str | None = None
) -> tuple[str, Path, str, int]:
    """A finished deployment, its record renamed to NQ. Returns the workspace (a new one
    unless given), the deployments' folder, the deployment id and its number of fills."""
    ws, root = ws or f"ws-{uuid4()}", tmp_path / "live"
    clock = Clock(at(FIRST, 8, 59))
    broker = FakeBroker(clock, deque(five_second_bars(tables, FIRST, LAST)), tables,
                        horizon=at(LAST, 23, 0) + timedelta(days=2))  # fmt: skip
    plan = Plan("orb", opening_range_spec(), load_live_config(1), account_is_paper=True)
    outcome = deploy(dbs.app, ws, plan, broker=broker, strategy=strategy(tables, FIRST, LAST),
                     market=replace(MARKET, root="NQ"), root=root, clock=clock,
                     alert=lambda _: None)  # fmt: skip
    assert outcome.error is None and outcome.fills >= 4
    [deployment_id] = [p.name for p in root.iterdir()]
    record = root / deployment_id / FILE
    record.write_text(record.read_text().replace('"SYN_NQ"', '"NQ"'))
    return ws, root, deployment_id, outcome.fills


def _reference_rerun(seen: list[list[EventKind]], dbs: Databases, ws: str):  # type: ignore[no-untyped-def]
    """The reference in LEAN's place; it notes what the ledger held when it was called."""

    def rerun(
        t: FuturesTables, parameters: dict[str, str], algorithm: Path, work: Path
    ) -> RunOutput:
        assert algorithm == ALGORITHM
        with dbs.app.begin() as conn:
            set_workspace(conn, ws)
            seen.append([r.kind for r in load_chain(conn, ws)])
        schedule = roll_schedule(t, "NQ", roll_rule(NQ))
        start, end = date.fromisoformat(parameters["start"]), date.fromisoformat(parameters["end"])
        fills, _ = simulate(t, "NQ", schedule, start=start, end=end, slippage_ticks=1,
                            commission=Decimal("2.25"))  # fmt: skip
        symbols = {202403: "NQ15H24", 202406: "NQ21M24"}  # as LEAN names them
        return RunOutput([Fill(i, symbols[f.month],
                               f.time_utc.isoformat(), Decimal(f.quantity), f.price)
                          for i, f in enumerate(fills)], [], "")  # fmt: skip

    return rerun


def _clock() -> datetime:
    return datetime.now(UTC)


def test_the_rerun_is_on_the_ledger_before_it_starts(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    ws, root, deployment_id, fills = _deployed(dbs, tmp_path, tables)
    seen: list[list[EventKind]] = []
    result, report = reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root,
                               rerun=_reference_rerun(seen, dbs, ws), clock=_clock)  # fmt: skip
    assert seen == [[EventKind.DEPLOYMENT_STARTED, EventKind.DEPLOYMENT_STOPPED,
                     EventKind.RECONCILIATION_RUN]]  # fmt: skip
    assert result.sessions == (FIRST, date(2024, 3, 5), LAST)
    assert (len(result.matched), result.unexplained) == (fills, 0)
    assert report.is_file() and report.parent.parent.name == "reconciliation"
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        [row] = conn.execute(text("SELECT l.run_id, l.code_hash, e.payload FROM ledger l JOIN "
                                  "live_events e USING (workspace_id, seq) WHERE l.kind = "
                                  "'reconciliation_run'")).all()  # fmt: skip
    on_record = deployment_on_record(dbs.app, ws, deployment_id)
    assert (row.run_id, row.code_hash) == (deployment_id, on_record.code_hash)
    assert row.payload["sessions"] == ["2024-03-04", "2024-03-05", "2024-03-06"]
    assert row.payload["not_rerun"] == []
    assert len(row.payload["record_sha256"]) == 64


def _count_reconciliations(dbs: Databases, ws: str) -> int:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return sum(r.kind == EventKind.RECONCILIATION_RUN for r in load_chain(conn, ws))


def test_changed_code_or_parameters_are_refused_before_anything_is_written(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    ws, root, deployment_id, _ = _deployed(dbs, tmp_path, tables)
    changed = tmp_path / "changed"
    changed.mkdir()
    (changed / "main.py").write_text((ALGORITHM / "main.py").read_text() + "\n# changed\n")
    seen: list[list[EventKind]] = []
    with pytest.raises(RefusedError, match="algorithm has changed"):
        reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root, algorithm=changed,
                  rerun=_reference_rerun(seen, dbs, ws), clock=_clock)  # fmt: skip
    other = NQ.model_copy(
        update={
            "parameters": {
                "range_minutes": NQ.parameters["range_minutes"].model_copy(update={"value": 31})
            }
        }
    )
    with pytest.raises(RefusedError, match="parameters differ"):
        reconcile(dbs.app, ws, deployment_id, spec=other, root=root,
                  rerun=_reference_rerun(seen, dbs, ws), clock=_clock)  # fmt: skip
    # A deployment is reconciled only as the market it traded: NQ is not rerun as MNQ.
    with pytest.raises(RefusedError, match="traded 'NQ', not MNQ"):
        reconcile(dbs.app, ws, deployment_id, spec=opening_range_spec("MNQ"), root=root,
                  rerun=_reference_rerun(seen, dbs, ws), clock=_clock)  # fmt: skip
    assert seen == [] and _count_reconciliations(dbs, ws) == 0


def test_a_deployment_not_stopped_or_unknown_is_refused(dbs: Databases, tmp_path: Path) -> None:
    ws = f"ws-{uuid4()}"
    with pytest.raises(LookupError):
        reconcile(dbs.app, ws, "nope", spec=NQ, root=tmp_path, clock=_clock)
    from live.run import live_code_hash
    from pipeline.ledger.canonical import payload_hash
    from pipeline.runs import hash_code

    d = Deployment(deployment_id="d-running", strategy_id="orb", broker="ibkr-paper",
                   code_hash=hash_code(ALGORITHM), guard_hash="g",
                   parameters_hash=payload_hash({"range_minutes": "30"}),
                   config=load_live_config(1), engine_version="e",
                   live_code_hash=live_code_hash(), root="NQ")  # fmt: skip
    record_started(dbs.app, ws, d, _clock)
    with pytest.raises(RefusedError, match="has not stopped"):
        reconcile(dbs.app, ws, "d-running", spec=NQ, root=tmp_path, clock=_clock)
    assert _count_reconciliations(dbs, ws) == 0


@pytest.mark.lean
def test_lean_pairs_every_fill_of_a_faithful_deployment(
    dbs: Databases, tmp_path: Path, tables: FuturesTables
) -> None:
    ws, root, deployment_id, fills = _deployed(dbs, tmp_path, tables)
    result, _ = reconcile(dbs.app, ws, deployment_id, spec=NQ, root=root, clock=_clock)
    assert (len(result.matched), result.missed, result.extra, result.unexplained) == (
        fills, (), (), 0)  # fmt: skip
    assert {m.rerun.month for m in result.matched} == {202403, 202406}
    assert {m.ticks for m in result.matched} == {Decimal(-1)}  # LEAN's 1 tick of slippage


def test_the_command_refuses_an_unknown_deployment_with_code_2(
    dbs: Databases, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from live.reconcile import main

    monkeypatch.setattr("pipeline.futures_trial.local_engines", lambda name: (dbs.app, dbs.app))
    code = main(["--database", "unused", "--workspace", f"ws-{uuid4()}", "--deployment", "nope"])
    assert code == 2
    assert capsys.readouterr().err.startswith("REFUSED: no deployment nope")
