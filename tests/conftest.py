from uuid import UUID

import pytest

from audit_monitor.config import CONFIG_DIR, DatabaseSettings, GeneratorSettings
from audit_monitor.database import reset_data, start_run, temporary_database
from audit_monitor.generator import generate_dataset, write_dataset


@pytest.fixture(scope="session")
def test_engine():
    """Engine of a separate database, so that tests never touch the development data."""
    with temporary_database(DatabaseSettings(), "audit_monitor_test") as engine:
        yield engine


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
