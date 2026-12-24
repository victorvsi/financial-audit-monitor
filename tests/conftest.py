from uuid import UUID

import pytest
import sqlalchemy as sa

from audit_monitor.config import CONFIG_DIR, DatabaseSettings, GeneratorSettings
from audit_monitor.database import create_engine, initialize_schema, reset_data, start_run
from audit_monitor.generator import generate_dataset, write_dataset

TEST_DATABASE = "audit_monitor_test"


@pytest.fixture(scope="session")
def test_engine():
    """Engine of a separate database, so that tests never touch the development data."""
    settings = DatabaseSettings()
    server = create_engine(settings, "postgres").execution_options(isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(sa.text(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)"))
        connection.execute(sa.text(f"CREATE DATABASE {TEST_DATABASE}"))
    engine = create_engine(settings, TEST_DATABASE)
    initialize_schema(engine)
    yield engine
    engine.dispose()
    with server.connect() as connection:
        connection.execute(sa.text(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)"))
    server.dispose()


@pytest.fixture
def engine(test_engine):
    reset_data(test_engine)
    return test_engine


@pytest.fixture
def run_id(engine) -> UUID:
    return start_run(engine)


@pytest.fixture(scope="session")
def source_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("source")
    write_dataset(
        generate_dataset(GeneratorSettings.from_yaml(CONFIG_DIR / "generator.yaml")), directory
    )
    return directory
