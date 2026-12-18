"""A futures trial is logged like any other: the A1 exit test (docs/12-owner-first.md).

Why it matters: "every run logged" holds for futures too (CLAUDE.md rule 1). A futures
trial must record the futures snapshot's id and the parameters that rebuild its LEAN
data (root, LEAN ticker, margins), mount the data where LEAN looks for CME futures, and
reduce equity to one close per CME session. Bad inputs are refused before anything is
recorded, since nothing ran. The LEAN-marked test runs the whole A1 command flow: LEAN
must match the independent reference and the ledger chain must verify.
"""

import hashlib
import itertools
import math
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from engine.lean_futures import LEAN_FUTURES, write_lean_futures
from engine.runner import FUTURES_CME_MOUNT, EngineError, RunOutput
from pipeline.futures_trial import (
    opening_range_parameters,
    opening_range_spec,
    opening_range_window,
    run_sample,
)
from pipeline.gates.futures import roll_rule
from pipeline.gates.known_answers import KnownAnswerSetup, case_tables, load_known_answers
from pipeline.gates.neighbours import neighbour_parameters
from pipeline.gates.runner import Gate, Mode, Outcome
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.permute import permute_futures
from pipeline.marketdata.rolls import SessionsBeforeLastTrade, VolumeCrossover
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.runs import (
    PERMUTATION_STREAM,
    GateInputs,
    LookaheadRun,
    Market,
    TrialResult,
    load_run,
    robustness_payload,
    run_trial,
)
from pipeline.spec.schema import Spec
from tests.integration.conftest import Databases

START, END = date(2024, 2, 13), date(2024, 3, 21)
PEEK = Path(__file__).resolve().parents[2] / "engine/algorithms/nq_opening_range_peek"
GRID_EVERY = 10  # 5 of gate 05's 50 configurations: about 40 s of LEAN each
PERMUTATIONS = 2  # of gate 06's 100, for the same reason
# A holdout starting after the snapshot's data: nothing is cut (decision 0043).
AFTER_DATA = HoldoutWindows(version=1, note="test", starts={"SYN_NQ": date(2024, 3, 25)})


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=date(2024, 2, 12), end=date(2024, 3, 22))
    return root


@pytest.fixture(scope="module")
def algorithm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("algo")
    (root / "main.py").write_text("# stand-in; the engine is replaced in these tests\n")
    return root


@pytest.fixture
def ws() -> str:
    return f"ws-{uuid4()}"


def _clock() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: datetime(2026, 12, 1, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))


def _params(snapshot_dir: Path) -> dict[str, str]:
    tables = read_futures_snapshot(snapshot_dir).tables
    spec = opening_range_spec()
    return opening_range_parameters(tables, spec, start=START, end=END, cash=1_000_000,
                                    margin=(20_000, 18_000), lean_future="NQ")  # fmt: skip


def _digest(folder: Path) -> str:
    """One hash of every file's path and bytes under ``folder``."""
    h = hashlib.sha256()
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(folder)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


class _Backtest:
    """Stands in for LEAN: samples at 16:59 New York and at midnight, as LEAN does."""

    def __init__(self, sessions: list[datetime], fail_on_call: int | None = None) -> None:
        self.sessions = sessions
        self.calls: list[tuple[Path, str]] = []
        self.params: list[dict[str, str]] = []
        self.digests: list[str] = []
        self.fail_on_call = fail_on_call

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        self.calls.append((lean_data, data_mount))
        self.params.append(dict(parameters))
        self.digests.append(_digest(lean_data))
        if len(self.calls) == self.fail_on_call:
            raise EngineError("LEAN exited with code 1")
        samples = []
        for k, close in enumerate(self.sessions):
            samples.append((int((close - timedelta(minutes=1)).timestamp()), Decimal(100 + k)))
            samples.append((int((close + timedelta(hours=7)).timestamp()), Decimal(100 + k)))
        return RunOutput([], samples, "")


