"""Integration fixtures: a fresh, migrated Postgres database per test session.

Needs the local Postgres from infra/docker-compose.yml (``make db``). If it cannot be
reached the tests error; they are never skipped.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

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
