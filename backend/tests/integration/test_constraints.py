"""Database constraints reject bad rows; is_valid is generated from status."""

import psycopg.errors as pg
import pytest
from sqlalchemy import Connection, text

from tests.helpers import (
    add_customer,
    add_order,
    add_product,
    assert_pg_error,
    bind_dataset,
    create_dataset,
)


@pytest.fixture
def seeded(app_conn: Connection) -> int:
    """One dataset with customer c1, delivered order o1 and product p1 (bound for RLS)."""
    dataset_id = create_dataset(app_conn)
    add_customer(app_conn, dataset_id, "c1")
    add_order(app_conn, dataset_id, "o1", "c1")
    add_product(app_conn, dataset_id, "p1")
    bind_dataset(app_conn, dataset_id)
    return dataset_id


ITEM_SQL = (
    "INSERT INTO core.order_items "
    "(dataset_id, order_id, line_number, product_id, quantity, unit_price, shipping_amount) "
    "VALUES (:ds, :oid, 1, 'p1', :qty, :price, 0)"
)


def test_valid_order_item_is_accepted(app_conn: Connection, seeded: int) -> None:
    app_conn.execute(text(ITEM_SQL), {"ds": seeded, "oid": "o1", "qty": 1, "price": "10.00"})
    count = app_conn.execute(text("SELECT count(*) FROM core.order_items")).scalar_one()
    assert count == 1


def test_negative_unit_price_is_rejected(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn,
        ITEM_SQL,
        pg.CheckViolation,
        {"ds": seeded, "oid": "o1", "qty": 1, "price": "-0.01"},
    )


def test_zero_quantity_is_rejected(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn, ITEM_SQL, pg.CheckViolation, {"ds": seeded, "oid": "o1", "qty": 0, "price": "1"}
    )


def test_invalid_status_is_rejected(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn,
        "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at) "
        "VALUES (:ds, 'o2', 'c1', 'lost', now())",
        pg.CheckViolation,
        {"ds": seeded},
    )


def test_order_item_without_order_is_rejected(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn,
        ITEM_SQL,
        pg.ForeignKeyViolation,
        {"ds": seeded, "oid": "does-not-exist", "qty": 1, "price": "1"},
    )


def test_order_without_customer_is_rejected(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn,
        "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at) "
        "VALUES (:ds, 'o2', 'nobody', 'delivered', now())",
        pg.ForeignKeyViolation,
        {"ds": seeded},
    )


def test_refund_amount_must_be_positive(app_conn: Connection, seeded: int) -> None:
    assert_pg_error(
        app_conn,
        "INSERT INTO core.refunds (dataset_id, refund_id, order_id, refunded_at, amount) "
        "VALUES (:ds, 'r1', 'o1', now(), 0)",
        pg.CheckViolation,
        {"ds": seeded},
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("created", True),
        ("approved", True),
        ("invoiced", True),
        ("processing", True),
        ("shipped", True),
        ("delivered", True),
        ("canceled", False),
        ("unavailable", False),
    ],
)
def test_is_valid_is_generated_from_status(
    app_conn: Connection, seeded: int, status: str, expected: bool
) -> None:
    add_order(app_conn, seeded, f"o-{status}", "c1", status=status)
    is_valid = app_conn.execute(
        text("SELECT is_valid FROM core.orders WHERE order_id = :oid"), {"oid": f"o-{status}"}
    ).scalar_one()
    assert is_valid is expected


def test_only_one_active_ingestion_job_per_dataset(app_conn: Connection, seeded: int) -> None:
    insert_job = "INSERT INTO meta.ingestion_jobs (dataset_id, status) VALUES (:ds, :status)"
    app_conn.execute(text(insert_job), {"ds": seeded, "status": "succeeded"})
    app_conn.execute(text(insert_job), {"ds": seeded, "status": "queued"})
    assert_pg_error(app_conn, insert_job, pg.UniqueViolation, {"ds": seeded, "status": "running"})