def _read_all(inputs: GateInputs) -> list[Gate]:
    """A stand-in gate builder that makes every set of extra runs as the gates are built,
    as a diagnostic run reaching gate 08 would (decision 0041). A failed run then fails
    the trial; gates that read lazily are tested in test_lazy_runs.py."""
    for runs in (inputs.lookahead, inputs.neighbours, inputs.grid, inputs.permutations):
        len(runs)
    return []


def _run(dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, work: Path,
         backtest: _Backtest, params: dict[str, str],
         grid: tuple[dict[str, str], ...] = (), lookahead: bool = False,
         neighbours: tuple[dict[str, str], ...] = (), permutations: int = 0, seed: int = 0,
         gates: Callable[[GateInputs], list[Gate]] = _read_all,
         holdout: HoldoutWindows | None = None) -> TrialResult:  # fmt: skip
    return run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=seed, pipeline_version="test",
        work=work / uuid4().hex, clock=_clock(), thresholds=load_thresholds(2),
        mode=Mode.STANDARD, gates=gates, applies=lambda _g: True,
        backtest=backtest, market=Market.FUTURES, grid=grid, lookahead=lookahead,
        neighbours=neighbours, permutations=permutations, holdout=holdout or AFTER_DATA,
    )  # fmt: skip


def _window_closes(snapshot_dir: Path) -> list[datetime]:
    s = read_futures_snapshot(snapshot_dir).tables.sessions
    return [c.to_pydatetime() for c in s["close"]]


def test_futures_trial_is_recorded_and_mounted_as_cme_futures(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes = _window_closes(snapshot_dir)
    bt = _Backtest(closes)
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir))

    lean_data, mount = bt.calls[0]
    assert mount == FUTURES_CME_MOUNT
    assert (lean_data / "minute/nq").is_dir() and (lean_data / "margins/NQ.csv").is_file()
    snapshot_id = read_futures_snapshot(snapshot_dir).snapshot_id
    assert result.record.data_snapshot_id == snapshot_id
    # One close per CME session, stamped at the session's close; midnights dropped.
    assert [t for t, _ in result.output.equity] == [int(c.timestamp()) for c in closes]
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        kinds = [r.kind for r in load_chain(conn, ws)]
        stored = load_run(conn, ws, result.record.run_id)
    assert kinds == [EventKind.TRIAL_STARTED, EventKind.RUN_FINISHED]
    assert stored.parameters["root"] == "SYN_NQ"
    assert stored.parameters["margin_initial"] == "20000"


def test_grid_runs_use_the_same_futures_data(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_window_closes(snapshot_dir))
    params = _params(snapshot_dir)
    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, grid=({**params, "cash": "2"},))
    assert len(bt.calls) == 2
    assert bt.calls[1] == bt.calls[0]  # same LEAN folder, same CME futures mount


