"""Phase A1 exit test: a textbook futures strategy as a logged trial (docs/12-owner-first.md).

``make sample-nq-trial`` builds a synthetic NQ-shaped snapshot (decision 0022), runs the
opening-range breakout (decision 0026) through ``run_trial`` so the trial is written to
the ledger before it starts, then checks that LEAN's fills match the independent
reference and that the workspace's ledger chain verifies.

It uses its own local database, ``algoverify_sample``, created and migrated on first use,
so synthetic trials never enter the owner's real ledger. Every run of the command is a
new trial of the same strategy, and the trial number shows it.

The gates built so far for futures run on it (``pipeline.gates.futures``: 00 with its
look-ahead reruns, decision 0029; 02, decision 0028; 03, decision 0030; 04 with its
neighbour runs, decision 0031; 05 with its configuration grid, decisions 0017 and 0032;
06 with its permuted markets, decisions 0014, 0015 and 0033) in diagnostic mode, so each
reports even after gate 00 fails, as it must on six months of data. Gates not built yet are
absent, so no verdict here is a pass.
"""

import argparse
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import boto3
import exchange_calendars
import numpy as np
import pandas as pd
from alembic import command
from alembic.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.pool import NullPool

from engine.futures_reference import RefFill, early_closes, simulate
from engine.lean_futures import contracts_parameter
from engine.runner import MISSING_SESSIONS
from pipeline.gates.futures import futures_gates, roll_rule
from pipeline.gates.grid import configuration_grid
from pipeline.gates.neighbours import neighbour_parameters
from pipeline.gates.runner import Mode
from pipeline.gates.significance import N_PERMUTATIONS
from pipeline.gates.thresholds import load_thresholds
from pipeline.holdout import HoldoutWindows
from pipeline.ledger.chain import verify_chain
from pipeline.ledger.store import load_chain, set_workspace
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.rolls import roll_schedule
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.outputs import OutputStore
from pipeline.progress import ProgressFile, progress_dir
from pipeline.runs import Market, TrialResult, git_pipeline_version, run_trial
from pipeline.spec.schema import (
    FuturesCosts,
    FuturesUniverse,
    Section,
    Spec,
    spec_hash,
)

REPO = Path(__file__).resolve().parents[1]
ALGORITHM = REPO / "engine/algorithms/nq_opening_range"
ALEMBIC_INI = REPO / "alembic.ini"
ADMIN_URL = os.environ.get(
    "ALGOVERIFY_ADMIN_URL", "postgresql+psycopg://postgres@127.0.0.1:54329/postgres"
)
SAMPLE_DATABASE = "algoverify_sample"
# Local MinIO from infra/docker-compose.yml, with its fixed local-only credentials.
S3_ENDPOINT = os.environ.get("ALGOVERIFY_S3_ENDPOINT", "http://127.0.0.1:59000")
S3_KEY = os.environ.get("ALGOVERIFY_S3_KEY", "algoverify-local")
S3_SECRET = os.environ.get(
    "ALGOVERIFY_S3_SECRET",
    "algoverify-local-only",  # pragma: allowlist secret
)
SAMPLE_OUTPUTS_BUCKET = "algoverify-sample-outputs"
WORKSPACE = "local"
STRATEGY = "nq-opening-range-synthetic"
SEED = 0
DATA_START, DATA_END = date(2024, 1, 2), date(2024, 6, 28)  # the March and June rolls
# Gated trials are cut before the holdout (decision 0043); the sample's starts after its data.
SAMPLE_HOLDOUT = HoldoutWindows(
    version=1, note="synthetic sample only", starts={"SYN_NQ": date(2024, 7, 1)}
)
START, END = date(2024, 1, 3), date(2024, 6, 27)
CASH = 1_000_000
MARGIN = (20_000, 18_000)  # stated for the synthetic sample; real margins are the owner's
THRESHOLDS_VERSION = 2


