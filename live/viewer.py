"""The paper-trading screens' read-only server (A4 step 4b; decision 0058).

    uv run python -m live.viewer            # serves on 127.0.0.1:8001
    uv run python -m live.viewer --schema   # writes live/openapi.json

The web app's paper-trading and monitoring pages read from here, never from the main
viewer API, so nothing outside ``live/`` touches paper-trading data (CLAUDE.md rule 16).
Every route is a GET; nothing here writes the database or a file. It binds to
127.0.0.1 only, with no telemetry: the responses hold fills and P&L (rule 9).

Sources: the ledger's deployment and kill-switch records for one workspace, and the
reports ``make reconcile`` and ``make monitor`` leave under ``runs/live/``.
"""

import json
import os
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.telemetry import TelemetryConfig
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import NullPool

from live.monitor import REPORTS as MONITORING
from live.reconcile import REPORTS as RECONCILIATION
from live.run import ROOT
from pipeline.futures_trial import WORKSPACE
from pipeline.ledger.store import set_workspace
from pipeline.owner_db import OWNER_DATABASE

HOST, PORT = "127.0.0.1", 8001
SCHEMA_PATH = Path(__file__).with_name("openapi.json")
ID_TEXT = re.compile(r"[A-Za-z0-9_.-]{1,128}")
Id = Annotated[str, PathParam(pattern=f"^{ID_TEXT.pattern}$")]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Limits(_Model):
    max_position: int
    max_daily_loss: int
    max_open_orders: int


class ReconciliationSummary(_Model):
    report: int  # the reconciliation's ledger sequence number
    sessions: int
    not_rerun: int
    matched: int
    missed: int
    extra: int
    unfilled: int
    unexplained: int
    mean_ticks: str | None  # live minus rerun, worse positive, over matched fills
    partial_end: bool


class DeploymentRow(_Model):
    deployment_id: str
    strategy_id: str
    broker: str
    started_at: str
    stopped_at: str | None
    stop_reason: str | None
    fills: int | None
    config_version: int
    risk_set_by_owner: bool
    limits: Limits
    reconciliation: ReconciliationSummary | None


class FillPair(_Model):
    kind: Literal["matched", "missed", "extra", "unfilled"]
    time: str  # the live request, or the rerun fill when there was no live order
    month: int
    quantity: int
    live_price: str | None
    rerun_price: str | None
    ticks: str | None
    why: str | None


class DeploymentDetail(_Model):
    deployment: DeploymentRow
    pairs: list[FillPair]


class KillSwitch(_Model):
    requested_at: str
    deployments: int


class MonitorPoint(_Model):
    session: str
    pnl: str
    cumulative: str
    low: str
    median: str
    high: str
    percentile: float
    outside: Literal["below", "above"] | None


class MonitorView(_Model):
    trial: str
    strategy_id: str
    broker: str
    made_at: str
    config_version: int
    set_by_owner: bool
    percentiles: list[int]
    alert_after_sessions: int
    deployments: int
    not_counted: int
    in_progress: int
    outside_run: int
    alert: bool
    sessions: list[MonitorPoint]


class Overview(_Model):
    deployments: list[DeploymentRow]
    last_kill_switch: KillSwitch | None
    monitoring: list[MonitorView]


class NotFoundError(LookupError):
    pass


_EVENTS = text(
    "SELECT l.kind, l.run_id, l.strategy_id, l.created_at, e.payload FROM ledger l"
    " JOIN live_events e ON e.workspace_id = l.workspace_id AND e.seq = l.seq"
    " WHERE l.workspace_id = :w"
    " AND l.kind IN ('deployment_started', 'deployment_stopped', 'kill_switch')"
    " ORDER BY l.seq"
)