def _cuts(snapshot_dir: Path) -> list[date]:
    """A third and two thirds of the way through the window's sessions, by hand."""
    s = read_futures_snapshot(snapshot_dir).tables.sessions
    window = [d.date() for d in s["date"] if START <= d.date() <= END]
    return [window[len(window) // 3], window[2 * len(window) // 3]]


def _lean_dates(lean_data: Path) -> list[date]:
    """The UTC dates of the minute trade zips LEAN would read."""
    return sorted({date.fromisoformat(f"{z.name[:4]}-{z.name[4:6]}-{z.name[6:8]}")
                   for z in (lean_data / "minute").rglob("*_trade.zip")})  # fmt: skip


def test_lookahead_reruns_end_at_each_cut_and_are_logged(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    # Window 13 Feb to 21 Mar 2024: 28 sessions (Presidents' Day included), so cuts at
    # 0-based 9 and 18: 26 February and 8 March.
    cuts = _cuts(snapshot_dir)
    assert cuts == [date(2024, 2, 26), date(2024, 3, 8)]
    bt = _Backtest(_window_closes(snapshot_dir))
    params = _params(snapshot_dir)
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return _read_all(inputs)

    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, lookahead=True,
                  gates=gates)  # fmt: skip
    assert len(bt.calls) == 3
    assert bt.params[0] == params
    assert bt.params[1:] == [{**params, "end": c.isoformat()} for c in cuts]
    closes = read_futures_snapshot(snapshot_dir).tables.sessions.set_index("date")["close"]
    for (lean_data, mount), cut in zip(bt.calls[1:], cuts, strict=True):
        assert mount == FUTURES_CME_MOUNT
        # Data runs to the cut session's close and no further.
        assert _lean_dates(lean_data)[-1] == closes[pd.Timestamp(cut)].date()
    assert _lean_dates(bt.calls[0][0])[-1] > _lean_dates(bt.calls[2][0])[-1]
    assert [r.cut for r in seen[0].lookahead] == cuts
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    robust = EventKind.ROBUSTNESS_RUN
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, robust, robust,
                                       EventKind.RUN_FINISHED]  # fmt: skip
    for record, run, i in zip(chain[1:3], seen[0].lookahead, range(2), strict=True):
        want = robustness_payload(result.record.run_id, i, run, "gate_00_lookahead")
        assert want["purpose"] == "gate_00_lookahead"
        assert record.payload_hash == payload_hash(want)


def test_neighbour_runs_use_the_same_data_and_are_logged(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_window_closes(snapshot_dir))
    params = _params(snapshot_dir)
    hood = tuple(neighbour_parameters(opening_range_spec().parameters, params))
    assert [n["range_minutes"] for n in hood] == ["25", "35"]  # 10% of 10..60 either way
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return _read_all(inputs)

    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, neighbours=hood,
                  gates=gates)  # fmt: skip
    assert bt.params[1:] == list(hood)
    assert bt.calls[1] == bt.calls[2] == bt.calls[0]  # same LEAN folder and mount
    assert [n.parameters for n in seen[0].neighbours] == list(hood)
    # Equity reduced to one close per session, as for the trial.
    assert seen[0].neighbours[0].output.equity == result.output.equity
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    robust = EventKind.ROBUSTNESS_RUN
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, robust, robust,
                                       EventKind.RUN_FINISHED]  # fmt: skip
    for record, run, i in zip(chain[1:3], seen[0].neighbours, range(2), strict=True):
        want = robustness_payload(result.record.run_id, i, run, "gate_04_neighbour")
        assert record.payload_hash == payload_hash(want)


def test_permutation_runs_use_permuted_markets_and_are_logged(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_window_closes(snapshot_dir))
    params = _params(snapshot_dir)
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return _read_all(inputs)

    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, permutations=2,
                  seed=5, gates=gates)  # fmt: skip
    assert bt.params == [params] * 3  # the trial's own parameters every time
    trial, first, second = bt.digests
    assert len({trial, first, second}) == 3  # each run on its own market
    assert all("permutations" in lean.parts for lean, _ in bt.calls[1:])
    assert not any(lean.exists() for lean, _ in bt.calls[1:])  # permuted data deleted
    assert bt.calls[0][0].exists()
    # The first market is the snapshot permuted by the generator seeded from the run's
    # seed and the permutation stream (decision 0033).
    tables = read_futures_snapshot(snapshot_dir).tables
    want = write_lean_futures(
        permute_futures(tables, "SYN_NQ", np.random.default_rng([5, PERMUTATION_STREAM])),
        "SYN_NQ", LEAN_FUTURES["NQ"], tmp_path / "want", margin=(20_000, 18_000),
    )  # fmt: skip
    assert _digest(want) == first
    assert len(seen[0].permutations) == 2
    assert seen[0].permutations[0].output.equity == result.output.equity  # session closes
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    robust = EventKind.ROBUSTNESS_RUN
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, robust, robust,
                                       EventKind.RUN_FINISHED]  # fmt: skip
    for record, run, i in zip(chain[1:3], seen[0].permutations, range(2), strict=True):
        want_payload = robustness_payload(result.record.run_id, i, run, "gate_06_permutation")
        assert record.payload_hash == payload_hash(want_payload)
    # The same seed gives the same markets.
    again = _Backtest(_window_closes(snapshot_dir))
    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, again, params, permutations=2, seed=5)
    assert again.digests == bt.digests


