"""Read-only views of one workspace for the local viewer (docs/12, "Results viewer";
decision 0039).

Nothing here writes. Every read runs in a transaction scoped to the configured workspace
(row-level security, CLAUDE.md rule 10), so another workspace's ids are simply not found.
Numbers are recomputed from what the ledger committed to: run endings from
``run_closes``, results from the output store under their ledger hash, Sharpes from
``trial_sharpes``. The suggestion on a sweep is ``pipeline.sweep.stability``, the same
rule the sweep used. Gate 06's bar assumes normal returns, as the sweep plan does, and
says so.

Sharpe ratios are annualised for display. Results are hypothetical (rule 13); a run on a
synthetic root (``SYN_``) is marked synthetic.
"""

import itertools
import json
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError
from sqlalchemy import Connection, Engine, text

from api.bars import BarsError, BarsReader, view
from engine.lean_futures import LEAN_FUTURES
from engine.runner import Fill, RunOutput
from pipeline.gates.risk import RISK_CONFIG_VERSION, load_risk_config
from pipeline.gates.thresholds import Thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.chain import EventKind, LedgerRecord, verify_chain
from pipeline.ledger.store import load_chain, next_trial_number, set_workspace
from pipeline.outputs import OutputStore, OutputStoreError
from pipeline.portfolio import Combined, Member, portfolio
from pipeline.research import RequiredSharpe, annualised, gate_06_bar, gate_06_mark, max_drawdown
from pipeline.runs import RunRecord, load_gate_results, load_run, sharpes_by_trial, trial_sharpe
from pipeline.sweep import NORMAL_KURTOSIS, NORMAL_SKEWNESS, stability

# The drawdown range's resampling is seeded, so the page shows the same range each time.
PORTFOLIO_SEED = 0


class NotFoundError(LookupError):
    """No such strategy, run or sweep in this workspace."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class Ending(_Model):
    """How a run ended, from ``run_closes``; the ledger holds its hash."""

    kind: str  # run_finished or run_cancelled
    status: str  # completed, error or cancelled
    error: str | None
    first_failed: str | None
    result_hash: str | None


class Bar(_Model):
    """Gate 06's bar for trial ``n_trials``: the annualised Sharpe it must reach."""

    n_trials: int
    sharpe: float | None  # None if no Sharpe reaches the mark
    mark: str
    n_returns: int
    assumption: str = "normal returns"


class Change(_Model):
    name: str
    before: str | None
    after: str | None


class TrialRow(_Model):
    trial_number: int
    run_id: str
    created_at: datetime
    mode: str | None
    rerun_of: str | None
    sweep_id: str | None
    changes: list[Change]  # parameters against the strategy's previous run
    ending: Ending | None  # None: closed before endings were kept, or still running
    sharpe: float | None
    needed: float | None  # gate 06's bar at this trial
    closing_hash: str | None  # the ledger record that closed the run
    synthetic: bool


class GateRow(_Model):
    gate: str
    result: str
    statistic: str | None
    value: str | None
    op: str | None
    mark: str | None
    after_rejection: bool
    # What the gate measured, as it recorded it (decision 0067); {"error": reason} for an
    # error. Shapes differ by gate and market, so the page reads only the keys it knows.
    details: dict[str, JsonValue] = {}


class LatestGated(_Model):
    trial_number: int
    run_id: str
    mode: str | None
    ending: Ending | None  # None: closed before endings were kept, or still running
    gates: list[GateRow]


class StrategySummary(_Model):
    strategy_id: str
    trials: int
    runs: int
    sweeps: int
    last_activity: datetime
    best_sharpe: float | None
    best_trial: int | None
    bar: Bar | None
    latest_gated: LatestGated | None
    synthetic: bool


class StrategyLedger(_Model):
    summary: StrategySummary
    trials: list[TrialRow]  # newest first
    bars: list[Bar]  # gate 06's bar at each trial with a Sharpe, oldest first


class Trade(_Model):
    n: int
    symbol: str
    side: str  # long or short
    quantity: str
    entry_time: str
    entry_price: str
    exit_time: str | None  # None: still open when the run ended
    exit_price: str | None
    points: str | None  # per contract, after the exit price; costs not included
    # In US dollars after commission on every contract bought and sold; slippage is
    # already in the fill prices. None for an open trade or a run without contract facts.
    net_dollars: str | None = None


def with_dollars(trades: list[Trade], parameters: dict[str, str]) -> list[Trade]:
    """Each closed trade's net in dollars, from the run's LEAN contract (its multiplier)
    and stated commission per contract per side. Unchanged if the run states neither."""
    lean = LEAN_FUTURES.get(parameters.get("lean_future", ""))
    if lean is None or "commission" not in parameters:
        return trades
    multiplier, commission = Decimal(lean.multiplier), Decimal(parameters["commission"])
    out = []
    for t in trades:
        if t.points is None:
            out.append(t)
            continue
        qty = Decimal(t.quantity)
        net = Decimal(t.points) * multiplier * qty - commission * qty * 2
        out.append(t.model_copy(update={"net_dollars": str(net)}))
    return out