def _report_dirs(folder: Path) -> list[Path]:
    """Numbered report folders, oldest first."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.name.isdigit()), key=lambda p: int(p.name))


@dataclass(frozen=True)
class LiveReader:
    db: Engine
    workspace_id: str
    root: Path

    def _events(self) -> list[Any]:
        with self.db.begin() as conn:
            set_workspace(conn, self.workspace_id)
            return list(conn.execute(_EVENTS, {"w": self.workspace_id}).all())

    def _latest_reconciliation(self, deployment_id: str) -> tuple[int, dict[str, Any]] | None:
        found = [p for p in _report_dirs(self.root / deployment_id / RECONCILIATION)
                 if (p / "report.json").is_file()]  # fmt: skip
        if not found:
            return None
        return int(found[-1].name), json.loads((found[-1] / "report.json").read_text())

    def _rows(self) -> tuple[list[DeploymentRow], KillSwitch | None]:
        started: dict[str, Any] = {}
        stopped: dict[str, Any] = {}
        kill: KillSwitch | None = None
        for r in self._events():
            if r.kind == "deployment_started":
                started[r.run_id] = r
            elif r.kind == "deployment_stopped":
                stopped[r.run_id] = r
            else:
                kill = KillSwitch(requested_at=str(r.payload["requested_at"]),
                                  deployments=len(r.payload["deployments"]))  # fmt: skip
        rows = [self._row(s, stopped.get(d)) for d, s in started.items()]
        rows.reverse()  # newest first
        return rows, kill

    def _row(self, s: Any, stop: Any) -> DeploymentRow:
        p = s.payload
        latest = self._latest_reconciliation(s.run_id)
        summary = None
        if latest is not None:
            seq, report = latest
            ticks = [float(m["ticks"]) for m in report["matched"]]
            summary = ReconciliationSummary(
                report=seq, sessions=len(report["sessions"]), not_rerun=len(report["not_rerun"]),
                **report["counts"],
                mean_ticks=f"{sum(ticks) / len(ticks):.2f}" if ticks else None,
                partial_end=report["partial_end"],
            )  # fmt: skip
        return DeploymentRow(
            deployment_id=s.run_id, strategy_id=s.strategy_id, broker=p["broker"],
            started_at=s.created_at.isoformat(),
            stopped_at=None if stop is None else stop.created_at.isoformat(),
            stop_reason=None if stop is None else stop.payload["reason"],
            fills=None if stop is None else stop.payload["fills"],
            config_version=p["config_version"], risk_set_by_owner=p["risk_set_by_owner"],
            limits=Limits(**p["risk"]), reconciliation=summary,
        )  # fmt: skip

    def monitoring(self) -> list[MonitorView]:
        folder = self.root / MONITORING
        views = []
        for report in sorted(folder.glob("*/report.json")) if folder.is_dir() else []:
            r = json.loads(report.read_text())
            views.append(MonitorView(
                trial=r["trial"], strategy_id=r["strategy_id"], broker=r["broker"],
                made_at=r["made_at"], config_version=r["config_version"],
                set_by_owner=r["set_by_owner"], percentiles=r["percentiles"],
                alert_after_sessions=r["alert_after_sessions"],
                deployments=len(r["deployments"]), not_counted=len(r["not_counted"]),
                in_progress=len(r["in_progress"]), outside_run=r["outside_run"], alert=r["alert"],
                sessions=[MonitorPoint(**{k: v for k, v in s.items() if k != "executions"})
                          for s in r["sessions"]],
            ))  # fmt: skip
        return sorted(views, key=lambda v: v.made_at, reverse=True)

    def overview(self) -> Overview:
        rows, kill = self._rows()
        return Overview(deployments=rows, last_kill_switch=kill, monitoring=self.monitoring())

    def deployment(self, deployment_id: str) -> DeploymentDetail:
        rows, _ = self._rows()
        row = next((r for r in rows if r.deployment_id == deployment_id), None)
        if row is None:
            raise NotFoundError(deployment_id)
        latest = self._latest_reconciliation(deployment_id)
        return DeploymentDetail(deployment=row, pairs=[] if latest is None else pairs(latest[1]))


def pairs(report: dict[str, Any]) -> list[FillPair]:
    """The reconciliation report's trades, in time order."""
    out = [FillPair(kind="matched", time=m["live"]["requested"], month=m["live"]["month"],
                    quantity=m["live"]["filled"], live_price=m["live"]["price"],
                    rerun_price=m["rerun"]["price"], ticks=m["ticks"], why=None)
           for m in report["matched"]]  # fmt: skip
    out += [FillPair(kind="missed", time=m["rerun"]["time"], month=m["rerun"]["month"],
                     quantity=m["rerun"]["quantity"], live_price=None,
                     rerun_price=m["rerun"]["price"], ticks=None, why=m["why"])
            for m in report["missed"]]  # fmt: skip
    out += [FillPair(kind="extra", time=e["live"]["requested"], month=e["live"]["month"],
                     quantity=e["live"]["filled"], live_price=e["live"]["price"],
                     rerun_price=None, ticks=None, why=e["why"])
            for e in report["extra"]]  # fmt: skip
    out += [FillPair(kind="unfilled", time=o["requested"], month=o["month"],
                     quantity=o["quantity"], live_price=None, rerun_price=None, ticks=None,
                     why="the order did not fill")
            for o in report["unfilled"]]  # fmt: skip
    return sorted(out, key=lambda f: f.time)


def create_app(reader: LiveReader) -> FastAPI:
    off: TelemetryConfig = {"tracing": False, "metrics": False, "logs": False,
                            "operation_spans": False, "auto_configure": False}  # fmt: skip
    app = FastAPI(title="AlgoVerify paper trading", docs_url=None, redoc_url=None, telemetry=off)

    @app.middleware("http")
    async def no_store(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/live/overview")
    def overview() -> Overview:
        return reader.overview()

    @app.get("/live/deployments/{deployment_id}")
    def deployment(deployment_id: Id) -> DeploymentDetail:
        try:
            return reader.deployment(deployment_id)
        except NotFoundError:
            raise HTTPException(status_code=404, detail="not found") from None

    return app


def reader_from_env() -> LiveReader:
    url = os.environ.get(
        "ALGOVERIFY_LIVE_DATABASE_URL",
        f"postgresql+psycopg://algoverify_app@127.0.0.1:54329/{OWNER_DATABASE}",
    )
    root = Path(os.environ.get("ALGOVERIFY_LIVE_ROOT", str(ROOT)))
    workspace = os.environ.get("ALGOVERIFY_LIVE_WORKSPACE", WORKSPACE)
    return LiveReader(create_engine(url, poolclass=NullPool), workspace, root)


def schema_text() -> str:
    schema = create_app(reader_from_env()).openapi()
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> None:
    if argv == ["--schema"]:
        SCHEMA_PATH.write_text(schema_text())
        return
    import uvicorn

    uvicorn.run(create_app(reader_from_env()), host=HOST, port=PORT)


if __name__ == "__main__":
    main(sys.argv[1:])