# Dollars per contract bought or sold, all in: IBKR Pro's commission for the first 1,000
# contracts a month, plus IBKR's CME non-member exchange fee and its $0.011 regulatory
# fee, as IBKR's US pages printed them on 21 Dec 2026 (decision 0075). Every other
# root: $2.25.
COMMISSION = {
    "MNQ": "0.614",  # 0.25 + 0.353 + 0.011
    "BTC": "13.261",  # 5.00 + 8.25 + 0.011
    "MBT": "2.011",  # 0.85 + 1.15 + 0.011
    "ETH": "9.061",  # 3.00 + 6.05 + 0.011
    "MET": "0.311",  # 0.20 + 0.10 + 0.011
    "6E": "2.461",  # 0.85 + 1.60 + 0.011
    "6J": "2.461",  # 0.85 + 1.60 + 0.011
}
DEFAULT_COMMISSION = "2.25"


def opening_range_spec(root: str = "SYN_NQ") -> Spec:
    """The A1 exit strategy as a spec: 1 tick slippage and the root's commission per
    contract (``COMMISSION``)."""
    return Spec.model_validate(
        {
            "schema_version": 1,
            "name": "NQ 30-minute opening-range breakout (synthetic data)",
            "source": "code",
            "universe": {
                "root": root,
                "roll": {"rule": "sessions_before_last_trade", "sessions": 8},
            },
            "signal": {
                "range": "bars_ending_0931_to_0930_plus_range_minutes",
                "breakout": "close_outside_range",
            },
            "entry": {"window": "bars_after_the_range_to_1530", "contracts": 1, "per_session": 1},
            "exit": {"at": "15:45"},
            "weighting": {"scheme": "fixed_contracts"},
            "index_changes": "not_applicable",
            "costs": {
                "slippage_ticks": 1,
                "commission_per_contract": COMMISSION.get(root, DEFAULT_COMMISSION),
            },
            "parameters": {"range_minutes": {"value": 30, "range": [10, 60]}},
            "rationale": "Textbook intraday breakout, used to test the engine.",
            "expected_behaviour": {
                "positions": 1,
                "holding_days": "0.2",
                "turnover_per_week": 5,
                "trades_per_year": 250,
            },
            "applicable_gates": "all",
            "design_choices": [],
            "provenance": {s.value: "user_text" for s in Section},
        }
    )


def opening_range_parameters(
    tables: FuturesTables, spec: Spec, *, start: date, end: date, cash: int,
    margin: tuple[int, int], lean_future: str,
) -> dict[str, str]:  # fmt: skip
    """The algorithm's parameters, all derived from the spec and the snapshot: the
    window, cash, costs, contracts, skipped sessions and every declared parameter."""
    if not isinstance(spec.universe, FuturesUniverse) or not isinstance(spec.costs, FuturesCosts):
        raise ValueError("not a futures spec")
    root = spec.universe.root
    return {
        **opening_range_window(tables, spec, start=start, end=end),
        "cash": str(cash),
        "slippage_ticks": str(spec.costs.slippage_ticks),
        "commission": format(Decimal(spec.costs.commission_per_contract), "f"),
        **{name: str(p.value) for name, p in spec.parameters.items()},
        "root": root,
        "lean_future": lean_future,
        "margin_initial": str(margin[0]),
        "margin_maintenance": str(margin[1]),
    }


def opening_range_window(
    tables: FuturesTables, spec: Spec, *, start: date, end: date
) -> dict[str, str]:
    """The parameters that depend on the window and its data: the window itself, the
    contract held on each session (the spec's roll rule), the sessions with no bars at all
    (``missing_sessions``, decision 0060) and the sessions skipped: early closes and the
    missing ones. Gate 09 rederives them for the holdout (decision 0047); nothing else
    changes. The engine accepts LEAN's failed data requests only on the missing sessions."""
    root = _futures_root(spec)
    calendar = str(tables.roots.set_index("root").loc[root, "calendar"])
    schedule = roll_schedule(tables, root, roll_rule(spec))
    missing = empty_sessions(tables, root, start, end)
    early = [d for d in early_closes(tables, calendar) if start <= d <= end]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "contracts": contracts_parameter(tables, root, schedule, start, end),
        "skip": ",".join(d.isoformat() for d in sorted(set(early) | set(missing))),
        MISSING_SESSIONS: ",".join(d.isoformat() for d in missing),
    }


