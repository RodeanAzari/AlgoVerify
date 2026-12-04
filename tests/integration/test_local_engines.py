"""``local_engines`` creates and migrates a named database, and a second call keeps its data.

The owner's ledger (``make owner-db``) relies on this: running the command again must
never reset or re-create a database that already holds records.
"""

from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.pool import NullPool

from pipeline.futures_trial import ALEMBIC_INI, local_engines
from tests.integration.conftest import ADMIN_URL


def test_creates_migrates_and_keeps_an_existing_database() -> None:
    name = f"algoverify_test_local_{uuid4().hex[:12]}"
    admin = create_engine(make_url(ADMIN_URL), isolation_level="AUTOCOMMIT", poolclass=NullPool)
    head = ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()
    try:
        owner, app = local_engines(name, ADMIN_URL)
        with owner.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == head
            assert conn.execute(text("SELECT current_user")).scalar() == "algoverify_owner"
        with app.connect() as conn:
            assert conn.execute(text("SELECT current_user")).scalar() == "algoverify_app"
        with owner.begin() as conn:
            conn.execute(text("CREATE TABLE marker (x int)"))
            conn.execute(text("INSERT INTO marker VALUES (1)"))

        owner, _ = local_engines(name, ADMIN_URL)
        with owner.connect() as conn:
            assert conn.execute(text("SELECT x FROM marker")).scalar() == 1
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
