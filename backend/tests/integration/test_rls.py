"""Forced row-level security isolates datasets for app_rw (spec 9.4)."""

import psycopg.errors as pg
import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.helpers import (
    add_customer,
    add_order,
    assert_pg_error,
    bind_dataset,
    create_dataset,
)

RLS_TABLES = ["customers", "products", "orders", "order_items", "payments", "refunds"]


@pytest.fixture
def two_datasets(app_conn: Connection) -> tuple[int, int]:
    """Dataset A has orders a1 and a2; dataset B has order b1."""
    ds_a = create_dataset(app_conn, "A")
    ds_b = create_dataset(app_conn, "B")
    add_customer(app_conn, ds_a, "ca")
    add_order(app_conn, ds_a, "a1", "ca")
    add_order(app_conn, ds_a, "a2", "ca")
    add_customer(app_conn, ds_b, "cb")
    add_order(app_conn, ds_b, "b1", "cb")
    return ds_a, ds_b


@pytest.mark.parametrize("table", RLS_TABLES)
def test_query_without_dataset_context_raises(connect_as, table: str) -> None:
    conn = connect_as("app")
    assert_pg_error(conn, f"SELECT count(*) FROM core.{table}", pg.UndefinedObject)


def test_query_after_context_was_reset_still_fails_closed(connect_as) -> None:
    # After a SET LOCAL ends, the setting exists but is empty: the cast must still fail.
    conn = connect_as("app")
    bind_dataset(conn, 1)
    conn.rollback()
    with pytest.raises(DBAPIError):
        conn.execute(text("SELECT count(*) FROM core.orders"))


def test_bound_dataset_sees_only_its_own_rows(
    app_conn: Connection, two_datasets: tuple[int, int]
) -> None:
    ds_a, ds_b = two_datasets
    bind_dataset(app_conn, ds_a)
    orders = app_conn.execute(text("SELECT order_id FROM core.orders ORDER BY 1")).scalars()
    assert list(orders) == ["a1", "a2"]
    customers = app_conn.execute(text("SELECT customer_id FROM core.customers")).scalars()
    assert list(customers) == ["ca"]


def test_rows_of_other_dataset_are_invisible_even_when_asked_for(
    app_conn: Connection, two_datasets: tuple[int, int]
) -> None:
    ds_a, ds_b = two_datasets
    bind_dataset(app_conn, ds_a)
    count = app_conn.execute(
        text("SELECT count(*) FROM core.orders WHERE dataset_id = :ds"), {"ds": ds_b}
    ).scalar_one()
    assert count == 0


def test_update_and_delete_cannot_touch_other_dataset(
    app_conn: Connection, two_datasets: tuple[int, int]
) -> None:
    ds_a, ds_b = two_datasets
    bind_dataset(app_conn, ds_a)
    updated = app_conn.execute(
        text("UPDATE core.orders SET status = 'canceled' WHERE order_id = 'b1'")
    ).rowcount
    deleted = app_conn.execute(text("DELETE FROM core.orders WHERE order_id = 'b1'")).rowcount
    assert (updated, deleted) == (0, 0)

    bind_dataset(app_conn, ds_b)
    status = app_conn.execute(
        text("SELECT status FROM core.orders WHERE order_id = 'b1'")
    ).scalar_one()
    assert status == "delivered"


def test_insert_with_other_dataset_id_fails_with_check(
    app_conn: Connection, two_datasets: tuple[int, int]
) -> None:
    ds_a, ds_b = two_datasets
    bind_dataset(app_conn, ds_a)
    exc = assert_pg_error(
        app_conn,
        "INSERT INTO core.customers (dataset_id, customer_id) VALUES (:ds, 'intruder')",
        pg.InsufficientPrivilege,
        {"ds": ds_b},
    )
    assert "row-level security" in str(exc.orig)


def test_update_moving_row_to_other_dataset_fails_with_check(
    app_conn: Connection, two_datasets: tuple[int, int]
) -> None:
    ds_a, ds_b = two_datasets
    bind_dataset(app_conn, ds_a)
    assert_pg_error(
        app_conn,
        "UPDATE core.customers SET dataset_id = :ds WHERE customer_id = 'ca'",
        pg.InsufficientPrivilege,
        {"ds": ds_b},
    )


def test_rls_is_enabled_and_forced_on_every_core_table(owner_conn: Connection) -> None:
    rows = owner_conn.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'core' AND c.relkind = 'r'"
        )
    ).all()
    flags = {r.relname: (r.relrowsecurity, r.relforcerowsecurity) for r in rows}
    for table in RLS_TABLES:
        assert flags[table] == (True, True), table
    assert flags["geo_regions"] == (False, False)


def test_rls_also_applies_to_the_owner(connect_as) -> None:
    # FORCE ROW LEVEL SECURITY: even qm_owner is filtered (and fails closed without context).
    conn = connect_as("owner")
    assert_pg_error(conn, "SELECT count(*) FROM core.orders", pg.UndefinedObject)
