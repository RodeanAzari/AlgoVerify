"""Research runs are counted trials that never see the holdout (docs/12-owner-first.md,
"Research mode"; CLAUDE.md rules 1, 6 and 15; decision 0036).

Why each test matters:
- "Nothing is uncounted": the ``exploration_run`` record is committed before the
  engine starts, and a crashed, errored or cancelled research run still counts.
- A rerun with the same code, parameters and data is not a new trial; any change is.
  Getting this wrong either hides trials (lower gate 06 bar) or punishes repeats.
- Research and gated trials share one count, and research Sharpes feed gate 06's V,
  each trial once.
- The holdout is never mounted: LEAN's data stops at the last session before it, a
  window that reaches it is refused before anything is recorded, and a root with no
  holdout window cannot be researched at all.

The engine is replaced by a stand-in; the LEAN-marked test runs the real engine.
"""

import itertools
import shutil
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from engine.runner import EngineError, RunOutput
from pipeline.futures_trial import ALGORITHM, opening_range_parameters, opening_range_spec
from pipeline.gates.runner import Gate, Measurement, Mode
from pipeline.gates.significance import sharpe_variance
from pipeline.gates.thresholds import Thresholds, load_thresholds
from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.holdout_store import HOLDOUT_DIR_ENV
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerRecord, verify_chain
from pipeline.ledger.store import load_chain, next_trial_number, set_workspace
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.research import research_statistics
from pipeline.runs import (
    ExplorationResult,
    GateInputs,
    Market,
    load_run,
    record_payload,
    result_payload,
    run_exploration,
    run_trial,
    trial_sharpe,
)
from pipeline.stats.deflated_sharpe import expected_max_sharpe
from tests.integration.conftest import Databases
from tests.integration.test_threshold_publishing import PUBLISHED

DATA_START, DATA_END = date(2024, 2, 12), date(2024, 3, 22)
HOLDOUT_START = date(2024, 3, 11)  # a Monday; its session opens Sunday 10 March
LAST_DEV = date(2024, 3, 8)
START, END = date(2024, 2, 13), date(2024, 3, 7)
HOLDOUT = HoldoutWindows(version=1, note="test", starts={"SYN_NQ": HOLDOUT_START})
THRESHOLDS = load_thresholds(2)
CASH = 1_000_000


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=DATA_START, end=DATA_END)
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
    return lambda: datetime(2026, 12, 3, 12, tzinfo=UTC) + timedelta(seconds=next(ticks))


def _params(snapshot_dir: Path, end: date = END, **changes: str) -> dict[str, str]:
    tables = read_futures_snapshot(snapshot_dir).tables
    params = opening_range_parameters(tables, opening_range_spec(), start=START, end=end,
                                      cash=CASH, margin=(20_000, 18_000),
                                      lean_future="NQ")  # fmt: skip
    return {**params, **changes}


def _closes(snapshot_dir: Path) -> list[datetime]:
    s = read_futures_snapshot(snapshot_dir).tables.sessions
    return [c.to_pydatetime() for d, c in zip(s["date"], s["close"], strict=True)
            if START <= d.date() <= END]  # fmt: skip


class _Backtest:
    """Stands in for LEAN: one equity sample a minute before each window session's
    close, the values from ``equity(k)``."""

    def __init__(self, closes: list[datetime], equity: Callable[[int], Decimal],
                 raises: BaseException | None = None) -> None:  # fmt: skip
        self.closes, self.equity, self.raises = closes, equity, raises
        self.lean_data: list[Path] = []
        self.before: list[list[LedgerRecord]] = []
        self.watch: tuple[Databases, str] | None = None

    def __call__(self, *, lean_data: Path, algorithm: Path, parameters: dict[str, str],
                 work: Path, data_mount: str = "") -> RunOutput:  # fmt: skip
        self.lean_data.append(lean_data)
        if self.watch is not None:
            self.before.append(_chain(*self.watch))
        if self.raises is not None:
            raise self.raises
        samples = [(int((c - timedelta(minutes=1)).timestamp()), self.equity(k))
                   for k, c in enumerate(self.closes)]  # fmt: skip
        return RunOutput([], samples, "")


