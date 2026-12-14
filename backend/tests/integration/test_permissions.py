"""analyst_ro can read analytics views and nothing else (spec 5.1)."""

import psycopg.errors as pg
import pytest
from sqlalchemy import Connection, text

from tests.helpers import assert_pg_error

pytestmark = pytest.mark.usefixtures("probe_objects")


@pytest.mark.parametrize(
    "table",
    [
        "core.orders",
        "core.customers",
        "core.geo_regions",
        "staging.probe",
        "meta.datasets",
        "meta.users",
        "public.alembic_version",
    ],
)
def test_analyst_cannot_select_outside_analytics(analyst_conn: Connection, table: str) -> None:
    assert_pg_error(analyst_conn, f"SELECT * FROM {table}", pg.InsufficientPrivilege)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at) "
        "VALUES (1, 'x', 'x', 'delivered', now())",
        "INSERT INTO meta.users (email, password_hash) VALUES ('a@b.c', 'x')",
        "INSERT INTO staging.probe (x) VALUES (1)",
        "INSERT INTO public.alembic_version (version_num) VALUES ('x')",
    ],
)
def test_analyst_cannot_insert_anywhere(analyst_conn: Connection, sql: str) -> None:
    # Switch this transaction to read-write first, so the refusal proves the missing
    # privilege, not just the read-only default.
    analyst_conn.execute(text("SET TRANSACTION READ WRITE"))
    assert_pg_error(analyst_conn, sql, pg.InsufficientPrivilege)


def test_analyst_cannot_create_temp_table(analyst_conn: Connection) -> None:
    analyst_conn.execute(text("SET TRANSACTION READ WRITE"))
    assert_pg_error(analyst_conn, "CREATE TEMP TABLE t (x integer)", pg.InsufficientPrivilege)


def test_analyst_cannot_create_in_public(analyst_conn: Connection) -> None:
    analyst_conn.execute(text("SET TRANSACTION READ WRITE"))
    assert_pg_error(analyst_conn, "CREATE TABLE public.t (x integer)", pg.InsufficientPrivilege)


def test_analyst_cannot_call_set_config(analyst_conn: Connection) -> None:
    assert_pg_error(
        analyst_conn,
        "SELECT set_config('app.dataset_id', '2', false)",
        pg.InsufficientPrivilege,
    )


def test_analyst_can_select_analytics_views(analyst_conn: Connection) -> None:
    # Created by qm_owner after the migration: proves the default privileges work.
    assert analyst_conn.execute(text("SELECT x FROM analytics.probe_view")).scalar_one() == 1


def test_analyst_role_defaults(analyst_conn: Connection) -> None:
    def show(name: str) -> str:
        return analyst_conn.execute(text(f"SHOW {name}")).scalar_one()

    assert show("default_transaction_read_only") == "on"
    assert show("transaction_read_only") == "on"
    assert show("statement_timeout") == "5s"
    assert show("idle_in_transaction_session_timeout") == "10s"


def test_analyst_transactions_are_read_only_by_default(analyst_conn: Connection) -> None:
    assert_pg_error(analyst_conn, "CREATE TEMP TABLE t (x integer)", pg.ReadOnlySqlTransaction)


def test_app_rw_can_call_set_config(app_conn: Connection) -> None:
    value = app_conn.execute(text("SELECT set_config('app.dataset_id', '7', true)")).scalar_one()
    assert value == "7"


def test_app_rw_cannot_read_analytics_or_create_temp(connect_as) -> None:
    conn = connect_as("app")
    assert_pg_error(conn, "SELECT * FROM analytics.probe_view", pg.InsufficientPrivilege)
    conn.rollback()
    assert_pg_error(conn, "CREATE TEMP TABLE t (x integer)", pg.InsufficientPrivilege)


def test_no_role_is_superuser_or_bypasses_rls(owner_conn: Connection) -> None:
    rows = owner_conn.execute(
        text(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles "
            "WHERE rolname IN ('qm_owner', 'app_rw', 'analyst_ro')"
        )
    ).all()
    assert {r.rolname for r in rows} == {"qm_owner", "app_rw", "analyst_ro"}
    for row in rows:
        assert not row.rolsuper, row.rolname
        assert not row.rolbypassrls, row.rolname
        assert not row.rolcreaterole, row.rolname


def test_no_role_memberships(owner_conn: Connection) -> None:
    count = owner_conn.execute(
        text(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
            "WHERE r.rolname IN ('qm_owner', 'app_rw', 'analyst_ro')"
        )
    ).scalar_one()
    assert count == 0
