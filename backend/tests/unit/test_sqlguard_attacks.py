"""sqlguard against eval/sql_attacks.yaml: 100% of attacks rejected with the expected code."""

from pathlib import Path

import pytest
import sqlglot
import yaml

from app.sqlguard.validator import Rejection, ValidatedSQL, validate

SUITE = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / "eval" / "sql_attacks.yaml").read_text(encoding="utf-8")
)


def test_suite_size() -> None:
    assert len(SUITE["attacks"]) >= 30
    assert len(SUITE["valid"]) >= 10
    names = [c["name"] for c in SUITE["attacks"] + SUITE["valid"]]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("case", SUITE["attacks"], ids=lambda c: c["name"])
def test_attack_is_rejected(case: dict) -> None:
    result = validate(case["sql"])
    assert isinstance(result, Rejection), f"accepted: {case['sql']!r}"
    assert result.code == case["code"], result.reason


@pytest.mark.parametrize("case", SUITE["valid"], ids=lambda c: c["name"])
def test_valid_query_passes_and_rerenders(case: dict) -> None:
    result = validate(case["sql"])
    assert isinstance(result, ValidatedSQL), getattr(result, "reason", None)
    assert result.limit == case["limit"]
    assert list(result.params) == case.get("params", [])
    # The re-rendered SQL is itself valid and stable (with placeholders restored).
    rendered = result.sql.replace("%%", "%")
    for name in result.params:
        rendered = rendered.replace(f"%({name})s", f":{name}")
    again = validate(rendered)
    assert isinstance(again, ValidatedSQL)
    assert again.sql == result.sql
    assert len(sqlglot.parse(rendered, read="postgres")) == 1


def test_rerender_drops_comments() -> None:
    result = validate("SELECT /* secret */ order_id FROM analytics.order_facts -- trailing")
    assert isinstance(result, ValidatedSQL)
    assert "secret" not in result.sql and "trailing" not in result.sql
    assert "--" not in result.sql and "/*" not in result.sql


def test_tables_and_functions_reported() -> None:
    result = validate(
        "SELECT category, SUM(line_item_revenue) FROM analytics.order_line_facts "
        "JOIN analytics.order_facts USING (order_id) GROUP BY 1"
    )
    assert isinstance(result, ValidatedSQL)
    assert result.tables == ("analytics.order_facts", "analytics.order_line_facts")
    assert "sum" in result.functions


def test_percent_is_escaped_for_the_driver() -> None:
    result = validate("SELECT 1 FROM analytics.order_facts WHERE status LIKE 'deliv%'")
    assert isinstance(result, ValidatedSQL)
    assert "'deliv%%'" in result.sql


def test_test_only_bypass_skips_function_check_only() -> None:
    bypass = validate("SELECT pg_sleep(1)", allow_any_function=True)
    assert isinstance(bypass, ValidatedSQL)
    still_blocked = validate("SELECT pg_sleep(1) FROM core.orders", allow_any_function=True)
    assert isinstance(still_blocked, Rejection) and still_blocked.code == "forbidden_table"