class ChartBarView(_Model):
    time: int  # UTC seconds
    open: float
    high: float
    low: float
    close: float


class RollView(_Model):
    time: int
    month: int


class BarsResponse(_Model):
    resolution: int  # minutes per bar; 0 means one bar per session
    bars: list[ChartBarView]
    rolls: list[RollView]  # where the held contract changes, over the whole window
    first: int  # the run's whole window, UTC seconds
    last: int


class ProgressGate(_Model):
    gate: str
    result: str
    statistic: str | None
    value: str | None
    op: str | None
    mark: str | None
    after_rejection: bool
    at: str


class ProgressExtra(_Model):
    kind: str  # grid, neighbours, lookahead, permutations, known_answers
    done: int
    total: int


class LogLine(_Model):
    at: str
    text: str


class RunProgress(_Model):
    """A run as it goes (decision 0068). Whether it has ended comes from the ledger;
    what it is doing, from the progress file its trial command writes, if any."""

    run_id: str
    strategy_id: str
    trial_number: int
    mode: str | None
    thresholds_version: str | None
    data_until: date | None
    started_at: datetime
    closed: bool  # the ledger holds the run's closing event
    ending: Ending | None  # how it ended; None if open, or closed before endings were kept
    tracked: bool  # a progress file was found for this run
    updated_at: str | None
    gate: str | None  # the gate measuring now
    extra: ProgressExtra | None  # that gate's extra LEAN runs so far
    gates: list[ProgressGate]
    log: list[LogLine]


