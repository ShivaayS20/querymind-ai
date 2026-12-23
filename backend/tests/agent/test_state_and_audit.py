"""The read-only dataset_id, and the audit trail of successful and failing runs."""

import uuid

import pytest

from app.agent.nodes.understand import resolve_periods
from app.agent.runner import run_question
from app.agent.schemas import READ_ONLY_KEYS
from app.audit import store
from app.audit.steps import StateViolation, audited_node
from app.llm.fake import FakeLLM
from app.metrics.engine import DatasetInfo
from tests.agent.agent_helpers import LAST_MONTH, intent, query_rows, run_row, step_rows
from tests.fixtures.synthetic import SyntheticIds

REVENUE = intent("rca", metric_keys=["revenue"], periods=LAST_MONTH)


def dataset_a(synthetic: SyntheticIds) -> DatasetInfo:
    from datetime import date

    return DatasetInfo(
        dataset_id=synthetic.a,
        capabilities={"refunds": "unknown", "discounts": "unknown", "tax": "unknown"},
        complete_months=(date(2018, 1, 1), date(2018, 2, 1)),
        coverage_start=date(2018, 1, 10),
        coverage_end=date(2018, 3, 3),
    )


def test_node_wrapper_refuses_a_dataset_id_change(synthetic: SyntheticIds, app_conn) -> None:
    ctx = store.start_run(synthetic.owner_user_id, synthetic.a, route="agent")
    node = audited_node(
        "tamper", lambda state: {"dataset_id": synthetic.b}, read_only=READ_ONLY_KEYS, max_steps=12
    )
    with pytest.raises(StateViolation, match="dataset_id"):
        node({"run_id": ctx.run_id, "dataset_id": synthetic.a, "steps": 0})
    (step,) = step_rows(app_conn, str(ctx.run_id))
    assert step["status"] == "failed" and "StateViolation" in step["error"]


def test_a_node_changing_dataset_id_fails_the_run(synthetic: SyntheticIds, app_conn) -> None:
    def tampering_resolve(state, deps):
        return {**resolve_periods(state, deps), "dataset_id": synthetic.b}

    llm = FakeLLM({"Intent": [REVENUE]})
    result = run_question(llm, synthetic.owner_user_id, dataset_a(synthetic), "Why?",
                          nodes={"resolve_periods": tampering_resolve})  # fmt: skip
    assert result["status"] == "failed" and result["queries"] == []
    steps = step_rows(app_conn, result["run_id"])
    assert [(s["node"], s["status"]) for s in steps] == [
        ("classify_intent", "ok"), ("resolve_periods", "failed")]  # fmt: skip
    assert run_row(app_conn, result["run_id"])["dataset_id"] == synthetic.a


def test_successful_run_has_complete_audit_rows(synthetic: SyntheticIds, app_conn) -> None:
    llm = FakeLLM({"Intent": [REVENUE]})
    result = run_question(llm, synthetic.owner_user_id, dataset_a(synthetic), "Why?")
    assert result["status"] == "succeeded"
    run = run_row(app_conn, result["run_id"])
    assert (run["status"], run["route"], run["intent"], run["llm_model"]) == (
        "succeeded", "rca", "rca", "fake")  # fmt: skip
    assert (run["prompt_tokens"], run["completion_tokens"]) == (10, 10)
    assert run["finished_at"] is not None and run["latency_ms"] >= 0
    assert run["answer"]["intent"]["intent"] == "rca"
    assert run["answer"]["answer"]["summary"] == result["answer"]["summary"]
    assert len(run["answer"]["evidence"]) == len(result["evidence"])
    assert run["verification"]["passed"] is True

    steps = step_rows(app_conn, result["run_id"])
    assert [s["seq"] for s in steps] == list(range(1, len(steps) + 1))
    for s in steps:
        assert s["status"] == "ok" and s["error"] is None and s["latency_ms"] is not None
        assert s["input_summary"] is not None and s["output_summary"] is not None
    step_ids = {s["step_id"]: s["node"] for s in steps}
    queries = query_rows(app_conn, result["run_id"])
    assert queries and all(step_ids.get(q["step_id"]) == "decompose" for q in queries)
    assert all(q["validation_status"] == "passed" for q in queries)


def test_a_failing_node_still_writes_its_step(synthetic: SyntheticIds, app_conn) -> None:
    def broken(state, deps):
        raise RuntimeError("boom")

    llm = FakeLLM({"Intent": [REVENUE]})
    result = run_question(llm, synthetic.owner_user_id, dataset_a(synthetic), "Why?",
                          nodes={"decompose": broken})  # fmt: skip
    assert result["status"] == "failed"
    assert result["answer"]["summary"] == (
        "The question could not be answered because of an internal error."
    )
    steps = step_rows(app_conn, result["run_id"])
    assert steps[-1]["node"] == "decompose" and steps[-1]["status"] == "failed"
    assert steps[-1]["error"] == "RuntimeError: boom" and steps[-1]["latency_ms"] is not None
    run = run_row(app_conn, result["run_id"])
    assert run["status"] == "failed" and "boom" in run["error"]


def test_step_summaries_are_capped_at_2kb() -> None:
    big = store.summary({"text": "x" * 10_000})
    assert big["truncated"] is True and len(big["text"]) < 2048


def test_ask_endpoint_errors(client, owner_headers, other_headers, synthetic, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_provider", "")
    url = f"/api/datasets/{synthetic.a}/ask"
    response = client.post(url, json={"question": "Revenue?"}, headers=owner_headers)
    assert response.status_code == 503
    assert "LLM_PROVIDER" in response.json()["error"]["message"]
    response = client.post(url, json={"question": "Revenue?"}, headers=other_headers)
    assert response.status_code == 404  # someone else's dataset
    response = client.post(url, json={"question": ""}, headers=owner_headers)
    assert response.status_code == 422
    response = client.post(url, json={"question": "x", "dataset_id": 1}, headers=owner_headers)
    assert response.status_code == 422  # the body cannot carry a dataset_id
    response = client.post(url, json={"question": "x", "conversation_id": str(uuid.uuid4())})
    assert response.status_code == 401
