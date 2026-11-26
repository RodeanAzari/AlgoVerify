"""Alembic environment. Migrations run as the owner role, online only."""

import os

from alembic import context
from sqlalchemy import create_engine, pool


def _database_url() -> str:
    url = context.config.attributes.get("database_url") or os.environ.get("ALGOVERIFY_DATABASE_URL")
    if not url:
        raise RuntimeError(
            "Set ALGOVERIFY_DATABASE_URL to the owner role's URL, "
            "e.g. postgresql+psycopg://algoverify_owner@127.0.0.1:54329/algoverify"
        )
    return str(url)


def run_migrations() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Offline (SQL script) migrations are not supported.")
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations()
