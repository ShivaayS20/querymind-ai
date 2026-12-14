"""As analyst_ro, through the analytics views, one dataset never sees another (spec 9.4)."""

import psycopg.errors as pg
import pytest
from sqlalchemy import Engine, text

from app.db import bind_dataset, checked_dataset_id, dataset_transaction
from tests.fixtures.synthetic import SyntheticIds
from tests.helpers import assert_pg_error

pytestmark = pytest.mark.usefixtures("synthetic")

VIEWS = ["order_facts", "order_line_facts", "payment_facts"]


@pytest.mark.parametrize("view", VIEWS)
def test_bound_to_a_returns_no_rows_of_b(analyst_conn, synthetic: SyntheticIds, view) -> None:
    bind_dataset(analyst_conn, synthetic.a)
    ids = analyst_conn.execute(text(f"SELECT DISTINCT dataset_id FROM analytics.{view}"))
    assert set(ids.scalars()) == {synthetic.a}
    leaked = analyst_conn.execute(
        text(f"SELECT count(*) FROM analytics.{view} WHERE dataset_id = :b"), {"b": synthetic.b}
    ).scalar_one()
    assert leaked == 0


@pytest.mark.parametrize("view", VIEWS)
def test_no_context_raises(analyst_conn, view) -> None:
    assert_pg_error(analyst_conn, f"SELECT count(*) FROM analytics.{view}", pg.UndefinedObject)


def test_set_config_to_switch_dataset_is_refused(analyst_conn, synthetic: SyntheticIds) -> None:
    bind_dataset(analyst_conn, synthetic.a)
    assert_pg_error(
        analyst_conn,
        f"SELECT set_config('app.dataset_id', '{synthetic.b}', true)",
        pg.InsufficientPrivilege,
    )


@pytest.mark.parametrize("table", ["core.orders", "core.order_items", "core.refunds"])
def test_direct_core_access_is_refused(analyst_conn, synthetic: SyntheticIds, table) -> None:
    bind_dataset(analyst_conn, synthetic.a)
    assert_pg_error(analyst_conn, f"SELECT * FROM {table}", pg.InsufficientPrivilege)


def test_dataset_transaction_helper_binds_and_is_read_only(
    synthetic: SyntheticIds,
) -> None:
    from app.db import analyst_engine

    engine: Engine = analyst_engine()
    with dataset_transaction(engine, synthetic.b, read_only=True) as conn:
        assert conn.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        ids = conn.execute(text("SELECT DISTINCT dataset_id FROM analytics.order_facts"))
        assert set(ids.scalars()) == {synthetic.b}
    with pytest.raises(ValueError), dataset_transaction(engine, synthetic.b):
        pass


@pytest.mark.parametrize("bad", [0, -1, "1", "1; DROP TABLE x", 1.0, True, None])
def test_dataset_id_must_be_a_positive_int(bad) -> None:
    with pytest.raises(ValueError):
        checked_dataset_id(bad)