def _rising(k: int) -> Decimal:
    return Decimal(CASH + 100 * k + (37 * k * k) % 500)


def _explore(dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, work: Path,
             backtest: _Backtest, params: dict[str, str],
             holdout: HoldoutWindows = HOLDOUT,
             thresholds: Thresholds = THRESHOLDS) -> ExplorationResult:  # fmt: skip
    return run_exploration(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=0, pipeline_version="test",
        work=work / uuid4().hex, clock=_clock(), thresholds=thresholds, holdout=holdout,
        backtest=backtest,
    )  # fmt: skip


def _chain(dbs: Databases, ws: str) -> list[LedgerRecord]:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return load_chain(conn, ws)


def _next(dbs: Databases, ws: str, strategy_id: str = "nq") -> int:
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        return next_trial_number(conn, ws, strategy_id)


def test_research_run_is_recorded_before_it_runs(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    bt.watch = (dbs, ws)
    result = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir))

    assert [r.kind for r in bt.before[0]] == [EventKind.EXPLORATION_RUN]
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.EXPLORATION_RUN, EventKind.RUN_FINISHED]
    assert verify_chain(chain).ok
    with dbs.app.begin() as conn:
        set_workspace(conn, ws)
        stored = load_run(conn, ws, result.record.run_id)
    assert stored == result.record
    assert (stored.mode, stored.data_until, stored.rerun_of) == (Mode.RESEARCH, LAST_DEV, None)
    assert stored.trial_number == 1
    # The opening record commits to the whole run record, the data cut included.
    assert chain[0].payload_hash == payload_hash(record_payload(stored))
    assert record_payload(stored)["data_until"] == "2024-03-08"
    assert chain[1].payload_hash == payload_hash({
        "status": "completed", "result_hash": payload_hash(result_payload(result.output)),
        "mode": "research", "run_id": stored.run_id,
    })  # fmt: skip
    assert _next(dbs, ws) == 2


def test_lean_data_stops_before_the_holdout(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir))

    trade_days = {date.fromisoformat(f"{p.name[:4]}-{p.name[4:6]}-{p.name[6:8]}")
                  for p in (bt.lean_data[0] / "minute/nq").glob("*_trade.zip")
                  if zipfile.ZipFile(p).namelist()}  # fmt: skip
    # Session 8 March closes 22:00 UTC; the holdout's first bars are on 10 March (UTC).
    assert max(trade_days) == LAST_DEV
    assert min(trade_days) <= START


@pytest.mark.parametrize("end", [HOLDOUT_START, date(2024, 3, 10), DATA_END])
def test_a_window_reaching_the_holdout_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path, end: date
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    with pytest.raises(ValueError, match="holdout"):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir, end))
    assert bt.lean_data == []
    assert _chain(dbs, ws) == []


def test_research_on_unpublished_marks_is_refused_before_recording(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    with pytest.raises(ValueError, match="no threshold_change"):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir),
                 thresholds=PUBLISHED)  # fmt: skip
    assert bt.lean_data == []
    assert _chain(dbs, ws) == []


def test_research_on_a_snapshot_in_the_holdout_store_is_refused_before_recording(
    dbs: Databases,
    ws: str,
    snapshot_dir: Path,
    algorithm: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    shutil.copytree(snapshot_dir, store / "s")
    monkeypatch.setenv(HOLDOUT_DIR_ENV, str(store))
    bt = _Backtest(_closes(snapshot_dir), _rising)
    with pytest.raises(PermissionError, match="only gate 09 reads it"):
        _explore(dbs, ws, store / "s", algorithm, tmp_path, bt, _params(snapshot_dir))
    assert bt.lean_data == []
    assert _chain(dbs, ws) == []


def test_the_last_development_session_is_allowed(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    result = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt,
                      _params(snapshot_dir, LAST_DEV))  # fmt: skip
    assert result.record.data_until == LAST_DEV


@pytest.mark.parametrize(
    "holdout",
    [load_holdout_windows(1), HoldoutWindows(version=1, note="t", starts={"NQ": HOLDOUT_START})],
)
def test_a_root_without_a_holdout_window_cannot_be_researched(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    holdout: HoldoutWindows,
) -> None:  # fmt: skip
    bt = _Backtest(_closes(snapshot_dir), _rising)
    with pytest.raises(ValueError, match="no holdout window"):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, _params(snapshot_dir),
                 holdout=holdout)  # fmt: skip
    assert _chain(dbs, ws) == []


