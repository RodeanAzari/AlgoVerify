"""The local viewer's API shows what the ledger recorded, and nothing else (docs/12,
"Results viewer"; decision 0039).

Why each test matters:
- The trial count and gate 06's bar are on every page (docs/12, "Research mode"), so they
  must equal what the pipeline computes, checked here with the pipeline's own functions.
- The sweep page must show the surface the sweep reported, best cell and suggestion
  included, recomputed from what was stored, never a different or partial surface.
- A run's result is shown only if it hashes to the ledger's record; an altered or missing
  result is reported, not shown.
- Another workspace's strategies, runs and sweeps are not found (CLAUDE.md rule 10), and
  the API only reads.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api.app import HOST, create_app
from api.reads import PORTFOLIO_SEED, Reader, output_from_result
from pipeline.futures_trial import opening_range_spec
from pipeline.gates.runner import Gate, Measurement, Mode
from pipeline.ledger.canonical import JSONValue
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import next_trial_number, set_workspace
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore, output_key
from pipeline.portfolio import Member, portfolio
from pipeline.research import annualised, gate_06_bar, gate_06_mark, max_drawdown
from pipeline.runs import (
    ExplorationResult,
    GateInputs,
    Market,
    TrialResult,
    result_payload,
    run_exploration,
    run_trial,
    sharpes_by_trial,
    trial_sharpe,
)
from pipeline.sweep import (
    NORMAL_KURTOSIS,
    NORMAL_SKEWNESS,
    SweepResult,
    choose_setting,
    plan_sweep,
    run_planned_sweep,
)
from tests.integration.conftest import Databases, Storage, new_bucket
from tests.integration.test_research import (
    CASH,
    DATA_END,
    DATA_START,
    END,
    HOLDOUT,
    THRESHOLDS,
    _Backtest,
    _chain,
    _clock,
    _closes,
    _params,
    _rising,
)
from tests.integration.test_sweep import _SweepBacktest, _two_parameter_spec


@dataclass(frozen=True)
class Seeded:
    ws: str
    outputs: OutputStore
    research: ExplorationResult
    sweep: SweepResult
    gated: TrialResult
    unkept: ExplorationResult
    client: TestClient


@pytest.fixture(scope="module")
def seeded(dbs: Databases, storage: Storage, tmp_path_factory: pytest.TempPathFactory) -> Seeded:
    """One workspace: a research run, a three-cell sweep with a failing cell, the owner's
    pick sent through a gate it fails, a research run whose result was not kept, and a
    second strategy."""
    root = tmp_path_factory.mktemp("viewer")
    snapshot_dir = root / "s"
    build_futures_snapshot(snapshot_dir, seed=1, start=DATA_START, end=DATA_END)
    algorithm = root / "algo"
    algorithm.mkdir()
    (algorithm / "main.py").write_text("# stand-in; the engine is replaced in these tests\n")
    ws = f"ws-{uuid4()}"
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    closes = _closes(snapshot_dir)

    def explore(
        strategy: str, params: dict[str, str], keep: OutputStore | None
    ) -> ExplorationResult:
        return run_exploration(
            dbs.app, workspace_id=ws, strategy_id=strategy, algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=params, seed=0, pipeline_version="test",
            work=root / uuid4().hex, clock=_clock(), thresholds=THRESHOLDS, holdout=HOLDOUT,
            backtest=_Backtest(closes, _rising), outputs=keep,
        )  # fmt: skip

    research = explore("nq", _params(snapshot_dir), outputs)
    plan = plan_sweep(
        dbs.app, workspace_id=ws, strategy_id="nq", spec=opening_range_spec(),
        base_parameters=_params(snapshot_dir, END), values={"range_minutes": 5},
        snapshot_dir=snapshot_dir, thresholds=THRESHOLDS,
    )  # fmt: skip
    sweep = run_planned_sweep(
        dbs.app, plan, algorithm=algorithm, snapshot_dir=snapshot_dir, seed=0,
        pipeline_version="test", work=root / "sweep", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT, backtest=_SweepBacktest(closes, {"23": ValueError("cell")}),
        outputs=outputs,
    )  # fmt: skip
    assert sweep.surface.suggested is not None
    chosen = choose_setting(dbs.app, sweep, sweep.surface.suggested, _clock())

    def gates(_inputs: GateInputs) -> list[Gate]:
        return [Gate("06", lambda: Measurement("deflated_sharpe", Decimal("0.5"), DETAILS))]

    gated = run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=chosen, seed=0, pipeline_version="test",
        work=root / uuid4().hex, clock=_clock(), thresholds=THRESHOLDS, mode=Mode.STANDARD,
        gates=gates, applies=lambda _g: True, backtest=_SweepBacktest(closes),
        market=Market.FUTURES, outputs=outputs,
        holdout=HOLDOUT,
    )  # fmt: skip
    unkept = explore("nq", _params(snapshot_dir, range_minutes="17"), None)
    explore("other", _params(snapshot_dir), outputs)
    client = TestClient(create_app(Reader(dbs.app, outputs, ws, THRESHOLDS)))
    return Seeded(ws, outputs, research, sweep, gated, unkept, client)


def _expected_bar(
    dbs: Databases, ws: str, strategy: str, n_returns: int
) -> tuple[int, float | None]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        trials = next_trial_number(conn, ws, strategy) - 1
        sharpes = list(sharpes_by_trial(conn, ws, strategy).values())
    bar = gate_06_bar(sharpes, trials + 1, n_returns, NORMAL_SKEWNESS, NORMAL_KURTOSIS,
                      gate_06_mark(THRESHOLDS))  # fmt: skip
    return trials, annualised(bar.sharpe)


DETAILS: dict[str, JSONValue] = {
    "n_trials": 2, "sharpe": "-0.04", "permutation_test": {"p_value": "0.25", "at_or_above": 25},
    "years": [{"year": 2024, "pnl": "-759.0"}], "trials_assumed_independent": True,
}  # fmt: skip


def test_strategies_show_the_trial_count_the_bar_and_the_latest_verdict(
    dbs: Databases, seeded: Seeded
) -> None:
    body = seeded.client.get("/api/strategies").json()
    assert sorted(s["strategy_id"] for s in body) == ["nq", "other"]
    nq = next(s for s in body if s["strategy_id"] == "nq")
    n_returns = trial_sharpe(seeded.research.output)[1]
    trials, bar = _expected_bar(dbs, seeded.ws, "nq", n_returns)
    # The research run, five cells, the gated pick and the run whose result was not kept.
    assert nq["trials"] == trials == 8
    assert nq["bar"] == {"n_trials": 9, "sharpe": bar, "mark": "0.95", "n_returns": n_returns,
                         "assumption": "normal returns"}  # fmt: skip
    assert nq["runs"] == 8 and nq["sweeps"] == 1 and nq["synthetic"] is True
    latest = nq["latest_gated"]
    assert (latest["trial_number"], latest["ending"]["first_failed"]) == (7, "06")
    assert [(g["gate"], g["result"]) for g in latest["gates"]] == [("06", "fail")]
    with dbs.app.begin() as conn:
        set_workspace(conn, seeded.ws)
        by_trial = sharpes_by_trial(conn, seeded.ws, "nq")
    best_trial = max(by_trial, key=lambda n: by_trial[n])
    assert (nq["best_trial"], nq["best_sharpe"]) == (best_trial, annualised(by_trial[best_trial]))


def test_the_ledger_page_lists_every_trial_with_its_ending_and_record(
    dbs: Databases, seeded: Seeded
) -> None:
    body = seeded.client.get("/api/strategies/nq").json()
    rows = body["trials"]
    assert [r["trial_number"] for r in rows] == [8, 7, 6, 5, 4, 3, 2, 1]  # newest first
    closing = {r.run_id: r.hash for r in _chain(dbs, seeded.ws)
               if r.strategy_id == "nq"
               and r.kind in (EventKind.RUN_FINISHED, EventKind.RUN_CANCELLED)}  # fmt: skip
    assert {r["run_id"]: r["closing_hash"] for r in rows} == closing
    by_number = {r["trial_number"]: r for r in rows}
    assert by_number[1]["changes"] == []
    picked = seeded.gated.record.parameters["range_minutes"]  # the trial before it
    assert by_number[8]["changes"] == [{"name": "range_minutes", "before": picked, "after": "17"}]
    assert by_number[3]["ending"]["status"] == "error"  # the cell at 23 failed
    assert by_number[3]["ending"]["error"] == "ValueError"
    assert by_number[7]["ending"]["first_failed"] == "06"
    assert by_number[7]["mode"] == "standard" and by_number[1]["mode"] == "research"
    assert {by_number[n]["sweep_id"] for n in range(2, 7)} == {seeded.sweep.sweep_id}
    # Gate 06's bar at trial 4: N = 4, V over trials 1 to 4 (3 has none), normal returns.
    with dbs.app.begin() as conn:
        set_workspace(conn, seeded.ws)
        by_trial = sharpes_by_trial(conn, seeded.ws, "nq")
    n_returns = trial_sharpe(seeded.research.output)[1]
    want = gate_06_bar([v for k, v in by_trial.items() if k <= 4], 4, n_returns,
                       NORMAL_SKEWNESS, NORMAL_KURTOSIS, gate_06_mark(THRESHOLDS))  # fmt: skip
    assert by_number[4]["needed"] == annualised(want.sharpe)
    assert by_number[3]["needed"] is None and by_number[3]["sharpe"] is None
    assert [b["n_trials"] for b in body["bars"]] == sorted(by_trial)


def test_a_run_shows_its_kept_result_and_statistics(seeded: Seeded) -> None:
    run = seeded.research
    body = seeded.client.get(f"/api/runs/{run.record.run_id}").json()
    assert body["result"] == "kept" and body["trial_number"] == 1
    equity = run.output.equity
    assert body["equity"] == [[t, str(v)] for t, v in equity]
    values = [v for _, v in equity]
    stats = body["stats"]
    assert stats["net_pnl"] == str(values[-1] - CASH)
    assert stats["max_drawdown"] == str(max_drawdown(values, Decimal(CASH)))
    assert stats["sharpe"] == annualised(trial_sharpe(run.output)[0])
    assert body["drawdown"][0] == [equity[0][0], "0"]
    assert all(Decimal(d) <= 0 for _, d in body["drawdown"])
    assert body["gates"] == [] and body["synthetic"] is True


def test_a_gated_run_shows_its_gates(seeded: Seeded) -> None:
    body = seeded.client.get(f"/api/runs/{seeded.gated.record.run_id}").json()
    assert body["ending"]["first_failed"] == "06"
    [gate] = body["gates"]
    assert (gate["gate"], gate["result"], gate["value"], gate["op"]) == ("06", "fail", "0.5", ">=")
    # The page explains the gate from what it recorded, so it must arrive whole (0067).
    assert gate["details"] == DETAILS
    assert body["equity"] == [[t, str(v)] for t, v in seeded.gated.output.equity]


def test_a_missing_failed_or_altered_result_is_reported_not_shown(seeded: Seeded) -> None:
    unkept = seeded.client.get(f"/api/runs/{seeded.unkept.record.run_id}").json()
    assert unkept["result"].endswith("result not stored") and unkept["stats"] is None
    failed = next(c for c in seeded.sweep.runs if c.result is None)
    body = seeded.client.get(f"/api/runs/{failed.record.run_id}").json()
    assert body["result"] == "none: the run ended error" and body["equity"] == []

    victim = seeded.sweep.runs[0]
    assert victim.result is not None
    altered = result_payload(victim.result.output)
    altered["equity"] = altered["equity"][:-1]  # type: ignore[index]
    seeded.outputs._client.put_object(
        Bucket=seeded.outputs._bucket,
        Key=output_key(seeded.ws, victim.record.run_id, victim.result.result_hash),
        Body=repr(altered).encode(),
    )
    try:
        body = seeded.client.get(f"/api/runs/{victim.record.run_id}").json()
        assert body["result"].endswith("does not match the ledger")
        assert body["stats"] is None and body["equity"] == []
    finally:
        seeded.outputs.put(seeded.ws, victim.record.run_id, result_payload(victim.result.output))


def test_the_sweep_page_shows_the_surface_the_sweep_reported(seeded: Seeded) -> None:
    s = seeded.sweep.surface
    body = seeded.client.get(f"/api/sweeps/{seeded.sweep.sweep_id}").json()
    assert body["axes"] == seeded.sweep.plan.axes
    assert (body["best"], body["suggested"]) == (list(s.best), s.suggested)
    assert body["suggested"] not in body["best"]
    for got, want in zip(body["cells"], s.cells, strict=True):
        assert got["index"] == list(want.index)
        assert got["run_id"] == want.record.run_id
        assert got["sharpe"] == annualised(want.sharpe)
        assert got["neighbour_mean"] == annualised(want.neighbour_mean)
        assert got["worst_neighbour"] == annualised(want.worst_neighbour)
        assert got["net_pnl"] == (None if want.net_pnl is None else str(want.net_pnl))
    assert body["spread"] == annualised(s.spread)
    assert (body["completed"], body["profitable"]) == (s.completed, s.profitable)
    assert body["shown"] == seeded.sweep.plan.shown()
    assert body["trials_before"] == 1
    [choice] = body["choices"]
    assert choice["run_id"] == s.cells[s.suggested or 0].record.run_id and choice["suggested"]
    listed = seeded.client.get("/api/strategies/nq/sweeps").json()
    assert [x["sweep_id"] for x in listed] == [seeded.sweep.sweep_id]


def test_the_sweep_page_shows_the_bar_now(dbs: Databases, seeded: Seeded) -> None:
    body = seeded.client.get(f"/api/sweeps/{seeded.sweep.sweep_id}").json()
    n_returns = seeded.sweep.plan.n_returns
    trials, bar = _expected_bar(dbs, seeded.ws, "nq", n_returns)
    assert body["bar_now"]["n_trials"] == trials + 1 and body["bar_now"]["sharpe"] == bar


def test_the_bar_shown_before_the_sweep_is_annualised_like_the_bar_now(seeded: Seeded) -> None:
    # The sweep records per-session Sharpes; the page must not set them beside the
    # annualised bar_now unconverted (they differ by sqrt(252)).
    body = seeded.client.get(f"/api/sweeps/{seeded.sweep.sweep_id}").json()
    plan = seeded.sweep.plan
    for key, want in (("bar_before", plan.bar_before), ("bar_after", plan.bar_after)):
        assert body[key]["n_trials"] == want.n_trials
        assert body[key]["sharpe"] == pytest.approx(annualised(want.sharpe), rel=1e-12)
        assert body[key]["mark"] == str(want.mark)
    assert body["bar_before"]["n_trials"] == body["trials_before"] + 1
    assert body["bar_after"]["n_trials"] == body["trials_before"] + len(body["cells"]) + 1


def test_the_chain_check(dbs: Databases, seeded: Seeded) -> None:
    body = seeded.client.get("/api/chain").json()
    chain = _chain(dbs, seeded.ws)
    assert body == {"ok": True, "records": len(chain), "head_seq": chain[-1].seq,
                    "head_hash": chain[-1].hash, "first_bad_seq": None, "reason": None}  # fmt: skip


def test_another_workspace_finds_nothing(dbs: Databases, seeded: Seeded) -> None:
    stranger = TestClient(create_app(Reader(dbs.app, seeded.outputs, f"ws-{uuid4()}", THRESHOLDS)))
    assert stranger.get("/api/strategies").json() == []
    assert stranger.get("/api/strategies/nq/sweeps").json() == []
    assert stranger.get("/api/chain").json()["records"] == 0
    for path in (f"/api/runs/{seeded.research.record.run_id}",
                 f"/api/sweeps/{seeded.sweep.sweep_id}", "/api/strategies/nq"):  # fmt: skip
        response = stranger.get(path)
        assert (response.status_code, response.json()) == (404, {"detail": "not found"})


def test_the_api_only_reads_and_refuses_odd_ids(seeded: Seeded) -> None:
    c = seeded.client
    assert c.get("/api/runs/no-such-run").status_code == 404
    assert c.get(f"/api/runs/{'x' * 129}").status_code == 422
    assert c.get("/api/runs/a b").status_code == 422
    assert c.get("/api/runs/a%2Fb").status_code == 404  # never reaches a query
    for method in ("post", "put", "patch", "delete"):
        assert getattr(c, method)(f"/api/runs/{seeded.research.record.run_id}").status_code == 405
    response = c.get("/api/strategies")
    assert response.headers["cache-control"] == "no-store"
    assert c.get("/docs").status_code == 404  # no interactive console
    assert HOST == "127.0.0.1"  # docs/12: the viewer binds to localhost only


def test_a_two_parameter_sweep_keeps_its_grid_order(
    dbs: Databases, storage: Storage, tmp_path: Path
) -> None:
    # jsonb returns keys shortest first (stop_ticks before range_minutes); the grid is in
    # name order, so a page that trusted the stored key order would transpose the grid.
    snapshot_dir = tmp_path / "s"
    build_futures_snapshot(snapshot_dir, seed=1, start=DATA_START, end=DATA_END)
    algorithm = tmp_path / "algo"
    algorithm.mkdir()
    (algorithm / "main.py").write_text("# stand-in\n")
    ws = f"ws-{uuid4()}"
    plan = plan_sweep(
        dbs.app, workspace_id=ws, strategy_id="nq", spec=_two_parameter_spec(),
        base_parameters=_params(snapshot_dir, END, stop_ticks="8"),
        values={"range_minutes": 3, "stop_ticks": 2}, snapshot_dir=snapshot_dir,
        thresholds=THRESHOLDS,
    )  # fmt: skip
    result = run_planned_sweep(
        dbs.app, plan, algorithm=algorithm, snapshot_dir=snapshot_dir, seed=0,
        pipeline_version="test", work=tmp_path / "w", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT, backtest=_SweepBacktest(_closes(snapshot_dir)),
    )  # fmt: skip
    outputs = OutputStore(storage.client, new_bucket(storage.client, lock_mode=None))
    client = TestClient(create_app(Reader(dbs.app, outputs, ws, THRESHOLDS)))
    body = client.get(f"/api/sweeps/{result.sweep_id}").json()
    assert list(body["axes"]) == ["range_minutes", "stop_ticks"]
    assert [c["index"] for c in body["cells"]] == [[0, 0], [0, 1], [1, 0], [1, 1], [2, 0], [2, 1]]
    assert [c["values"] for c in body["cells"]] == [
        {"range_minutes": r, "stop_ticks": s} for r in ("10", "35", "60") for s in ("4", "16")
    ]
    s = result.surface
    assert (body["best"], body["suggested"]) == (list(s.best), s.suggested)
    assert [c["neighbour_mean"] for c in body["cells"]] == [
        annualised(c.neighbour_mean) for c in s.cells
    ]
    assert all(c["net_pnl"] is None for c in body["cells"])  # results not kept: no P&L shown


def _member(seeded: Seeded, run_id: str, name: str, weight: str) -> Member:
    with_result = seeded.client.get(f"/api/runs/{run_id}").json()
    equity = [(int(t), Decimal(v)) for t, v in with_result["equity"]]
    result_hash = with_result["ending"]["result_hash"]
    output = output_from_result(seeded.outputs.get(seeded.ws, run_id, result_hash))
    params = with_result["parameters"]
    return Member(name, Decimal(weight), Decimal(params["cash"]), equity, output.fills,
                  Decimal(params["margin_initial"]))  # fmt: skip


def test_the_portfolio_shows_what_the_pipeline_computes_from_kept_results(
    seeded: Seeded,
) -> None:
    # Decision 0048: by default, each strategy's latest trial with a kept result.
    other = next(s for s in seeded.client.get("/api/strategies").json()
                 if s["strategy_id"] == "other")  # fmt: skip
    other_run = seeded.client.get("/api/strategies/other").json()["trials"][0]["run_id"]
    body = seeded.client.get("/api/portfolio").json()
    gated = seeded.gated.record.run_id  # the unkept research run after it is skipped
    assert [(m["strategy_id"], m["run_id"]) for m in body["members"]] == [
        ("nq", gated),
        ("other", other_run),
    ]
    assert [m["status"] for m in body["members"]] == ["failed 06", "research"]
    assert [m["weight"] for m in body["members"]] == [0.5, 0.5]
    assert [m["trials"] for m in body["members"]][1] == other["trials"]
    assert body["synthetic"] is True
    expected = portfolio(
        [_member(seeded, gated, "nq", "1"), _member(seeded, other_run, "other", "1")],
        np.random.default_rng(PORTFOLIO_SEED), body["paths"],
    )  # fmt: skip
    assert body["dates"] == [d.isoformat() for d in expected.dates]
    assert body["equity"] == pytest.approx(expected.equity)
    assert body["combined"]["sharpe"] == pytest.approx(expected.combined.sharpe)
    assert body["combined"]["max_drawdown"] == pytest.approx(expected.combined.max_drawdown)
    assert body["combined"]["peak_margin"] == pytest.approx(expected.combined.peak_margin)
    assert body["drawdown_range"] == pytest.approx(list(expected.drawdown_range))
    assert body["correlation"][0][1] == pytest.approx(expected.correlation[0][1])
    assert body["paths"] == 10_000


def test_stated_weights_are_shares_of_the_capital(seeded: Seeded) -> None:
    research = seeded.research.record.run_id
    other_run = seeded.client.get("/api/strategies/other").json()["trials"][0]["run_id"]
    body = seeded.client.get(
        f"/api/portfolio?member={research}&weight=3&member={other_run}&weight=1"
    ).json()
    assert [m["weight"] for m in body["members"]] == [0.75, 0.25]
    assert [m["status"] for m in body["members"]] == ["research", "research"]
    (addition,) = [a for a in body["additions"] if a["strategy_id"] == "other"]
    alone = seeded.client.get(f"/api/portfolio?member={research}").json()["combined"]
    assert addition["without"] == pytest.approx(alone)
    assert addition["with_it"] == body["combined"]


def test_a_portfolio_that_cannot_be_built_is_refused_with_its_reason(
    dbs: Databases, seeded: Seeded
) -> None:
    c = seeded.client
    research = seeded.research.record.run_id
    failed_cell = seeded.sweep.runs[1].record.run_id  # cell "23" raised
    cases = {
        f"member={seeded.unkept.record.run_id}": "result not stored",
        f"member={failed_cell}": "did not complete",
        f"member={research}&weight=0": "above zero",
        f"member={research}&weight=-1": "bad member or weight",
        f"member={research}&weight=1e3": "bad member or weight",
        f"member={research}&weight=1&weight=2": "one weight per member",
        f"member={research}&member={research}": "distinct",
        "member=a%20b": "bad member or weight",
    }
    for query, reason in cases.items():
        response = c.get(f"/api/portfolio?{query}")
        assert response.status_code == 422, query
        assert reason in str(response.json()["detail"]), query
    too_many = "&".join(f"member={research}" for _ in range(21))
    assert c.get(f"/api/portfolio?{too_many}").status_code == 422
    assert c.get("/api/portfolio?member=no-such-run").status_code == 404
    stranger = TestClient(create_app(Reader(dbs.app, seeded.outputs, f"ws-{uuid4()}", THRESHOLDS)))
    assert stranger.get(f"/api/portfolio?member={research}").status_code == 404
    response = stranger.get("/api/portfolio")
    assert (response.status_code, response.json()["detail"]) == (
        422,
        "no completed runs to combine",
    )