def empty_sessions(tables: FuturesTables, root: str, start: date, end: date) -> list[date]:
    """Sessions of ``root``'s calendar from ``start`` to ``end`` with no bar of the root on
    that date, New York or UTC. Data the vendor lost; never filled (decision 0060)."""
    calendar = str(tables.roots.set_index("root").loc[root, "calendar"])
    s = tables.sessions[tables.sessions["calendar"] == calendar]
    days = [d.date() for d in s["date"] if start <= d.date() <= end]
    bars = tables.bars[tables.bars["root"] == root]["time"]
    traded = set(bars.dt.tz_convert("America/New_York").dt.date) | set(bars.dt.date)
    return [d for d in days if d not in traded]


def closed_dates(tables: FuturesTables, root: str, first: date, last: date) -> list[date]:
    """Dates from the day before ``first`` to ``last``, Saturdays aside, with no session of
    ``root``'s calendar on them or the next day. A CME data file for a date holds that
    trade date's day and the next one's evening, so for these no file can exist; LEAN's
    extended-hours schedule may still ask for one (decision 0076)."""
    calendar = str(tables.roots.set_index("root").loc[root, "calendar"])
    # The exchange calendar itself, not the tables' sessions: a known-answer case's tables
    # hold only its own sessions (decision 0050).
    cal = exchange_calendars.get_calendar(
        calendar, start=(first - timedelta(days=7)).isoformat(),
        end=(last + timedelta(days=7)).isoformat(),
    )  # fmt: skip
    sessions = {d.date() for d in cal.sessions}
    days = [first - timedelta(days=1) + timedelta(days=k) for k in range((last - first).days + 2)]
    return [
        d for d in days
        if d.weekday() != 5 and d not in sessions and d + timedelta(days=1) not in sessions
    ]  # fmt: skip


def _futures_root(spec: Spec) -> str:
    if not isinstance(spec.universe, FuturesUniverse):
        raise ValueError("not a futures spec")
    return spec.universe.root


def reference_fills(
    tables: FuturesTables, spec: Spec, start: date, end: date
) -> tuple[list[RefFill], Decimal]:
    if not isinstance(spec.universe, FuturesUniverse) or not isinstance(spec.costs, FuturesCosts):
        raise ValueError("not a futures spec")
    schedule = roll_schedule(tables, spec.universe.root, roll_rule(spec))
    return simulate(tables, spec.universe.root, schedule, start=start, end=end,
                    slippage_ticks=spec.costs.slippage_ticks,
                    commission=Decimal(spec.costs.commission_per_contract),
                    range_minutes=int(spec.parameters["range_minutes"].value))  # fmt: skip


def local_engines(database: str, admin_url: str = ADMIN_URL) -> tuple[Engine, Engine]:
    """(owner, app) engines for a local database, created and migrated if needed."""
    admin = make_url(admin_url)
    root = create_engine(admin, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with root.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": database}
        ).first()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{database}" OWNER algoverify_owner'))
    owner_url = admin.set(username="algoverify_owner", database=database)
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = owner_url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    app = create_engine(admin.set(username="algoverify_app", database=database),
                        poolclass=NullPool)  # fmt: skip
    return create_engine(owner_url, poolclass=NullPool), app


def sample_engines(admin_url: str = ADMIN_URL) -> tuple[Engine, Engine]:
    """(owner, app) engines for the sample database, created and migrated if needed."""
    return local_engines(SAMPLE_DATABASE, admin_url)


def local_outputs(bucket: str) -> OutputStore:
    """A result store in local MinIO, its bucket created if needed."""
    client = boto3.client("s3", endpoint_url=S3_ENDPOINT, aws_access_key_id=S3_KEY,
                          aws_secret_access_key=S3_SECRET, region_name="us-east-1")  # fmt: skip
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError:
        client.create_bucket(Bucket=bucket)
    return OutputStore(client, bucket)


def sample_outputs() -> OutputStore:
    """The sample runs' result store in local MinIO, its bucket created if needed."""
    return local_outputs(SAMPLE_OUTPUTS_BUCKET)


@dataclass(frozen=True)
class SampleOutcome:
    result: TrialResult
    matches_reference: bool
    reconciles: bool
    chain_ok: bool
    n_fills: int