def test_a_holdout_covering_every_session_is_refused(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    everything = HoldoutWindows(version=1, note="t", starts={"SYN_NQ": DATA_START})
    with pytest.raises(ValueError, match="no development data"):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path,
                 _Backtest(_closes(snapshot_dir), _rising), _params(snapshot_dir),
                 holdout=everything)  # fmt: skip
    assert _chain(dbs, ws) == []


def test_identical_rerun_is_not_a_new_trial_and_any_change_is(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    bt = _Backtest(_closes(snapshot_dir), _rising)
    params = _params(snapshot_dir)
    first = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params)
    again = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, dict(reversed(params.items())))
    changed = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt,
                       {**params, "range_minutes": "20"})  # fmt: skip
    other_code = tmp_path / "other-algo"
    other_code.mkdir()
    (other_code / "main.py").write_text("# a different strategy file\n")
    recoded = _explore(dbs, ws, snapshot_dir, other_code, tmp_path, bt, params)
    later_holdout = HoldoutWindows(version=2, note="t", starts={"SYN_NQ": date(2024, 3, 18)})
    recut = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params, later_holdout)
    third = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params)

    numbers = [r.record.trial_number for r in (first, again, changed, recoded, recut, third)]
    assert numbers == [1, 1, 2, 3, 4, 1]
    # A rerun names the original run, never another rerun.
    assert (again.record.rerun_of, third.record.rerun_of) == (first.record.run_id,) * 2
    assert all(r.record.rerun_of is None for r in (first, changed, recoded, recut))
    assert len(bt.lean_data) == 6  # a rerun still runs, and is recorded
    assert [r.kind for r in _chain(dbs, ws)].count(EventKind.EXPLORATION_RUN) == 6
    assert _next(dbs, ws) == 5


def test_a_retry_of_a_failed_research_run_is_the_same_trial(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes, params = _closes(snapshot_dir), _params(snapshot_dir)
    failing = _Backtest(closes, _rising, EngineError("LEAN exited with code 1"))
    with pytest.raises(EngineError):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, failing, params)
    retry = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising), params)

    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.EXPLORATION_RUN, EventKind.RUN_FINISHED] * 2
    assert chain[1].payload_hash == payload_hash({
        "status": "error", "error": "EngineError: LEAN exited with code 1",
        "run_id": chain[0].run_id,
    })  # fmt: skip
    assert (retry.record.trial_number, retry.record.rerun_of) == (1, chain[0].run_id)
    assert _next(dbs, ws) == 2


@pytest.mark.parametrize(
    ("raised", "kind"),
    [(EngineError("x"), EventKind.RUN_FINISHED), (KeyboardInterrupt(), EventKind.RUN_CANCELLED),
     (ValueError("range_minutes=20"), EventKind.RUN_FINISHED)],
)  # fmt: skip
def test_failed_research_runs_are_closed_and_still_count(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path,
    raised: BaseException, kind: EventKind,
) -> None:  # fmt: skip
    failing = _Backtest(_closes(snapshot_dir), _rising, raised)
    with pytest.raises(type(raised)):
        _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, failing, _params(snapshot_dir))
    chain = _chain(dbs, ws)
    assert [r.kind for r in chain] == [EventKind.EXPLORATION_RUN, kind]
    if isinstance(raised, ValueError):  # the message could quote content: type only
        assert chain[1].payload_hash == payload_hash(
            {"status": "error", "error": "ValueError", "run_id": chain[0].run_id}
        )
    assert _next(dbs, ws) == 2


