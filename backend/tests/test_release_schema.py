from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app import release_schema
from app.core.config import get_settings

VERSION = text("SELECT version_num FROM public.alembic_version")
SET_VERSION = text("UPDATE public.alembic_version SET version_num = :revision")


@pytest.mark.parametrize("previous", ["058_series_creation", "060_notification_options"])
def test_upgrade_joins_assistant_and_series_histories(tmp_path, prepare_legacy_schema, previous):
    engine = create_engine(f"sqlite:///{tmp_path / 'previous.db'}")
    try:
        prepare_legacy_schema(engine, previous)
        with patch.object(get_settings(), "database_url", str(engine.url)):
            command.upgrade(Config("alembic.ini"), "head")
        with engine.connect() as connection:
            head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert head == release_schema.expected_alembic_head()
            schema = inspect(connection)
            assert "creation_id" in {c["name"] for c in schema.get_columns("recurring_templates")}
            assert "delivery" in {c["name"] for c in schema.get_columns("assistant_commands")}
            assert "notifications" in {c["name"] for c in schema.get_columns("assistant_preferences")}
    finally:
        engine.dispose()


@pytest.fixture
def database():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        connection.exec_driver_sql("CREATE TABLE public.alembic_version (version_num TEXT)")
        connection.exec_driver_sql("INSERT INTO public.alembic_version VALUES ('previous')")
    yield engine
    engine.dispose()


def migration_engine(database, *, authorized=True):
    # Simulate PostgreSQL session commands and the role check, keeping real
    # transactions so an upgrade that partially writes can be tested for rollback.
    @contextmanager
    def begin():
        with (
            database.begin() as connection,
            patch.object(connection, "exec_driver_sql"),
            patch.object(connection, "scalar", return_value=authorized),
        ):
            yield connection

    return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), begin=begin)


def test_wait_returns_immediately_at_head(database):
    with database.begin() as connection:
        connection.execute(SET_VERSION, {"revision": release_schema.expected_alembic_head()})
    with patch.object(release_schema, "time") as clock:
        release_schema.wait_for_schema(database)
        clock.sleep.assert_not_called()


def test_host_stays_closed_until_schema_matches(database):
    from scripts import host_accounts

    with (
        patch.object(host_accounts, "get_engine", return_value=database),
        patch.object(host_accounts, "wait_for_schema", side_effect=RuntimeError("not ready")) as wait,
        patch.object(host_accounts, "create_app") as start,
        pytest.raises(RuntimeError, match="not ready"),
    ):
        host_accounts.create_host()
    wait.assert_called_once_with(database)
    start.assert_not_called()


def test_wait_times_out_without_modifying_outdated_database(database):
    with patch.object(release_schema, "time") as clock:
        clock.monotonic.side_effect = [0, 0, 3]
        with pytest.raises(RuntimeError, match="previous"):
            release_schema.wait_for_schema(database, timeout=3)
        clock.sleep.assert_called_once()
    with database.connect() as connection:
        assert connection.scalar(VERSION) == "previous"


def test_reject_wrong_database_or_role_before_upgrade(database):
    with patch.object(release_schema.command, "upgrade") as upgrade:
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            release_schema.migrate(database)
        with pytest.raises(RuntimeError, match="migration role"):
            release_schema.migrate(migration_engine(database, authorized=False))
        upgrade.assert_not_called()


def test_migration_uses_job_transaction_and_skips_repeat(database):
    def upgrade(config, target):
        connection = config.attributes["connection"]
        assert connection.in_transaction()
        assert target == release_schema.expected_alembic_head()
        connection.execute(SET_VERSION, {"revision": target})

    with patch.object(release_schema.command, "upgrade", side_effect=upgrade) as run:
        release_schema.migrate(migration_engine(database))
        release_schema.migrate(migration_engine(database))
        run.assert_called_once()
    release_schema.wait_for_schema(database, timeout=0)


@pytest.mark.parametrize("raises", [True, False])
def test_failed_or_incomplete_upgrade_rolls_back(database, raises):
    def upgrade(config, target):
        config.attributes["connection"].execute(SET_VERSION, {"revision": "intermediate"})
        if raises:
            raise RuntimeError("upgrade aborted")

    with (
        patch.object(release_schema.command, "upgrade", side_effect=upgrade),
        pytest.raises(RuntimeError, match="upgrade aborted" if raises else "expected revision"),
    ):
        release_schema.migrate(migration_engine(database))
    with database.connect() as connection:
        assert connection.scalar(VERSION) == "previous"