def test_a_failed_permutation_run_is_an_error_after_logging_the_finished_one(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_window_closes(snapshot_dir), fail_on_call=3)
    with pytest.raises(EngineError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir),
             permutations=2)  # fmt: skip
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        kinds = [r.kind for r in load_chain(conn, ws)]
    assert kinds == [EventKind.TRIAL_STARTED, EventKind.ROBUSTNESS_RUN, EventKind.RUN_FINISHED]


def test_a_failed_neighbour_run_is_an_error_after_logging_the_finished_one(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    params = _params(snapshot_dir)
    hood = tuple(neighbour_parameters(opening_range_spec().parameters, params))
    bt = _Backtest(_window_closes(snapshot_dir), fail_on_call=3)
    with pytest.raises(EngineError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, neighbours=hood)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        kinds = [r.kind for r in load_chain(conn, ws)]
    assert kinds == [EventKind.TRIAL_STARTED, EventKind.ROBUSTNESS_RUN, EventKind.RUN_FINISHED]


def test_a_failed_lookahead_rerun_is_an_error_after_logging_the_finished_one(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_window_closes(snapshot_dir), fail_on_call=3)
    with pytest.raises(EngineError):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir),
             lookahead=True)  # fmt: skip
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        kinds = [r.kind for r in load_chain(conn, ws)]
    assert kinds == [EventKind.TRIAL_STARTED, EventKind.ROBUSTNESS_RUN, EventKind.RUN_FINISHED]


@pytest.mark.parametrize("drop", ["start", "end"])
def test_lookahead_needs_start_and_end_and_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, drop: str
) -> None:
    params = _params(snapshot_dir)
    del params[drop]
    with pytest.raises(ValueError, match="start and end"):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest([]), params, lookahead=True)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert load_chain(conn, ws) == []


def test_lookahead_run_payload_names_its_purpose() -> None:
    run = LookaheadRun(date(2024, 2, 27), {"end": "2024-02-27"}, RunOutput([], [], ""))
    assert robustness_payload("r", 1, run, "gate_00_lookahead") == {
        "run_id": "r", "purpose": "gate_00_lookahead", "index": 1,
        "parameters_hash": payload_hash({"end": "2024-02-27"}),
        "result_hash": payload_hash({"fills": [], "equity": []}),
    }  # fmt: skip


@pytest.mark.parametrize("drop", ["root", "lean_future", "margin_initial", "margin_maintenance"])
def test_missing_futures_data_parameters_are_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, drop: str
) -> None:
    params = _params(snapshot_dir)
    del params[drop]
    with pytest.raises(ValueError, match=drop):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest([]), params)
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert load_chain(conn, ws) == []


def test_unknown_lean_ticker_or_root_is_refused(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    for key, value in (("lean_future", "ES"), ("root", "SYN_ES")):
        params = {**_params(snapshot_dir), key: value}
        with pytest.raises(ValueError, match=key):
            _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest([]), params)


def test_spec_roll_rule_and_parameters() -> None:
    spec = opening_range_spec()
    assert roll_rule(spec) == SessionsBeforeLastTrade(8)
    data = spec.model_dump(mode="json")
    data["universe"]["roll"] = {"rule": "volume_crossover"}
    assert roll_rule(Spec.model_validate(data)) == VolumeCrossover()


def test_parameters_come_from_the_spec_and_snapshot(snapshot_dir: Path) -> None:
    p = _params(snapshot_dir)
    assert p["contracts"] == "2024-02-13:2024-03-15,2024-03-05:2024-06-21"
    assert p["skip"] == "2024-02-19"  # Presidents' Day early close
    assert (p["slippage_ticks"], p["commission"]) == ("1", "2.25")


