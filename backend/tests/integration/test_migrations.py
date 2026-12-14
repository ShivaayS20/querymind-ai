"""The migration builds the full schema on an empty database."""

from collections.abc import Iterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.helpers import (
    BACKEND_DIR,
    create_empty_database,
    drop_database,
    role_urls,
    run_migrations,
    url_for_database,
)

EXPECTED_SCHEMAS = {"staging", "core", "analytics", "meta"}

EXPECTED_TABLES = {
    "core": {
        "customers",
        "products",
        "orders",
        "order_items",
        "payments",
        "refunds",
        "geo_regions",
    },
    "meta": {
        "users",
        "datasets",
        "dataset_files",
        "ingestion_jobs",
        "data_quality_issues",
        "metric_definitions",
        "audit_runs",
        "audit_steps",
        "audit_queries",
        "forecast_runs",
        "eval_runs",
        "eval_results",
    },
}


@pytest.fixture(scope="module")
def fresh_owner_url() -> Iterator[str]:
    """A brand-new empty database, migrated inside the test itself."""
    name = create_empty_database()
    try:
        yield url_for_database(role_urls()["owner"], name)
    finally:
        drop_database(name)


@pytest.fixture(scope="module")
def migrated(fresh_owner_url: str) -> Iterator:
    run_migrations(fresh_owner_url)
    engine = create_engine(fresh_owner_url, poolclass=NullPool)
    with engine.connect() as conn:
        yield conn
    engine.dispose()


def test_upgrade_on_empty_database_succeeds(migrated) -> None:
    version = migrated.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    head = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_current_head()
    assert version == head


def test_all_schemas_exist(migrated) -> None:
    rows = migrated.execute(
        text("SELECT nspname FROM pg_namespace WHERE nspname = ANY(:names)"),
        {"names": list(EXPECTED_SCHEMAS)},
    ).scalars()
    assert set(rows) == EXPECTED_SCHEMAS


@pytest.mark.parametrize("schema", sorted(EXPECTED_TABLES))
def test_every_expected_table_exists(migrated, schema: str) -> None:
    rows = migrated.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = :schema"),
        {"schema": schema},
    ).scalars()
    assert set(rows) == EXPECTED_TABLES[schema]


def test_every_object_is_owned_by_qm_owner(migrated) -> None:
    owners = migrated.execute(
        text(
            "SELECT DISTINCT pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname IN ('staging', 'core', 'analytics', 'meta')"
        )
    ).scalars()
    assert set(owners) == {"qm_owner"}


def test_geo_regions_has_27_states_in_5_regions(migrated) -> None:
    assert migrated.execute(text("SELECT count(*) FROM core.geo_regions")).scalar_one() == 27
    per_region = dict(
        migrated.execute(
            text("SELECT region_code, count(*) FROM core.geo_regions GROUP BY region_code")
        ).all()
    )
    assert per_region == {"N": 7, "NE": 9, "CO": 4, "SE": 4, "S": 3}