def read_progress(folder: Path | None, run_id: str) -> dict[str, Any] | None:
    """The run's progress file, or None if there is none or it is not this run's. The
    writer replaces the file whole, so a half-written file is never read; anything that
    does not parse is treated as no file."""
    if folder is None:
        return None
    try:
        body = json.loads((folder / f"{run_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("run_id") != run_id:
        return None
    return body


class RunningRun(_Model):
    """A run the ledger has not closed: still going, or stopped before it could close."""

    run_id: str
    strategy_id: str
    trial_number: int
    mode: str | None
    started_at: datetime
    tracked: bool
    gate: str | None
    extra: ProgressExtra | None
    updated_at: str | None


class HoldoutWindowView(_Model):
    root: str
    starts: date


class SystemStatus(_Model):
    """What the home page shows beside the strategies and the chain (decision 0069)."""

    thresholds_version: str
    holdout: list[HoldoutWindowView]
    holdout_reads: int  # holdout_read events in the ledger
    snapshots: list[str]  # snapshot folders on this machine, never the holdout store's
    running: list[RunningRun]  # newest first


# Open: no closing event in the ledger. Not run_closes: runs closed before it existed
# have no row there (decision 0069).
_OPEN_RUNS = text(
    "SELECT r.run_id FROM runs r WHERE r.workspace_id = :w AND NOT EXISTS ("
    " SELECT 1 FROM ledger l WHERE l.workspace_id = r.workspace_id AND l.run_id = r.run_id"
    " AND l.kind IN ('run_finished', 'run_cancelled')) ORDER BY r.created_at DESC"
)
_CLOSED = text(
    "SELECT EXISTS (SELECT 1 FROM ledger WHERE workspace_id = :w AND run_id = :r"
    " AND kind IN ('run_finished', 'run_cancelled'))"
)
_HOLDOUT_READS = text(
    "SELECT count(*) FROM ledger WHERE workspace_id = :w AND kind = 'holdout_read'"
)


class RunStats(_Model):
    sharpe: float | None
    n_returns: int
    net_pnl: str
    max_drawdown: str
    fills: int
    trades: int


class RunDetail(_Model):
    run_id: str
    strategy_id: str
    trial_number: int
    created_at: datetime
    mode: str | None
    parameters: dict[str, str]
    seed: int
    code_hash: str
    data_snapshot_id: str
    engine_version: str
    pipeline_version: str
    thresholds_version: str | None
    data_until: date | None
    rerun_of: str | None
    sweep_id: str | None
    sweep_cell: int | None
    ending: Ending | None
    result: str  # kept, not kept, or why it cannot be shown
    stats: RunStats | None
    equity: list[tuple[int, str]]  # (unix seconds, equity) at each session close
    drawdown: list[tuple[int, str]]  # fraction below the running high, 0 or negative
    trades: list[Trade]
    gates: list[GateRow]
    synthetic: bool


class SweepCellView(_Model):
    index: list[int]
    run_id: str
    trial_number: int
    values: dict[str, str]  # the swept parameters only
    status: str | None
    sharpe: float | None
    neighbour_mean: float | None
    worst_neighbour: float | None
    net_pnl: str | None


class SweepView(_Model):
    sweep_id: str
    strategy_id: str
    created_at: datetime
    axes: dict[str, list[str]]  # names sorted, values in grid order
    trials_before: int
    shown: dict[str, Any]  # what was shown before it ran, as recorded
    cells: list[SweepCellView]  # grid order, last axis fastest
    best: list[int]
    suggested: int | None
    spread: float | None
    completed: int
    profitable: int
    bar_before: Bar  # as shown before the sweep ran, annualised
    bar_after: Bar  # the estimate shown before it ran, annualised
    bar_now: Bar
    choices: list[dict[str, Any]]
    synthetic: bool


class SweepSummary(_Model):
    sweep_id: str
    created_at: datetime
    n_cells: int
    trials_before: int
    axes: dict[str, list[str]]


class ChainView(_Model):
    ok: bool
    records: int
    head_seq: int | None
    head_hash: str | None
    first_bad_seq: int | None
    reason: str | None


class PortfolioError(ValueError):
    """A portfolio that can't be built: the reason is safe to show."""


class CombinedView(_Model):
    sharpe: float | None  # annualised
    max_drawdown: float  # share of the peak
    peak_margin: float  # share of the stated capital


class Correlated(_Model):
    strategy_id: str
    correlation: float


class AdditionView(_Model):
    strategy_id: str
    without: CombinedView | None  # None for a portfolio of one
    with_it: CombinedView
    highest_correlation: Correlated | None


class PortfolioMember(_Model):
    strategy_id: str
    run_id: str
    trial_number: int
    mode: str | None
    weight: float  # share of the stated capital
    sharpe: float | None  # annualised, on the overlapping dates
    max_drawdown: float
    share_of_risk: float | None
    peak_margin: float  # share of its own cash
    trials: int
    status: str  # research, failed NN, cleared 00-08, passed 09, failed 09, error 09
    synthetic: bool


class PortfolioView(_Model):
    """How the members behave together on their overlapping sessions (decision 0048).
    Reported, with no pass mark."""

    members: list[PortfolioMember]
    dates: list[date]
    equity: list[float]  # combined, from 1.0
    member_equity: list[list[float]]  # in member order, each from 1.0
    combined: CombinedView
    drawdown_range: tuple[float, float]  # 5th and 95th percentile, resampled
    paths: int
    correlation: list[list[float | None]]
    average_correlation: float | None
    additions: list[AdditionView]
    synthetic: bool


def _synthetic(parameters: dict[str, str]) -> bool:
    return parameters.get("root", "").startswith("SYN_")


def _bar(b: RequiredSharpe, n_returns: int) -> Bar:
    return Bar(
        n_trials=b.n_trials, sharpe=annualised(b.sharpe), mark=str(b.mark), n_returns=n_returns
    )


def _shown_bar(shown: dict[str, Any], key: str) -> Bar:
    b = shown[key]
    sharpe = None if b["sharpe"] is None else annualised(float(b["sharpe"]))
    return Bar(
        n_trials=int(b["n_trials"]),
        sharpe=sharpe,
        mark=str(shown["mark"]),
        n_returns=int(shown["n_returns"]),
    )


def _normal_bar(sharpes: list[float], n_trials: int, n_returns: int, mark: Decimal) -> Bar:
    b = gate_06_bar(sharpes, n_trials, n_returns, NORMAL_SKEWNESS, NORMAL_KURTOSIS, mark)
    return _bar(b, n_returns)


def output_from_result(result: Any) -> RunOutput:
    """The inverse of ``pipeline.runs.result_payload``."""
    fills = [
        Fill(
            int(f["order_id"]),
            str(f["symbol"]),
            str(f["time_utc"]),
            Decimal(f["quantity"]),
            Decimal(f["price"]),
        )
        for f in result["fills"]
    ]
    equity = [(int(t), Decimal(v)) for t, v in result["equity"]]
    return RunOutput(fills, equity, "")


def trades_from_fills(fills: Sequence[Fill]) -> list[Trade]:
    """Round trips per symbol, in fill order: a trade opens when a symbol's position
    leaves zero and closes when it returns to zero. A fill that reverses the position
    closes one trade and opens the next. Prices are averaged over the fills on each side.
    """
    trades: list[Trade] = []
    position: dict[str, Decimal] = {}
    open_: dict[str, dict[str, Any]] = {}

    def start(f: Fill, qty: Decimal) -> None:
        open_[f.symbol] = {
            "side": 1 if qty > 0 else -1,
            "time": f.time_utc,
            "n": abs(qty),
            "cost": abs(qty) * f.price,
            "out": Decimal(0),
            "proceeds": Decimal(0),
            "peak": abs(qty),
        }

    def finish(symbol: str, exit_time: str | None) -> None:
        t = open_.pop(symbol)
        entry = t["cost"] / t["n"]
        exit_ = t["proceeds"] / t["out"] if t["out"] else None
        trades.append(
            Trade(
                n=len(trades) + 1,
                symbol=symbol,
                side="long" if t["side"] > 0 else "short",
                quantity=str(t["peak"]),
                entry_time=t["time"],
                entry_price=str(entry),
                exit_time=exit_time,
                exit_price=None if exit_ is None else str(exit_),
                points=None
                if exit_ is None or exit_time is None
                else str((exit_ - entry) * t["side"]),
            )
        )

    for f in fills:
        pos = position.get(f.symbol, Decimal(0))
        new = pos + f.quantity
        if pos == 0:
            start(f, f.quantity)
        elif (f.quantity > 0) == (pos > 0):
            t = open_[f.symbol]
            t["n"] += abs(f.quantity)
            t["cost"] += abs(f.quantity) * f.price
            t["peak"] = max(t["peak"], abs(new))
        else:
            t = open_[f.symbol]
            closed = min(abs(f.quantity), abs(pos))
            t["out"] += closed
            t["proceeds"] += closed * f.price
            if new == 0 or (new > 0) != (pos > 0):
                finish(f.symbol, f.time_utc)
                if new != 0:
                    start(f, new)
        position[f.symbol] = new
    for symbol in list(open_):
        finish(symbol, None)
    return trades


def _drawdown(equity: list[tuple[int, Decimal]]) -> list[tuple[int, str]]:
    out, high = [], None
    for t, v in equity:
        high = v if high is None else max(high, v)
        out.append((t, str(v / high - 1) if high > 0 else "0"))
    return out


_CLOSES = text("SELECT run_id, kind, payload FROM run_closes WHERE workspace_id = :w")
_RUNS = text(
    "SELECT run_id FROM runs WHERE workspace_id = :w AND strategy_id = :s"
    " ORDER BY trial_number, created_at, run_id"
)
_SHARPES = text(
    "SELECT t.run_id, t.sharpe, t.n_returns FROM trial_sharpes t JOIN runs r"
    " ON r.workspace_id = t.workspace_id AND r.run_id = t.run_id"
    " WHERE t.workspace_id = :w AND r.strategy_id = :s"
)
_GATES_LATEST = text(
    "SELECT run_id, trial_number, mode FROM runs WHERE workspace_id = :w AND strategy_id = :s"
    " AND mode IN ('standard', 'diagnostic') ORDER BY trial_number DESC LIMIT 1"
)


def _ending(kind: str, payload: dict[str, Any]) -> Ending:
    return Ending(
        kind=kind,
        status=payload["status"],
        error=payload.get("error"),
        first_failed=payload.get("first_failed"),
        result_hash=payload.get("result_hash"),
    )


def _endings(conn: Connection, ws: str) -> dict[str, Ending]:
    return {r.run_id: _ending(r.kind, r.payload) for r in conn.execute(_CLOSES, {"w": ws})}


def _closing_hashes(chain: list[LedgerRecord]) -> dict[str, str]:
    ends = (EventKind.RUN_FINISHED, EventKind.RUN_CANCELLED)
    return {r.run_id: r.hash for r in chain if r.kind in ends and r.run_id is not None}


def _gate_rows(conn: Connection, ws: str, run_id: str) -> list[GateRow]:
    return [
        GateRow(
            gate=g.gate,
            result=g.result.value,
            statistic=g.statistic,
            value=None if g.value is None else str(g.value),
            op=None if g.op is None else g.op.value,
            mark=g.mark,
            after_rejection=g.after_rejection,
            details=g.details,
        )
        for g in load_gate_results(conn, ws, run_id)
    ]


class Reader:
    """Everything the viewer reads, for one workspace."""

    def __init__(
        self, db: Engine, outputs: OutputStore, workspace_id: str, thresholds: Thresholds,
        bars: BarsReader | None = None, holdout: HoldoutWindows | None = None,
        progress: Path | None = None,
    ) -> None:  # fmt: skip
        self._db, self._outputs, self._ws = db, outputs, workspace_id
        self._mark = gate_06_mark(thresholds)
        self._bars, self._holdout = bars, holdout
        self._progress = progress
        self._thresholds = thresholds.label

    def status(self) -> SystemStatus:
        """Runs not yet closed with their progress, the holdout windows and reads, the
        snapshots on this machine and the thresholds in use (decision 0069)."""
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            open_ids = [r.run_id for r in conn.execute(_OPEN_RUNS, {"w": self._ws})]
            reads = int(conn.execute(_HOLDOUT_READS, {"w": self._ws}).scalar_one())
        running = []
        for run_id in open_ids:
            p = self.progress(run_id)
            running.append(RunningRun(
                run_id=run_id, strategy_id=p.strategy_id, trial_number=p.trial_number,
                mode=p.mode, started_at=p.started_at, tracked=p.tracked, gate=p.gate,
                extra=p.extra, updated_at=p.updated_at,
            ))  # fmt: skip
        windows = [] if self._holdout is None else sorted(self._holdout.starts.items())
        return SystemStatus(
            thresholds_version=self._thresholds,
            holdout=[HoldoutWindowView(root=r, starts=d) for r, d in windows],
            holdout_reads=reads,
            snapshots=[] if self._bars is None else self._bars.snapshot_names(),
            running=running,
        )

    def progress(self, run_id: str) -> RunProgress:
        """A run as it goes. Raises NotFoundError for an unknown run."""
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            found = conn.execute(
                text("SELECT 1 FROM runs WHERE workspace_id = :w AND run_id = :r"),
                {"w": self._ws, "r": run_id},
            ).first()
            if found is None:
                raise NotFoundError(run_id)
            record = load_run(conn, self._ws, run_id)
            ending = _endings(conn, self._ws).get(run_id)
            closed = bool(conn.execute(_CLOSED, {"w": self._ws, "r": run_id}).scalar_one())
        base = RunProgress(
            run_id=run_id, strategy_id=record.strategy_id, trial_number=record.trial_number,
            mode=None if record.mode is None else record.mode.value,
            thresholds_version=record.thresholds_version, data_until=record.data_until,
            started_at=record.created_at, closed=closed, ending=ending, tracked=False,
            updated_at=None,
            gate=None, extra=None, gates=[], log=[],
        )  # fmt: skip
        body = read_progress(self._progress, run_id)
        if body is None:
            return base
        try:  # a file of another shape is no file: the page says progress is not tracked
            extra = body.get("extra")
            return base.model_copy(update={
                "tracked": True, "updated_at": body.get("updated_at"),
                "gate": None if closed else body.get("gate"),  # the ledger says when it ended
                "extra": ProgressExtra.model_validate(extra) if extra and not closed else None,
                "gates": [ProgressGate.model_validate(g) for g in body.get("gates", [])],
                "log": [LogLine.model_validate(line) for line in body.get("log", [])],
            })  # fmt: skip
        except (ValidationError, AttributeError, TypeError):
            return base

    def bars(self, run_id: str, frm: datetime | None, to: datetime | None) -> BarsResponse:
        """The price bars for a run's chart (decision 0066). Raises NotFoundError for an
        unknown run and BarsError when its bars cannot be shown."""
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            found = conn.execute(
                text("SELECT 1 FROM runs WHERE workspace_id = :w AND run_id = :r"),
                {"w": self._ws, "r": run_id},
            ).first()
            if found is None:
                raise NotFoundError(run_id)
            record = load_run(conn, self._ws, run_id)
        if self._bars is None or self._holdout is None:
            raise BarsError("this viewer was started without price data")
        v = view(self._bars.tables(record.data_snapshot_id), dict(record.parameters),
                 record.data_until, self._holdout, frm=frm, to=to)  # fmt: skip
        return BarsResponse(
            resolution=v.resolution,
            bars=[ChartBarView(time=b.time, open=b.open, high=b.high, low=b.low, close=b.close)
                  for b in v.bars],
            rolls=[RollView(time=r.time, month=r.month) for r in v.rolls],
            first=v.first, last=v.last,
        )  # fmt: skip

    def _records(self, conn: Connection, strategy_id: str) -> list[RunRecord]:
        ids = [r.run_id for r in conn.execute(_RUNS, {"w": self._ws, "s": strategy_id})]
        return [load_run(conn, self._ws, i) for i in ids]

    def _summary(
        self,
        conn: Connection,
        strategy_id: str,
        records: list[RunRecord],
        sharpes: dict[str, tuple[float | None, int]],
    ) -> StrategySummary:
        ws = self._ws
        trials = next_trial_number(conn, ws, strategy_id) - 1
        by_trial = sharpes_by_trial(conn, ws, strategy_id)
        best = max(by_trial.items(), key=lambda kv: (kv[1], -kv[0]), default=None)
        n_returns = next(
            (sharpes[r.run_id][1] for r in reversed(records) if r.run_id in sharpes), None
        )
        bar = (
            None
            if n_returns is None or n_returns < 2
            else _normal_bar(list(by_trial.values()), trials + 1, n_returns, self._mark)
        )
        latest = None
        row = conn.execute(_GATES_LATEST, {"w": ws, "s": strategy_id}).first()
        if row is not None:
            ending = _endings(conn, ws).get(row.run_id)
            latest = LatestGated(
                trial_number=row.trial_number,
                run_id=row.run_id,
                mode=row.mode,
                ending=ending,
                gates=_gate_rows(conn, ws, row.run_id),
            )
        n_sweeps = conn.execute(
            text("SELECT count(*) FROM sweeps WHERE workspace_id = :w AND strategy_id = :s"),
            {"w": ws, "s": strategy_id},
        ).scalar_one()
        return StrategySummary(
            strategy_id=strategy_id,
            trials=trials,
            runs=len(records),
            sweeps=n_sweeps,
            last_activity=max(r.created_at for r in records),
            best_sharpe=None if best is None else annualised(best[1]),
            best_trial=None if best is None else best[0],
            bar=bar,
            latest_gated=latest,
            synthetic=any(_synthetic(r.parameters) for r in records),
        )

    def _sharpes(self, conn: Connection, strategy_id: str) -> dict[str, tuple[float | None, int]]:
        rows = conn.execute(_SHARPES, {"w": self._ws, "s": strategy_id})
        return {
            r.run_id: (None if r.sharpe is None else float(r.sharpe), r.n_returns) for r in rows
        }

    def strategies(self) -> list[StrategySummary]:
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            ids = conn.execute(
                text("SELECT DISTINCT strategy_id FROM runs WHERE workspace_id = :w"),
                {"w": self._ws},
            ).scalars()
            out = []
            for s in sorted(ids):
                records = self._records(conn, s)
                out.append(self._summary(conn, s, records, self._sharpes(conn, s)))
        return sorted(out, key=lambda x: x.last_activity, reverse=True)

    def strategy(self, strategy_id: str) -> StrategyLedger:
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            records = self._records(conn, strategy_id)
            if not records:
                raise NotFoundError(strategy_id)
            sharpes = self._sharpes(conn, strategy_id)
            by_trial = sharpes_by_trial(conn, self._ws, strategy_id)
            summary = self._summary(conn, strategy_id, records, sharpes)
            endings = _endings(conn, self._ws)
            closing = _closing_hashes(load_chain(conn, self._ws))
        bars: dict[int, Bar] = {}
        for n in sorted(by_trial):
            t = next(
                sharpes[r.run_id][1] for r in records if r.trial_number == n and r.run_id in sharpes
            )
            if t >= 2:
                upto = [v for k, v in by_trial.items() if k <= n]
                bars[n] = _normal_bar(upto, n, t, self._mark)
        rows, previous = [], None
        for r in records:
            changes: list[Change] = (
                []
                if previous is None
                else [
                    Change(name=k, before=previous.get(k), after=r.parameters.get(k))
                    for k in sorted(set(previous) | set(r.parameters))
                    if previous.get(k) != r.parameters.get(k)
                ]
            )
            previous = r.parameters
            sharpe = sharpes.get(r.run_id, (None, 0))[0]
            bar = bars.get(r.trial_number)
            rows.append(
                TrialRow(
                    trial_number=r.trial_number,
                    run_id=r.run_id,
                    created_at=r.created_at,
                    mode=None if r.mode is None else r.mode.value,
                    rerun_of=r.rerun_of,
                    sweep_id=r.sweep_id,
                    changes=changes,
                    ending=endings.get(r.run_id),
                    sharpe=annualised(sharpe),
                    needed=None if bar is None else bar.sharpe,
                    closing_hash=closing.get(r.run_id),
                    synthetic=_synthetic(r.parameters),
                )
            )
        return StrategyLedger(
            summary=summary, trials=rows[::-1], bars=[bars[n] for n in sorted(bars)]
        )

    def _result(self, run_id: str, ending: Ending | None) -> tuple[RunOutput | None, str]:
        if ending is None:
            return None, "not kept: the run closed before results were kept, or is running"
        if ending.result_hash is None:
            return None, f"none: the run ended {ending.status}"
        try:
            return output_from_result(
                self._outputs.get(self._ws, run_id, ending.result_hash)
            ), "kept"
        except OutputStoreError as exc:
            return None, str(exc)

    def run(self, run_id: str) -> RunDetail:
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            found = conn.execute(
                text("SELECT 1 FROM runs WHERE workspace_id = :w AND run_id = :r"),
                {"w": self._ws, "r": run_id},
            ).first()
            if found is None:
                raise NotFoundError(run_id)
            record = load_run(conn, self._ws, run_id)
            ending = _endings(conn, self._ws).get(run_id)
            gates = _gate_rows(conn, self._ws, run_id)
        output, result = self._result(run_id, ending)
        stats, equity, drawdown, trades = None, [], [], []
        if output is not None:
            trades = with_dollars(trades_from_fills(output.fills), dict(record.parameters))
            equity = [(t, str(v)) for t, v in output.equity]
            drawdown = _drawdown(output.equity)
            if output.equity and "cash" in record.parameters:
                cash = Decimal(record.parameters["cash"])
                values = [v for _, v in output.equity]
                sharpe, n_returns = trial_sharpe(output)
                stats = RunStats(
                    sharpe=annualised(sharpe),
                    n_returns=n_returns,
                    net_pnl=str(values[-1] - cash),
                    max_drawdown=str(max_drawdown(values, cash)),
                    fills=len(output.fills),
                    trades=len(trades),
                )
        return RunDetail(
            **record.model_dump(
                include={
                    "run_id",
                    "strategy_id",
                    "trial_number",
                    "created_at",
                    "parameters",
                    "seed",
                    "code_hash",
                    "data_snapshot_id",
                    "engine_version",
                    "pipeline_version",
                    "thresholds_version",
                    "data_until",
                    "rerun_of",
                    "sweep_id",
                    "sweep_cell",
                }
            ),
            mode=None if record.mode is None else record.mode.value,
            ending=ending,
            result=result,
            stats=stats,
            equity=equity,
            drawdown=drawdown,
            trades=trades,
            gates=gates,
            synthetic=_synthetic(record.parameters),
        )

    def sweeps(self, strategy_id: str) -> list[SweepSummary]:
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            rows = conn.execute(
                text(
                    "SELECT sweep_id, created_at, n_cells, trials_before, axes FROM sweeps"
                    " WHERE workspace_id = :w AND strategy_id = :s ORDER BY created_at DESC"
                ),
                {"w": self._ws, "s": strategy_id},
            ).all()
        return [
            SweepSummary(
                sweep_id=r.sweep_id,
                created_at=r.created_at,
                n_cells=r.n_cells,
                trials_before=r.trials_before,
                axes={k: r.axes[k] for k in sorted(r.axes)},
            )
            for r in rows
        ]

    def sweep(self, sweep_id: str) -> SweepView:
        ws = self._ws
        with self._db.begin() as conn:
            set_workspace(conn, ws)
            row = conn.execute(
                text(
                    "SELECT strategy_id, created_at, axes, trials_before, shown FROM sweeps"
                    " WHERE workspace_id = :w AND sweep_id = :s"
                ),
                {"w": ws, "s": sweep_id},
            ).first()
            if row is None:
                raise NotFoundError(sweep_id)
            ids = (
                conn.execute(
                    text(
                        "SELECT run_id FROM runs WHERE workspace_id = :w AND sweep_id = :s"
                        " ORDER BY sweep_cell"
                    ),
                    {"w": ws, "s": sweep_id},
                )
                .scalars()
                .all()
            )
            records = [load_run(conn, ws, i) for i in ids]
            sharpes = self._sharpes(conn, row.strategy_id)
            by_trial = sharpes_by_trial(conn, ws, row.strategy_id)
            endings = _endings(conn, ws)
            trials = next_trial_number(conn, ws, row.strategy_id) - 1
            choices = (
                conn.execute(
                    text(
                        "SELECT run_id, suggested, created_at FROM sweep_choices"
                        " WHERE workspace_id = :w AND sweep_id = :s ORDER BY created_at"
                    ),
                    {"w": ws, "s": sweep_id},
                )
                .mappings()
                .all()
            )
        # jsonb does not keep key order; the grid's axes are in name order (decision 0037).
        names = sorted(row.axes)
        axes = {n: list(row.axes[n]) for n in names}
        shape = tuple(len(axes[n]) for n in names)
        cell_sharpes = [sharpes.get(r.run_id, (None, 0))[0] for r in records]
        st = stability(shape, cell_sharpes)
        pnls: list[Decimal | None] = []
        for r in records:
            output, _ = self._result(r.run_id, endings.get(r.run_id))
            pnls.append(
                output.equity[-1][1] - Decimal(r.parameters["cash"])
                if output is not None and output.equity
                else None
            )
        index = list(itertools.product(*(range(k) for k in shape)))
        cells = [
            SweepCellView(
                index=list(index[i]),
                run_id=r.run_id,
                trial_number=r.trial_number,
                values={n: r.parameters[n] for n in names},
                status=None if (e := endings.get(r.run_id)) is None else e.status,
                sharpe=annualised(cell_sharpes[i]),
                neighbour_mean=annualised(st.neighbour_mean[i]),
                worst_neighbour=annualised(st.worst_neighbour[i]),
                net_pnl=None if pnls[i] is None else str(pnls[i]),
            )
            for i, r in enumerate(records)
        ]
        defined = [v for v in cell_sharpes if v is not None]
        shown = dict(row.shown)
        return SweepView(
            sweep_id=sweep_id,
            strategy_id=row.strategy_id,
            created_at=row.created_at,
            axes=axes,
            trials_before=row.trials_before,
            shown=shown,
            cells=cells,
            best=list(st.best),
            suggested=st.suggested,
            spread=annualised(float(np.std(defined, ddof=1))) if len(defined) >= 2 else None,
            completed=sum(
                e is not None and e.status == "completed"
                for e in (endings.get(r.run_id) for r in records)
            ),
            profitable=sum(p is not None and p > 0 for p in pnls),
            bar_before=_shown_bar(shown, "bar_before"),
            bar_after=_shown_bar(shown, "bar_after"),
            bar_now=_normal_bar(
                list(by_trial.values()), trials + 1, int(shown["n_returns"]), self._mark
            ),
            choices=[dict(c) for c in choices],
            synthetic=any(_synthetic(r.parameters) for r in records),
        )

    def chain(self) -> ChainView:
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            records = load_chain(conn, self._ws)
        check = verify_chain(records)
        head = records[-1] if records else None
        return ChainView(
            ok=check.ok,
            records=len(records),
            head_seq=None if head is None else head.seq,
            head_hash=None if head is None else head.hash,
            first_bad_seq=check.first_bad_seq,
            reason=check.reason,
        )

    def _status(self, conn: Connection, record: RunRecord, ending: Ending) -> str:
        if record.mode is None or record.mode.value == "research":
            return "research"
        if ending.first_failed is not None:
            return f"failed {ending.first_failed}"
        nine = next((g for g in _gate_rows(conn, self._ws, record.run_id) if g.gate == "09"), None)
        if nine is None:
            return "cleared 00-08"
        words = {"pass": "passed", "fail": "failed"}
        return f"{words.get(nine.result, nine.result)} 09"

    def _default_members(self, conn: Connection) -> list[tuple[str, Decimal]]:
        """Each strategy's latest trial (highest number) that completed with its result kept,
        at equal weights."""
        rows = conn.execute(text(
            "SELECT r.strategy_id, r.run_id, c.payload->>'result_hash' AS result_hash"
            " FROM runs r JOIN run_closes c"
            " ON c.workspace_id = r.workspace_id AND c.run_id = r.run_id"
            " WHERE r.workspace_id = :w AND c.payload->>'status' = 'completed'"
            " ORDER BY r.strategy_id, r.trial_number DESC, r.created_at DESC, r.run_id DESC"
        ), {"w": self._ws}).all()  # fmt: skip
        chosen: dict[str, str] = {}
        for row in rows:
            if row.strategy_id in chosen or row.result_hash is None:
                continue
            try:
                self._outputs.get(self._ws, row.run_id, row.result_hash)
            except OutputStoreError:
                continue
            chosen[row.strategy_id] = row.run_id
        return [(run_id, Decimal(1)) for run_id in chosen.values()]

    def portfolio(self, members: Sequence[tuple[str, Decimal]] | None = None) -> PortfolioView:
        """The portfolio of ``members`` (run id, weight), or of each strategy's latest
        completed run at equal weights. Raises ``NotFoundError`` for a run outside the
        workspace and ``PortfolioError`` for one that can't be a member."""
        with self._db.begin() as conn:
            set_workspace(conn, self._ws)
            chosen = list(members) if members is not None else self._default_members(conn)
            endings = _endings(conn, self._ws)
            rows = []
            for run_id, weight in chosen:
                found = conn.execute(
                    text("SELECT 1 FROM runs WHERE workspace_id = :w AND run_id = :r"),
                    {"w": self._ws, "r": run_id},
                ).first()
                if found is None:
                    raise NotFoundError(run_id)
                record = load_run(conn, self._ws, run_id)
                ending = endings.get(run_id)
                if ending is None or ending.result_hash is None:  # only a completed run has one
                    raise PortfolioError(f"run {run_id} did not complete with a kept result")
                trials = next_trial_number(conn, self._ws, record.strategy_id) - 1
                rows.append((record, weight, ending, trials, self._status(conn, record, ending)))
        if not rows:
            raise PortfolioError("no completed runs to combine")
        built = []
        for record, weight, ending, _, _ in rows:
            output, result = self._result(record.run_id, ending)
            if output is None:
                raise PortfolioError(f"run {record.run_id}: {result}")
            if "cash" not in record.parameters:
                raise PortfolioError(f"run {record.run_id} has no cash parameter")
            built.append(Member(
                record.strategy_id, weight, Decimal(record.parameters["cash"]), output.equity,
                output.fills, Decimal(record.parameters.get("margin_initial", "0")),
            ))  # fmt: skip
        n_paths = load_risk_config(RISK_CONFIG_VERSION).n_paths
        try:
            p = portfolio(built, np.random.default_rng(PORTFOLIO_SEED), n_paths)
        except ValueError as exc:
            raise PortfolioError(str(exc)) from None

        def view(c: Combined) -> CombinedView:
            return CombinedView(sharpe=c.sharpe, max_drawdown=c.max_drawdown,
                                peak_margin=c.peak_margin)  # fmt: skip

        return PortfolioView(
            members=[
                PortfolioMember(
                    strategy_id=r.strategy_id, run_id=r.run_id, trial_number=r.trial_number,
                    mode=None if r.mode is None else r.mode.value, weight=m.weight,
                    sharpe=m.sharpe, max_drawdown=m.max_drawdown,
                    share_of_risk=m.share_of_risk, peak_margin=m.peak_margin, trials=trials,
                    status=status, synthetic=_synthetic(r.parameters),
                )
                for (r, _, _, trials, status), m in zip(rows, p.members, strict=True)
            ],
            dates=p.dates,
            equity=p.equity,
            member_equity=[p.member_equity[m.name] for m in built],
            combined=view(p.combined),
            drawdown_range=p.drawdown_range,
            paths=n_paths,
            correlation=p.correlation,
            average_correlation=p.average_correlation,
            additions=[
                AdditionView(
                    strategy_id=a.name, without=None if a.without is None else view(a.without),
                    with_it=view(a.with_it),
                    highest_correlation=None if a.highest_correlation is None else Correlated(
                        strategy_id=a.highest_correlation[0],
                        correlation=a.highest_correlation[1]),
                )
                for a in p.additions
            ],
            synthetic=any(_synthetic(r.parameters) for r, *_ in rows),
        )  # fmt: skip
