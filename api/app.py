"""The local viewer's API: read-only, one workspace, localhost only (docs/12, "Results
viewer"; decision 0039).

Track A has no sign-in (docs/12, "What Track A is"), so the server binds to 127.0.0.1
and never to a public address. Every route is a GET; nothing here writes the database
or the store. A strategy, run or sweep outside the configured workspace is a 404, the
same as one that does not exist (CLAUDE.md rule 10). Responses are never cached, since
the ledger grows while the viewer is open.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

import boto3
from fastapi import FastAPI, HTTPException, Path, Request, Response
from fastapi.telemetry import TelemetryConfig
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from api.reads import (
    ChainView,
    NotFoundError,
    Reader,
    RunDetail,
    StrategyLedger,
    StrategySummary,
    SweepSummary,
    SweepView,
)
from api.settings import Settings
from pipeline.gates.thresholds import load_thresholds
from pipeline.outputs import OutputStore

HOST = "127.0.0.1"
PORT = 8000

# Ids are workspace-scoped text; a narrow alphabet keeps odd input out of queries and logs.
Id = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,128}$")]


def reader_from(settings: Settings) -> Reader:
    db = create_engine(settings.database_url, poolclass=NullPool)
    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_key,
        aws_secret_access_key=settings.s3_secret,
        region_name="us-east-1",
    )
    return Reader(
        db,
        OutputStore(client, settings.outputs_bucket),
        settings.workspace_id,
        load_thresholds(settings.thresholds_version),
    )


def create_app(reader: Reader) -> FastAPI:
    # No telemetry of any kind: request details could carry strategy content (CLAUDE.md
    # rule 9), and nothing leaves the machine. Off explicitly, environment included.
    off: TelemetryConfig = {"tracing": False, "metrics": False, "logs": False,
                            "operation_spans": False, "auto_configure": False}  # fmt: skip
    app = FastAPI(title="AlgoVerify local viewer", docs_url=None, redoc_url=None, telemetry=off)

    @app.middleware("http")
    async def no_store(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    def found[T](read: Callable[[], T]) -> T:
        try:
            return read()
        except NotFoundError:
            raise HTTPException(status_code=404, detail="not found") from None

    @app.get("/api/strategies")
    def strategies() -> list[StrategySummary]:
        return reader.strategies()

    @app.get("/api/strategies/{strategy_id}")
    def strategy(strategy_id: Id) -> StrategyLedger:
        return found(lambda: reader.strategy(strategy_id))

    @app.get("/api/strategies/{strategy_id}/sweeps")
    def sweeps(strategy_id: Id) -> list[SweepSummary]:
        return reader.sweeps(strategy_id)

    @app.get("/api/runs/{run_id}")
    def run(run_id: Id) -> RunDetail:
        return found(lambda: reader.run(run_id))

    @app.get("/api/sweeps/{sweep_id}")
    def sweep(sweep_id: Id) -> SweepView:
        return found(lambda: reader.sweep(sweep_id))

    @app.get("/api/chain")
    def chain() -> ChainView:
        return reader.chain()

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(reader_from(Settings.from_env())), host=HOST, port=PORT)


if __name__ == "__main__":
    main()