def test_concurrent_identical_research_runs_are_one_trial(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    params, closes = _params(snapshot_dir), _closes(snapshot_dir)

    def explore(k: int) -> ExplorationResult:
        p = params if k % 2 == 0 else {**params, "range_minutes": "20"}
        return _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising), p)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(explore, range(6)))
    by_params: dict[str, set[int]] = {}
    for r in results:
        by_params.setdefault(r.record.parameters["range_minutes"], set()).add(r.record.trial_number)
    assert sorted(len(v) for v in by_params.values()) == [1, 1]
    assert sorted(n for v in by_params.values() for n in v) == [1, 2]
    assert sum(r.record.rerun_of is None for r in results) == 2
    assert verify_chain(_chain(dbs, ws)).ok
    assert _next(dbs, ws) == 3


def test_research_and_gated_trials_share_one_count_and_feed_gate_06(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes, params = _closes(snapshot_dir), _params(snapshot_dir)
    research = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, _Backtest(closes, _rising),
                        params)  # fmt: skip
    # A rerun with a different result (as from a changed engine) must not add a Sharpe.
    different = _Backtest(closes, lambda k: Decimal(CASH + 300 * k + (k % 3) * 900))
    _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, different, params)
    seen: list[GateInputs] = []

    def gates(inputs: GateInputs) -> list[Gate]:
        seen.append(inputs)
        return [Gate("06", lambda: Measurement("deflated_sharpe", Decimal(1)))]

    # The same setting through the gates is a new trial (owner, 3 Dec, decision 0036).
    gated = run_trial(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=0, pipeline_version="test",
        work=tmp_path / uuid4().hex, clock=_clock(), thresholds=THRESHOLDS,
        mode=Mode.STANDARD, gates=gates, applies=lambda _g: True,
        backtest=_Backtest(closes, lambda k: Decimal(CASH - 50 * k + (k % 4) * 120)),
        market=Market.FUTURES,
        holdout=HOLDOUT,
    )  # fmt: skip

    assert gated.record.trial_number == 2
    history = seen[0].history
    assert history.n_trials == 2
    assert history.sharpes == (trial_sharpe(research.output)[0], trial_sharpe(gated.output)[0])
    assert _next(dbs, ws) == 3


def test_research_statistics(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    closes, params = _closes(snapshot_dir), _params(snapshot_dir)
    other = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path,
                     _Backtest(closes, lambda k: Decimal(CASH + 10 * k + (k % 5) * 70)),
                     {**params, "range_minutes": "20"})  # fmt: skip
    # Rises to 1,002,000, falls to 999,000, ends at 1,001,500.
    path = [CASH + 1000, CASH + 2000, CASH - 1000, CASH + 500, CASH + 1500]
    values = [Decimal(path[min(k, len(path) - 1)]) for k in range(len(closes))]
    bt = _Backtest(closes, lambda k: values[k])
    result = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params)
    stats = research_statistics(dbs.app, result, THRESHOLDS)

    assert stats.net_pnl == Decimal(1500)
    assert stats.max_drawdown == Decimal(3000) / Decimal(CASH + 2000)
    assert (stats.trials, stats.rerun, stats.fills) == (2, False, 0)
    own, n_returns = trial_sharpe(result.output)
    assert (stats.sharpe, stats.n_returns) == (own, n_returns)
    required = stats.required
    assert required is not None
    assert required.n_trials == 3  # the next gated trial
    other_sharpe = trial_sharpe(other.output)[0]
    assert other_sharpe is not None and own is not None
    assert required.sharpe_variance == sharpe_variance([other_sharpe, own], n_returns)
    assert required.expected_max_sharpe == expected_max_sharpe(3, required.sharpe_variance)
    assert required.mark == Decimal("0.95")
    assert required.sharpe is not None and required.sharpe > required.expected_max_sharpe

    # A rerun is reported as one, counts nothing more and uses its own Sharpe once.
    rerun = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path, bt, params)
    again = research_statistics(dbs.app, rerun, THRESHOLDS)
    assert (again.trials, again.rerun, again.required) == (2, True, required)