@pytest.mark.lean
def test_a1_exit_trial_matches_the_reference_and_is_logged(dbs: Databases, tmp_path: Path) -> None:
    first = run_sample(tmp_path / "a", dbs.app, grid_every=GRID_EVERY, permutations=PERMUTATIONS)
    assert first.matches_reference and first.reconciles and first.chain_ok
    assert first.n_fills > 200
    # Gate 00 fails on six months, but the strategy reads no future data: its look-ahead
    # reruns in LEAN agree fill for fill. Gate 02 accepts LEAN's own fills, every one a
    # bar close plus slippage, and reports after the rejection (diagnostic mode).
    g00, g02, g03, g04, g05, g06, g07, g08 = first.result.verdict.results
    assert (g00.gate, g00.result) == ("00", Outcome.FAIL)
    assert g00.value == Decimal(first.n_fills // 2)  # one entry a session
    checks = g00.details["checks"]
    assert isinstance(checks, dict)
    assert checks["lookahead_trade_match"] == {"value": "1", "op": ">=", "mark": "1",
                                               "result": "pass"}  # fmt: skip
    years = checks["full_calendar_years"]
    assert isinstance(years, dict) and years["value"] == "0"
    assert g02.gate == "02" and g02.result in (Outcome.PASS, Outcome.FAIL)
    assert g02.after_rejection and g02.details["n_trades"] == first.n_fills // 2
    # Gate 03 reprices LEAN's fills at 2x and 3x the costs and one bar late.
    assert g03.gate == "03" and g03.result in (Outcome.PASS, Outcome.FAIL)
    assert g03.after_rejection and g03.details["n_fills"] == first.n_fills
    # Gate 04 judges the two neighbours, ranges of 25 and 35 minutes, run in LEAN.
    assert g04.gate == "04" and g04.result in (Outcome.PASS, Outcome.FAIL)
    assert g04.after_rejection and g04.details["n_neighbours"] == 2
    # Gate 05 judges the thinned grid (ranges 10, 20, 30, 41 and 51 minutes) in LEAN,
    # purged with an embargo of 1% of the returns, and reports the walk-forward.
    assert g05.gate == "05" and g05.result in (Outcome.PASS, Outcome.FAIL)
    assert g05.after_rejection and g05.details["n_configurations"] == 5
    used = g05.details["n_returns_used"]
    assert isinstance(used, int) and used > 100
    assert g05.details["embargo_returns"] == math.ceil(used / 100)
    walk = g05.details["walk_forward"]
    assert isinstance(walk, dict) and walk["folds"] == 15
    # Gate 06 deflates the trial's Sharpe by its number in the ledger.
    assert g06.gate == "06" and g06.result in (Outcome.PASS, Outcome.FAIL)
    assert g06.after_rejection
    assert g06.details["n_trials"] == first.result.record.trial_number
    # and reports the permutation test on two permuted markets run in LEAN.
    permuted = g06.details["permutation_test"]
    assert isinstance(permuted, dict) and permuted["n_permutations"] == PERMUTATIONS
    # Gate 07: one part year carries everything, and no named crisis is in 2024's first half.
    assert g07.gate == "07" and g07.after_rejection and g07.result is Outcome.FAIL
    assert g07.value == Decimal(1)
    crises = g07.details["crisis_periods"]
    assert isinstance(crises, list) and all(
        isinstance(c, dict) and c["coverage"] == "not_in_window" for c in crises
    )
    # Gate 08 reports the drawdown range, ruin, sizing and capacity; it never fails.
    assert (g08.gate, g08.result, g08.value) == ("08", Outcome.REPORTED, None)
    # One P&L per session, the first from the cash: one more than gate 05's returns.
    dropped = g05.details["oldest_returns_dropped"]
    assert isinstance(dropped, int)
    assert g08.details["n_paths"] == 10_000 and g08.details["n_sessions"] == used + dropped + 1
    second = run_sample(tmp_path / "b", dbs.app, grid_every=GRID_EVERY, permutations=PERMUTATIONS)
    # Every run is a new trial of the same strategy.
    assert second.result.record.trial_number == first.result.record.trial_number + 1
    assert second.chain_ok


@pytest.mark.lean
def test_a_planted_look_ahead_is_caught_by_gate_00(dbs: Databases, tmp_path: Path) -> None:
    # The strategy reads the last close in the data folder at start-up (decision 0029).
    outcome = run_sample(tmp_path / "peek", dbs.app, algorithm=PEEK, grid_every=GRID_EVERY,
                         permutations=PERMUTATIONS)  # fmt: skip
    g00 = outcome.result.verdict.results[0]
    checks = g00.details["checks"]
    assert isinstance(checks, dict)
    match = checks["lookahead_trade_match"]
    assert isinstance(match, dict)
    assert match["result"] == "fail" and Decimal(str(match["value"])) < 1
    assert outcome.result.verdict.first_failed == "00"


# Gated trials never read the holdout (CLAUDE.md rule 6, decision 0043): only gate 09, in
# phase A3, will. A holdout from Monday 18 March leaves the sessions to Friday 15 March.
CUT = HoldoutWindows(version=1, note="test", starts={"SYN_NQ": date(2024, 3, 18)})
LAST_DEV = date(2024, 3, 15)


def _last_bar(lean: Path) -> pd.Timestamp:
    """The start of the latest minute bar in LEAN futures data."""
    latest = []
    for z in (lean / "minute/nq").glob("*_trade.zip"):
        day = pd.Timestamp(z.name[:8], tz="UTC")
        with zipfile.ZipFile(z) as f:
            for name in f.namelist():
                rows = f.read(name).decode().split()
                if not rows:
                    continue
                latest.append(
                    day + pd.Timedelta(milliseconds=max(int(r.split(",")[0]) for r in rows))
                )
    return max(latest)


class _CutBacktest(_Backtest):
    def __init__(self, sessions: list[datetime]) -> None:
        super().__init__(sessions)
        self.last_bars: list[pd.Timestamp] = []

    def __call__(self, *, lean_data: Path, **kwargs: Any) -> RunOutput:
        self.last_bars.append(_last_bar(lean_data))
        return super().__call__(lean_data=lean_data, **kwargs)


def _cut_params(snapshot_dir: Path, end: date) -> dict[str, str]:
    tables = read_futures_snapshot(snapshot_dir).tables
    return opening_range_parameters(tables, opening_range_spec(), start=START, end=end,
                                    cash=1_000_000, margin=(20_000, 18_000),
                                    lean_future="NQ")  # fmt: skip


def test_no_run_of_a_gated_trial_and_no_gate_sees_the_holdout(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    sessions = read_futures_snapshot(snapshot_dir).tables.sessions
    cut_close = pd.Timestamp(sessions.loc[sessions["date"].dt.date == LAST_DEV, "close"].iloc[0])
    params = _cut_params(snapshot_dir, LAST_DEV)
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return _read_all(inputs)

    uncut = _CutBacktest(_window_closes(snapshot_dir))
    _run(dbs, ws, snapshot_dir, algorithm, tmp_path, uncut, params)
    assert uncut.last_bars[0] >= cut_close  # the snapshot does hold holdout bars

    bt = _CutBacktest(_window_closes(snapshot_dir))
    hood = tuple(neighbour_parameters(opening_range_spec().parameters, params))
    result = _run(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, grid=(params,),
                  lookahead=True, neighbours=hood[:1], permutations=2, gates=gates,
                  holdout=CUT)  # fmt: skip
    assert len(bt.last_bars) == 1 + 2 + 1 + 1 + 2  # trial, look-ahead, neighbour, grid, permuted
    assert all(t < cut_close for t in bt.last_bars)
    assert bt.last_bars[0] == cut_close - pd.Timedelta(minutes=1)  # development data all kept
    tables = seen[0].tables
    assert isinstance(tables, FuturesTables)
    assert tables.bars["time"].max() < cut_close
    assert tables.sessions["date"].max().date() == LAST_DEV
    assert result.record.data_until == LAST_DEV
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert load_run(conn, ws, result.record.run_id).data_until == LAST_DEV


def test_a_gated_window_reaching_the_holdout_or_no_holdout_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="before the holdout"):
        _run(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest([]),
             _cut_params(snapshot_dir, date(2024, 3, 18)), holdout=CUT)  # fmt: skip
    with pytest.raises(ValueError, match="holdout windows"):
        run_trial(
            dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
            pipeline_version="test", work=tmp_path / uuid4().hex, clock=_clock(),
            thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=_read_all,
            applies=lambda _g: True, backtest=_Backtest([]), market=Market.FUTURES,
        )  # fmt: skip
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert load_chain(conn, ws) == []


KNOWN_ANSWERS = Path(__file__).resolve().parents[2] / "engine/known_answers/nq_opening_range.json"


def _window(tables: FuturesTables, first: date, last: date) -> dict[str, str]:
    return opening_range_window(tables, opening_range_spec(), start=first, end=last)


def test_known_answer_cases_run_with_the_trials_code_and_are_logged(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    # Gate 01 on known answers (decision 0050): each case is its own data, run with the
    # trial's parameters, the case's changes and the window derived from the case.
    bt = _Backtest(_window_closes(snapshot_dir))
    params = _params(snapshot_dir)
    answers = load_known_answers(KNOWN_ANSWERS)
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        assert inputs.known_answers == answers
        len(inputs.known_answer_runs)
        return []

    result = run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=0, pipeline_version="test",
        work=tmp_path / "w", clock=_clock(), thresholds=load_thresholds(2),
        mode=Mode.STANDARD, gates=gates, applies=lambda _g: True, backtest=bt,
        market=Market.FUTURES, holdout=AFTER_DATA,
        known_answers=KnownAnswerSetup(answers, _window),
    )  # fmt: skip
    assert len(bt.calls) == 4  # the trial, then its three cases
    trial_params, *cases = bt.params
    assert trial_params == params
    for got, case in zip(cases, answers.cases, strict=True):
        first, last = case.sessions[0].date, case.sessions[-1].date
        tables = case_tables(case, answers.contract, "SYN_NQ",
                             read_futures_snapshot(snapshot_dir).tables.roots)  # fmt: skip
        assert got == {**params, **case.parameters, **_window(tables, first, last)}
        folder = tmp_path / "want" / str(first)
        want = write_lean_futures(tables, "SYN_NQ", LEAN_FUTURES["NQ"], folder,
                                  margin=(20_000, 18_000))  # fmt: skip
        assert bt.digests[1 + answers.cases.index(case)] == _digest(want)
    assert cases[2]["range_minutes"] == "15" and cases[0]["range_minutes"] == "30"
    assert (cases[2]["start"], cases[2]["end"]) == ("2024-03-07", "2024-03-11")
    assert all(bt.calls[i][1] == FUTURES_CME_MOUNT for i in range(4))
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        chain = load_chain(conn, ws)
    robust = EventKind.ROBUSTNESS_RUN
    assert [r.kind for r in chain] == [EventKind.TRIAL_STARTED, robust, robust, robust,
                                       EventKind.RUN_FINISHED]  # fmt: skip
    # Each case keeps its own number on the record, in case order.
    assert [run.index for run in seen[0].known_answer_runs] == [0, 1, 2]
    for record, run in zip(chain[1:4], seen[0].known_answer_runs, strict=True):
        want_payload = robustness_payload(result.record.run_id, run.index, run,
                                          "gate_01_known_answer")  # fmt: skip
        assert record.payload_hash == payload_hash(want_payload)


@pytest.mark.parametrize(
    "change",
    [
        {"parameters": {"no_such_parameter": "1"}},
        {"sessions": [{"date": "2024-03-09", "prices": [["10:00", "17000.00"]]}]},
    ],
)
def test_a_case_file_that_cannot_be_built_is_refused_before_anything_is_recorded(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    change: dict[str, Any],
) -> None:  # fmt: skip
    answers = load_known_answers(KNOWN_ANSWERS)
    bad = answers.model_copy(update={"cases": [
        answers.cases[0].model_validate({**answers.cases[0].model_dump(mode="json"), **change})
    ]})  # fmt: skip
    bt = _Backtest(_window_closes(snapshot_dir))
    with pytest.raises(ValueError):
        run_trial(
            dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
            snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
            pipeline_version="test", work=tmp_path / "w", clock=_clock(),
            thresholds=load_thresholds(2), mode=Mode.STANDARD, gates=_read_all,
            applies=lambda _g: True, backtest=bt, market=Market.FUTURES, holdout=AFTER_DATA,
            known_answers=KnownAnswerSetup(bad, _window),
        )  # fmt: skip
    assert bt.calls == []
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        assert load_chain(conn, ws) == []
