"""Integration fixtures: a fresh, migrated Postgres database per test session.

Needs the local Postgres and MinIO from infra/docker-compose.yml (``make db``). If they
cannot be reached the tests error; they are never skipped.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4
from zoneinfo import ZoneInfo

import boto3
import pytest
from alembic import command
from alembic.config import Config
from botocore.exceptions import EndpointConnectionError
from sqlalchemy import URL, Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

ADMIN_URL = os.environ.get(
    "ALGOVERIFY_TEST_ADMIN_URL", "postgresql+psycopg://postgres@127.0.0.1:54329/postgres"
)
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@dataclass(frozen=True)
class Databases:
    superuser: Engine
    owner: Engine
    app: Engine
    alembic: Config


def _engine(url: URL) -> Engine:
    return create_engine(url, poolclass=NullPool)


@pytest.fixture(scope="session")
def dbs() -> Iterator[Databases]:
    admin_url = make_url(ADMIN_URL)
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    name = f"algoverify_test_{uuid4().hex[:12]}"
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}" OWNER algoverify_owner'))
    except OperationalError as exc:
        raise RuntimeError(
            f"Cannot reach test Postgres at {admin_url.render_as_string()}. Run `make db`."
        ) from exc

    owner_url = admin_url.set(username="algoverify_owner", database=name)
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = owner_url.render_as_string(hide_password=False)
    command.upgrade(config, "head")

    databases = Databases(
        superuser=_engine(admin_url.set(database=name)),
        owner=_engine(owner_url),
        app=_engine(admin_url.set(username="algoverify_app", database=name)),
        alembic=config,
    )
    yield databases
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


S3_ENDPOINT = os.environ.get("ALGOVERIFY_TEST_S3_ENDPOINT", "http://127.0.0.1:59000")
# Local-only MinIO credentials from infra/docker-compose.yml.
S3_KEY = os.environ.get("ALGOVERIFY_TEST_S3_KEY", "algoverify-local")
S3_SECRET = os.environ.get(
    "ALGOVERIFY_TEST_S3_SECRET",
    "algoverify-local-only",  # pragma: allowlist secret
)


@dataclass(frozen=True)
class Storage:
    client: "S3Client"
    bucket: str


def new_bucket(client: "S3Client", *, lock_mode: str | None) -> str:
    """A fresh bucket. Locked objects outlive the test run; retention is one day."""
    name = f"algoverify-test-{uuid4().hex[:12]}"
    client.create_bucket(Bucket=name, ObjectLockEnabledForBucket=lock_mode is not None)
    if lock_mode is not None:
        client.put_object_lock_configuration(
            Bucket=name,
            ObjectLockConfiguration={
                "ObjectLockEnabled": "Enabled",
                "Rule": {"DefaultRetention": {"Mode": lock_mode, "Days": 1}},  # type: ignore[typeddict-item]
            },
        )
    return name


@pytest.fixture(scope="session")
def storage() -> Storage:
    client = boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=S3_KEY,
        aws_secret_access_key=S3_SECRET,
        region_name="us-east-1",
    )
    try:
        bucket = new_bucket(client, lock_mode="COMPLIANCE")
    except EndpointConnectionError as exc:
        raise RuntimeError(f"Cannot reach test S3 at {S3_ENDPOINT}. Run `make db`.") from exc
    return Storage(client, bucket)


# The first XNYS sessions of 2001 (New Year's Day, the weekend and Martin Luther King Day
# are skipped), which every integration snapshot starts on. Fake backtests report equity
# at 16:00 New York on consecutive sessions, the shape run_trial's session_closes keeps.
_SESSIONS_2001 = [date(2001, 1, d) for d in (2, 3, 4, 5, 8, 9, 10, 11, 12, 16)]


def session_close_times(n: int) -> list[int]:
    """Unix seconds at 16:00 New York on the first ``n`` sessions of 2001."""
    ny = ZoneInfo("America/New_York")
    return [int(datetime(d.year, d.month, d.day, 16, tzinfo=ny).timestamp())
            for d in _SESSIONS_2001[:n]]  # fmt: skip