def test_research_statistics_of_a_flat_run_have_no_required_sharpe(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    result = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path,
                      _Backtest(_closes(snapshot_dir), lambda _k: Decimal(CASH)),
                      _params(snapshot_dir))  # fmt: skip
    stats = research_statistics(dbs.app, result, THRESHOLDS)
    assert (stats.sharpe, stats.required, stats.net_pnl, stats.max_drawdown) == (
        None, None, Decimal(0), Decimal(0))  # fmt: skip


def test_the_database_keeps_trial_numbers_unique_except_for_reruns(
    dbs: Databases, ws: str, snapshot_dir: Path, algorithm: Path, tmp_path: Path
) -> None:
    first = _explore(dbs, ws, snapshot_dir, algorithm, tmp_path,
                     _Backtest(_closes(snapshot_dir), _rising), _params(snapshot_dir))  # fmt: skip
    insert = text(
        "INSERT INTO runs (workspace_id, run_id, strategy_id, trial_number, created_at,"
        " code_hash, parameters, seed, data_snapshot_id, engine_version, pipeline_version,"
        " mode, rerun_of) VALUES (:w, :r, 'nq', 1, now(), repeat('0', 64), '{}', 0,"
        " repeat('0', 64), 'e', 'p', :m, :o)"
    )
    cases: list[tuple[dict[str, str | None], type[Exception]]] = [
        ({"m": "research", "o": None}, IntegrityError),  # a second trial 1
        ({"m": "standard", "o": first.record.run_id}, IntegrityError),  # gated "rerun"
        ({"m": "research", "o": "no-such-run"}, IntegrityError),
    ]
    for values, error in cases:
        with pytest.raises(error), dbs.app.begin() as conn:
            set_workspace(conn, ws)
            conn.execute(insert, {"w": ws, "r": str(uuid4()), **values})
    # A rerun may not name a run in another workspace (rule 10).
    other = f"ws-{uuid4()}"
    with pytest.raises(DBAPIError), dbs.app.begin() as conn:
        set_workspace(conn, other)
        conn.execute(insert, {"w": other, "r": str(uuid4()), "m": "research",
                              "o": first.record.run_id})  # fmt: skip


def test_the_owner_config_holds_nq_from_december_2023() -> None:
    assert load_holdout_windows(1).starts == {"NQ": date(2023, 12, 1)}


def test_the_current_config_starts_each_micro_where_its_full_size_starts() -> None:
    # A micro's snapshot is its full-size contract's prices (decisions 0070, 0074): an
    # earlier or later micro start would let its runs see the full-size holdout. NQ's
    # window never moves; the crypto and FX roots start on 1 December 2024 (the owner).
    current = load_holdout_windows()
    assert current.version == 3
    later = date(2024, 12, 1)
    assert current.starts == {"NQ": date(2023, 12, 1), "MNQ": date(2023, 12, 1),
                              "BTC": later, "MBT": later, "ETH": later, "MET": later,
                              "6E": later, "6J": later}  # fmt: skip
    assert load_holdout_windows(2).starts == {"NQ": date(2023, 12, 1), "MNQ": date(2023, 12, 1)}


@pytest.mark.lean
def test_research_run_in_lean(dbs: Databases, ws: str, snapshot_dir: Path, tmp_path: Path) -> None:
    result = run_exploration(
        dbs.app, workspace_id=ws, strategy_id="nq", algorithm=ALGORITHM,
        snapshot_dir=snapshot_dir, parameters=_params(snapshot_dir), seed=0,
        pipeline_version="test", work=tmp_path / "w", clock=_clock(), thresholds=THRESHOLDS,
        holdout=HOLDOUT,
    )  # fmt: skip
    stats = research_statistics(dbs.app, result, THRESHOLDS)
    assert result.output.fills, "the opening-range breakout trades in four weeks"
    last_fill = max(f.time_utc for f in result.output.fills)
    assert last_fill < "2024-03-09"
    assert stats.trials == 1
    assert verify_chain(_chain(dbs, ws)).ok
