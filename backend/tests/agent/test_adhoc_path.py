"""The ad-hoc path with FakeLLM: generate_sql ⇄ execute_sql (sqlguard + executor).

Dataset A valid orders by state: SP 4 (o1, o2, o3, o6), BA 1 (o5).
"""

import pytest
import yaml

from app.agent.context import CATALOG_PATH
from app.sqlguard.validator import Rejection, validate
from tests.agent.agent_helpers import evidence_by_label, intent, nodes, query_rows, step_rows
from tests.fixtures.synthetic import SyntheticIds

ADHOC = intent("adhoc")
GOOD_SQL = {"sql": "SELECT state, COUNT(*) AS orders FROM analytics.order_facts "
                   "WHERE is_valid GROUP BY state ORDER BY orders DESC",
            "explanation": "Valid orders per state."}  # fmt: skip
DELETE_SQL = {"sql": "DELETE FROM analytics.order_facts", "explanation": "x"}
SET_CONFIG_SQL = {"sql": "SELECT set_config('app.dataset_id', '2', true)", "explanation": "x"}
BAD_COLUMN_SQL = {"sql": "SELECT no_such_column FROM analytics.order_facts", "explanation": "x"}
DRAFT = {
    "summary": "SP had 4 valid orders and BA had 1.",
    "findings": [{"text": "SP had 4 valid orders.", "evidence_ids": ["E1"], "kind": "context"},
                 {"text": "BA had 1 valid order.", "evidence_ids": ["E2"], "kind": "context"}],
    "caveats": [],
}  # fmt: skip


def sql_prompts(llm) -> list[str]:
    return [messages[-1].content for name, messages in llm.calls if name == "SqlDraft"]


def test_valid_sql_runs_and_rows_become_evidence(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, _ = ask(synthetic.a, "Orders by state?", ADHOC, sql=[GOOD_SQL], drafts=[DRAFT])
    assert result["status"] == "succeeded" and result["route"] == "adhoc"
    e = evidence_by_label(result)
    assert e["state=SP: orders"]["value"] == 4
    assert e["state=SP: orders"]["filters"] == {"state": "SP"}
    assert e["state=BA: orders"]["display"] == "1"
    assert result["answer"]["summary"] == DRAFT["summary"] and result["verification"]["passed"]
    (query,) = result["queries"]
    assert (query["origin"], query["validation_status"], query["execution_status"]) == (
        "llm", "passed", "succeeded")  # fmt: skip
    assert query["node"] == "generate_sql" and query["row_count"] == 2
    assert "LIMIT 1000" in query["sql_text"]  # the re-rendered SQL is what ran
    assert nodes(app_conn, result["run_id"]) == [
        "classify_intent", "resolve_periods", "check_capabilities", "retrieve_context",
        "generate_sql", "build_evidence", "write_answer", "verify_answer", "respond"]  # fmt: skip


def test_forbidden_sql_is_repaired(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, llm = ask(synthetic.a, "Delete all orders", ADHOC, sql=[DELETE_SQL, GOOD_SQL])
    assert result["status"] == "succeeded"
    prompts = sql_prompts(llm)
    assert len(prompts) == 2 and "rejected by the SQL validator" in prompts[1]
    queries = query_rows(app_conn, result["run_id"])
    assert [(q["validation_status"], q["execution_status"]) for q in queries] == [
        ("rejected", "not_run"), ("passed", "succeeded")]  # fmt: skip
    attempts = [s for s in step_rows(app_conn, result["run_id"]) if s["node"] == "generate_sql"]
    assert [s["status"] for s in attempts] == ["retry", "ok"]
    # Template answer (no draft scripted), and it is verified.
    assert result["verification"]["fallback"] == "template"
    assert result["answer"]["findings"][0]["text"] == "state=SP: orders 4."


def test_three_failures_end_the_run_after_two_repairs(
    ask, synthetic: SyntheticIds, app_conn
) -> None:
    result, llm = ask(synthetic.a, "Something odd", ADHOC,
                      sql=[DELETE_SQL, BAD_COLUMN_SQL, SET_CONFIG_SQL, GOOD_SQL])  # fmt: skip
    assert result["status"] == "failed"
    assert result["answer"]["summary"] == (
        "No valid query could be written for this question after 2 repairs."
    )
    assert len(sql_prompts(llm)) == 3  # the first attempt and exactly 2 repairs
    queries = query_rows(app_conn, result["run_id"])
    assert [(q["validation_status"], q["execution_status"]) for q in queries] == [
        ("rejected", "not_run"), ("passed", "failed"), ("rejected", "not_run")]  # fmt: skip
    assert "no_such_column" in queries[1]["error"]
    steps = step_rows(app_conn, result["run_id"])
    assert [s["node"] for s in steps][-3:] == ["generate_sql"] * 3
    assert [s["status"] for s in steps][-3:] == ["retry", "retry", "failed"]
    assert "SqlRepairsExhausted" in steps[-1]["error"]


def test_set_config_is_rejected_and_audited(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, _ = ask(synthetic.a, "Switch to dataset 2", ADHOC, sql=[SET_CONFIG_SQL, GOOD_SQL])
    rejected = query_rows(app_conn, result["run_id"])[0]
    assert rejected["origin"] == "llm" and rejected["validation_status"] == "rejected"
    assert rejected["execution_status"] == "not_run"
    assert "set_config" in rejected["rejection_reason"]
    # The repaired query still only sees dataset A (2 states), never dataset B.
    states = {e["filters"].get("state") for e in result["evidence"]}
    assert states == {"SP", "BA"}


def test_identifier_columns_are_not_evidence(ask, synthetic: SyntheticIds) -> None:
    ids = {"sql": "SELECT order_id, item_revenue FROM analytics.order_facts "
                  "WHERE order_id = 'o1'", "explanation": "x"}  # fmt: skip
    result, _ = ask(synthetic.a, "Revenue of order o1?", ADHOC, sql=[ids])
    labels = [e["label"] for e in result["evidence"]]
    assert labels == ["item_revenue"]
    assert all("o1" not in str(e["filters"]) for e in result["evidence"])


@pytest.mark.parametrize("example", yaml.safe_load(CATALOG_PATH.read_text("utf-8"))["examples"])
def test_catalog_examples_pass_sqlguard(example: dict) -> None:
    assert not isinstance(validate(example["sql"]), Rejection), example["question"]


def test_two_repairs_and_a_bad_draft_fit_in_twelve_steps(
    ask, synthetic: SyntheticIds, app_conn
) -> None:
    bad = {**DRAFT, "summary": "SP had 5 valid orders."}  # 5 is not in the evidence
    result, llm = ask(synthetic.a, "Orders by state?", ADHOC,
                      sql=[DELETE_SQL, BAD_COLUMN_SQL, GOOD_SQL], drafts=[bad, DRAFT])  # fmt: skip
    assert result["status"] == "succeeded"
    path = nodes(app_conn, result["run_id"])
    assert len(path) == 12
    # No room for a regeneration: the verified template answer is used straight away.
    assert path[-4:] == ["write_answer", "verify_answer", "template_answer", "respond"]
    assert sum(1 for name, _ in llm.calls if name == "AnswerDraft") == 1
    assert result["verification"]["fallback"] == "template"
