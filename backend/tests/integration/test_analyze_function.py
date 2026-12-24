"""meta.analyze_ingestion_tables(): app_rw may refresh statistics; nobody else may call it."""

from psycopg import errors
from sqlalchemy import text

from tests.helpers import assert_pg_error


def test_app_rw_can_analyze_staging_and_core(app_conn) -> None:
    app_conn.execute(text("SELECT meta.analyze_ingestion_tables()"))
    analyzed = app_conn.execute(
        text(
            "SELECT count(*) FROM pg_stat_user_tables WHERE schemaname IN ('staging', 'core') "
            "AND last_analyze IS NOT NULL"
        )
    ).scalar_one()
    assert analyzed == 13


def test_analyst_cannot_call_it(analyst_conn) -> None:
    assert_pg_error(
        analyst_conn, "SELECT meta.analyze_ingestion_tables()", errors.InsufficientPrivilege
    )


def test_not_executable_by_public(owner_conn) -> None:
    acl = owner_conn.execute(
        text(
            "SELECT proacl::text, prosecdef FROM pg_proc "
            "WHERE oid = 'meta.analyze_ingestion_tables()'::regprocedure"
        )
    ).one()
    assert acl.prosecdef is True
    entries = acl.proacl.strip("{}").split(",")
    assert "app_rw=X/qm_owner" in entries
    assert not [e for e in entries if e.startswith("=")]  # no PUBLIC grant
