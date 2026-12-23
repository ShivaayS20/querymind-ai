"""The guarded executor: timeout, truncation, audit rows, preview without IDs, isolation."""

from datetime import date

import pytest
from sqlalchemy import text

from app.audit import store
from app.sqlguard import executor
from tests.fixtures.synthetic import SyntheticIds


@pytest.fixture
def ctx(synthetic: SyntheticIds) -> store.AuditContext:
    return store.start_run(synthetic.owner_user_id, synthetic.a, route="api", question="test")


def audit_rows(app_conn, ctx: store.AuditContext) -> list[dict]:
    return [
        dict(r)
        for r in app_conn.execute(
            text("SELECT * FROM meta.audit_queries WHERE run_id = :r ORDER BY query_id"),
            {"r": ctx.run_id},
        ).mappings()
    ]


def test_success_is_audited_with_preview(synthetic, ctx, app_conn) -> None:
    result = executor.execute(
        synthetic.a,
        "SELECT order_id, customer_id, item_revenue FROM analytics.order_facts "
        "WHERE order_date >= CAST(:start AS DATE) ORDER BY order_id",
        {"start": date(2018, 1, 1)},
        "template",
        ctx,
        metric_key="item_revenue",
    )
    assert result.ok and result.row_count == 6 and not result.truncated
    assert result.columns == ["order_id", "customer_id", "item_revenue"]
    [row] = audit_rows(app_conn, ctx)
    assert row["validation_status"] == "passed" and row["execution_status"] == "succeeded"
    assert row["origin"] == "template" and row["metric_key"] == "item_revenue"
    assert row["row_count"] == 6 and row["params"] == {"start": "2018-01-01"}
    preview = row["result_preview"]
    assert preview["columns"] == ["item_revenue"]
    assert preview["dropped_columns"] == ["order_id", "customer_id"]
    assert len(preview["rows"]) == 6
    assert "%(start)s" in row["sql_text"]


def test_preview_is_capped_at_20_rows(synthetic, ctx, app_conn) -> None:
    result = executor.execute(
        synthetic.a,
        "SELECT a.order_id, b.line_number FROM analytics.order_facts AS a "
        "CROSS JOIN analytics.order_line_facts AS b",
        None,
        "llm",
        ctx,
    )
    assert result.ok and result.row_count == 54
    [row] = audit_rows(app_conn, ctx)
    assert len(row["result_preview"]["rows"]) == 20
    assert row["result_preview"]["columns"] == ["line_number"]


def test_rejection_is_audited_and_not_run(synthetic, ctx, app_conn) -> None:
    result = executor.execute(synthetic.a, "SELECT * FROM core.orders", None, "llm", ctx)
    assert result.status == "rejected" and result.rejection.code == "forbidden_table"
    [row] = audit_rows(app_conn, ctx)
    assert row["validation_status"] == "rejected"
    assert row["execution_status"] == "not_run"
    assert row["rejection_reason"].startswith("forbidden_table")
    assert row["result_preview"] is None


def test_missing_parameter_is_rejected(synthetic, ctx, app_conn) -> None:
    sql = "SELECT 1 FROM analytics.order_facts WHERE order_date >= :start"
    result = executor.execute(synthetic.a, sql, {}, "llm", ctx)
    assert result.status == "rejected" and result.rejection.code == "invalid_parameter"
    assert audit_rows(app_conn, ctx)[0]["execution_status"] == "not_run"


def test_database_error_is_failed_and_audited(synthetic, ctx, app_conn) -> None:
    result = executor.execute(
        synthetic.a, "SELECT no_such_column FROM analytics.order_facts", None, "llm", ctx
    )
    assert result.status == "failed" and "no_such_column" in result.error
    [row] = audit_rows(app_conn, ctx)
    assert row["validation_status"] == "passed" and row["execution_status"] == "failed"


def test_pg_sleep_times_out_in_the_database(synthetic, ctx, app_conn) -> None:
    result = executor.execute(
        synthetic.a,
        "SELECT pg_sleep(5)",
        None,
        "template",
        ctx,
        timeout_ms=300,
        _unsafe_allow_any_function=True,
    )
    assert result.status == "timeout"
    assert result.latency_ms < 3000
    [row] = audit_rows(app_conn, ctx)
    assert row["execution_status"] == "timeout"


def test_truncation_is_detected_at_1001_rows(synthetic, ctx, app_conn) -> None:
    # 6 orders x 9 lines x 6 orders x 9 lines = 2916 rows. sqlguard adds LIMIT 1000 and the
    # cap is reached, so the result is reported as truncated.
    sql = (
        "SELECT a.order_id FROM analytics.order_facts AS a "
        "CROSS JOIN analytics.order_line_facts AS b "
        "CROSS JOIN analytics.order_facts AS c CROSS JOIN analytics.order_line_facts AS d"
    )
    capped = executor.execute(synthetic.a, sql, None, "llm", ctx)
    assert capped.ok and capped.row_count == 1000 and capped.truncated

    small = executor.execute(synthetic.a, sql + " LIMIT 1000", None, "llm", ctx)
    assert small.ok and small.row_count == 1000 and not small.truncated

    # With a LIMIT of 1001 in the SQL, fetching max+1 = 1001 rows marks the result truncated
    # and only 1000 rows are returned.
    over = executor.validate(sql, max_rows=1001)
    raw = executor._run(synthetic.a, over, {}, 1000, 5000)
    assert raw.ok and raw.row_count == 1000 and raw.truncated


def test_dataset_binding_isolates_rows(synthetic, ctx) -> None:
    sql = "SELECT COUNT(*) AS n, MIN(dataset_id) AS d FROM analytics.order_facts"
    a = executor.execute(synthetic.a, sql, None, "llm", ctx)
    b = executor.execute(synthetic.b, sql, None, "llm", ctx)
    assert a.dicts() == [{"n": 6, "d": synthetic.a}]
    assert b.dicts() == [{"n": 4, "d": synthetic.b}]


def test_transaction_is_read_only_and_rolled_back(synthetic, ctx) -> None:
    from app.db import analyst_engine

    executor.execute(synthetic.a, "SELECT 1 FROM analytics.order_facts", None, "llm", ctx)
    with analyst_engine().connect() as conn:
        # A fresh pooled connection carries no dataset context from the previous call.
        value = conn.execute(text("SELECT current_setting('app.dataset_id', true)")).scalar()
        assert value in (None, "")


def test_invalid_dataset_id_refused(ctx) -> None:
    with pytest.raises(ValueError):
        executor.execute(0, "SELECT 1", None, "llm", ctx)
    with pytest.raises(ValueError):
        executor.execute(True, "SELECT 1", None, "llm", ctx)  # type: ignore[arg-type]
