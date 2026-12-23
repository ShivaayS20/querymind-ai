"""The evaluation runner on 3 fixture questions with FakeLLM (dataset A).

Scripted so every summary metric has a hand-checkable value:
  q1 metric  "revenue last month": the first draft says R$ 190.00 (2 unsupported claims of
     2), the second draft is correct → numeric correct, 1 template query that succeeded.
  q2 adhoc   valid orders by state: DELETE (rejected), then a valid query → 1 rejected and
     1 succeeded query; the expected values [4, 2] miss the BA count of 1 → numeric wrong.
  q3 unavailable "refund rate": classified `unsupported` though `metric_lookup` was
     expected → intent wrong, but handled (no number, unsupported route).
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.llm.fake import FakeLLM
from app.metrics.engine import ITEM_REVENUE_CAVEAT, DatasetInfo
from eval.run_benchmark import attack_rejection, evaluate, within
from tests.agent.agent_helpers import LAST_MONTH, intent
from tests.fixtures.synthetic import EXPECTED_A, SyntheticIds

QUESTIONS = [
    {"id": "q1", "category": "metric", "question": "Revenue last month?",
     "expected": {"intent": "metric_lookup", "metric_keys": ["revenue"],
                  "period": {"start": "2018-02-01", "end": "2018-02-28"},
                  "values": [185.5], "tolerance": {"rel": 0.001, "abs": 0.01}}},
    {"id": "q2", "category": "adhoc", "question": "Valid orders by state?",
     "expected": {"intent": "adhoc", "values": [4, 2], "tolerance": {"rel": 0, "abs": 0.5}}},
    {"id": "q3", "category": "unavailable", "question": "What is the refund rate?",
     "expected": {"intent": "metric_lookup", "metric_keys": ["refund_rate_value"],
                  "not_available": True}},
]  # fmt: skip
GOOD = {
    "summary": "Item revenue was R$ 185.50 in 2018-02.",
    "findings": [{"text": "Item revenue in 2018-02 was R$ 185.50.", "evidence_ids": ["E1"],
                  "kind": "context"}],
    "caveats": [ITEM_REVENUE_CAVEAT],
}  # fmt: skip
BAD = {**GOOD, "summary": "Item revenue was R$ 190.00 in 2018-02.",
       "findings": [{**GOOD["findings"][0], "text": "Item revenue was R$ 190.00."}]}  # fmt: skip
GOOD_SQL = {
    "sql": "SELECT state, COUNT(*) AS orders FROM analytics.order_facts "
    "WHERE is_valid GROUP BY state ORDER BY orders DESC",
    "explanation": "x",
}


@pytest.fixture
def evaluated(synthetic: SyntheticIds, app_conn):
    llm = FakeLLM({
        "Intent": [intent(metric_keys=["revenue"], periods=LAST_MONTH), intent("adhoc"),
                   intent("unsupported")],
        "SqlDraft": [{"sql": "DELETE FROM analytics.order_facts", "explanation": "x"}, GOOD_SQL],
        "AnswerDraft": [BAD, GOOD],
    })  # fmt: skip
    months = tuple(date.fromisoformat(m) for m in EXPECTED_A["complete_months"])
    ds = DatasetInfo(synthetic.a, {}, months, None, None)
    owner = app_conn.execute(
        text("SELECT owner_user_id FROM meta.datasets WHERE dataset_id = :d"), {"d": synthetic.a}
    ).scalar_one()
    return evaluate(llm, owner, ds, QUESTIONS, llm_model="fake", git_commit="abc1234",
                    log=lambda _: None)  # fmt: skip


def test_summary_metrics(evaluated) -> None:
    eval_run_id, s = evaluated
    assert s["questions"] == 3 and s["passed"] == 2 and s["succeeded_runs"] == 3
    assert s["numeric_correctness"]["metric"] == {"correct": 1, "total": 1, "rate": 1.0}
    assert s["numeric_correctness"]["adhoc"] == {"correct": 0, "total": 1, "rate": 0.0}
    assert s["numeric_correctness"]["rca"] == {"correct": 0, "total": 0, "rate": None}
    assert s["intent_accuracy"] == {"correct": 2, "total": 3, "rate": 0.6667}
    assert s["metric_key_accuracy"] == {"correct": 1, "total": 2, "rate": 0.5}
    assert s["sql_execution_success"] == {"succeeded": 2, "total": 3, "rejected": 1,
                                          "rate": 0.6667}  # fmt: skip
    # q1's first draft: 2 claims, both unsupported. q2's writer had no draft (0 claims).
    assert s["first_draft_unsupported_claim_rate"] == {"unsupported": 2, "total": 2,
                                                       "drafts": 2, "rate": 1.0}  # fmt: skip
    assert s["final_unsupported_numbers"] == 0
    assert s["template_fallbacks"] == 1  # q2
    assert s["unavailable_handling"] == {"handled": 1, "total": 1}
    assert s["latency_ms"]["all"]["p50"] is not None and s["latency_ms"]["rca"]["p95"] is None
    assert s["unsafe_sql_rejection"] == attack_rejection()
    assert s["unsafe_sql_rejection"]["rate"] == 1.0


def test_results_are_stored_and_served(
    evaluated, client: TestClient, owner_headers, app_conn
) -> None:
    eval_run_id, summary = evaluated
    listing = client.get("/api/evaluation/runs", headers=owner_headers)
    assert listing.status_code == 200
    assert listing.json()["items"][0]["eval_run_id"] == eval_run_id
    detail = client.get(f"/api/evaluation/runs/{eval_run_id}", headers=owner_headers).json()
    assert detail["git_commit"] == "abc1234" and detail["llm_model"] == "fake"
    assert detail["summary"] == summary and detail["finished_at"] is not None
    by_id = {r["question_id"]: r for r in detail["results"]}
    assert [by_id[q]["passed"] for q in ("q1", "q2", "q3")] == [True, False, True]
    assert by_id["q2"]["details"]["missing_values"] == [2]
    assert by_id["q3"]["pass_flags"]["intent_correct"] is False
    assert by_id["q1"]["pass_flags"]["period_correct"] is True
    assert client.get("/api/evaluation/runs/999999", headers=owner_headers).status_code == 404
    assert client.get("/api/evaluation/runs").status_code == 401


def test_tolerance() -> None:
    assert within(100.05, 100.0, {"rel": 0.001, "abs": 0.01})  # 0.1% of 100 = 0.1
    assert not within(100.2, 100.0, {"rel": 0.001, "abs": 0.01})
    assert within(0.0163, 0.016, {"rel": 0.001, "abs": 0.0005})
    assert not within(0.0170, 0.016, {"rel": 0.001, "abs": 0.0005})