def run_sample(
    out: Path,
    app: Engine,
    algorithm: Path = ALGORITHM,
    grid_every: int = 1,
    permutations: int = N_PERMUTATIONS,
    outputs: OutputStore | None = None,
) -> SampleOutcome:
    """Build the synthetic snapshot under ``out`` and run the A1 exit trial on it, with
    gate 00's look-ahead reruns, gate 04's neighbours and gate 05's grid, in diagnostic
    mode so every gate built so far reports. ``algorithm`` is replaced only by tests (a
    planted look-ahead). Tests also pass ``grid_every`` > 1 to run every n-th grid
    configuration, and fewer ``permutations`` for gate 06, to save time; gates 05 and
    06 record the numbers they judged."""
    snapshot_dir = out / "snapshot"
    build_futures_snapshot(snapshot_dir, seed=SEED, start=DATA_START, end=DATA_END)
    tables = read_futures_snapshot(snapshot_dir).tables
    spec = opening_range_spec()
    params = opening_range_parameters(tables, spec, start=START, end=END, cash=CASH,
                                      margin=MARGIN, lean_future="NQ")  # fmt: skip
    grid = configuration_grid(spec.parameters, np.random.default_rng(SEED))[::grid_every]
    result = run_trial(
        app, workspace_id=WORKSPACE, strategy_id=STRATEGY, algorithm=algorithm,
        snapshot_dir=snapshot_dir, parameters=params, seed=SEED,
        pipeline_version=git_pipeline_version(REPO), work=out / "trial",
        clock=lambda: datetime.now(UTC), thresholds=load_thresholds(THRESHOLDS_VERSION),
        mode=Mode.DIAGNOSTIC, gates=futures_gates(spec, params), applies=spec.applies,
        spec_hash=spec_hash(spec), market=Market.FUTURES, lookahead=True,
        neighbours=neighbour_parameters(spec.parameters, params),
        grid=[{**params, **g} for g in grid], permutations=permutations, outputs=outputs,
        holdout=SAMPLE_HOLDOUT,
        progress=ProgressFile(progress_dir()),
    )  # fmt: skip
    ref, fees = reference_fills(tables, spec, START, END)
    got = [(pd.Timestamp(f.time_utc), f.quantity, f.price) for f in result.output.fills]
    want = [(r.time_utc, Decimal(r.quantity), r.price) for r in ref]
    root = _futures_root(spec)
    multiplier = Decimal(
        str(dict(zip(tables.roots["root"], tables.roots["multiplier"], strict=True))[root])
    )
    pnl = sum((-r.quantity * r.price * multiplier for r in ref), Decimal(0))
    with app.begin() as conn:
        set_workspace(conn, WORKSPACE)
        chain = verify_chain(load_chain(conn, WORKSPACE))
    return SampleOutcome(
        result,
        matches_reference=got == want,
        reconciles=result.output.equity[-1][1] == CASH + pnl - fees,
        chain_ok=chain.ok,
        n_fills=len(got),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, help="new folder for data and run output")
    args = parser.parse_args(argv)
    out: Path = args.out or Path(tempfile.mkdtemp(prefix="algoverify-nq-trial-"))
    _, app = sample_engines()
    outcome = run_sample(out, app, outputs=sample_outputs())
    r = outcome.result
    print(f"Synthetic data, not market data. Output in {out}")
    print(f"strategy {STRATEGY}: trial {r.record.trial_number}, run {r.record.run_id}")
    print(f"fills: {outcome.n_fills}  final equity: {r.output.equity[-1][1]}")
    for g in r.verdict.results:
        after = " (diagnostic, after rejection)" if g.after_rejection else ""
        print(f"gate {g.gate}: {g.result.value} {g.statistic or ''} {g.value or ''}{after}")
        checks = g.details.get("checks")
        if isinstance(checks, dict):
            for name, c in checks.items():
                if isinstance(c, dict):
                    print(f"  {name}: {c.get('value')} ({c.get('result')})")
    print(f"verdict: first failed gate {r.verdict.first_failed or 'none'}")
    print("six months of synthetic data cannot pass gate 00; gates not yet built for futures")
    print("are absent, so no result here is a pass")
    checks = {
        "fills match the independent reference": outcome.matches_reference,
        "final equity equals cash plus P&L less commission": outcome.reconciles,
        "ledger chain verifies": outcome.chain_ok,
    }
    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
