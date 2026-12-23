"""Conversation and run history routes: grouping, paging, detail, ownership."""

import uuid

from tests.agent.agent_helpers import LAST_MONTH, intent
from tests.fixtures.synthetic import SyntheticIds

REVENUE = intent(metric_keys=["revenue"], periods=LAST_MONTH)


def test_conversations_group_runs(ask, client, owner_headers, synthetic: SyntheticIds) -> None:
    conversation = str(uuid.uuid4())
    first, _ = ask(synthetic.a, "Revenue last month?", REVENUE, conversation_id=conversation)
    second, _ = ask(synthetic.a, "And by region?", REVENUE, conversation_id=conversation)
    alone, _ = ask(synthetic.a, "Something else", intent("unsupported"))
    assert first["conversation_id"] == second["conversation_id"] == conversation
    assert alone["conversation_id"] != conversation  # a new conversation was started

    response = client.get(f"/api/datasets/{synthetic.a}/conversations", headers=owner_headers)
    assert response.status_code == 200
    body = response.json()
    groups = {g["conversation_id"]: g for g in body["items"]}
    assert [r["question"] for r in groups[conversation]["runs"]] == [
        "Revenue last month?", "And by region?"]  # fmt: skip
    assert [r["question"] for r in groups[alone["conversation_id"]]["runs"]] == [
        "Something else"]  # fmt: skip
    # Newest conversation first.
    assert body["items"][0]["conversation_id"] == alone["conversation_id"]


def test_runs_paging_and_filters(ask, client, owner_headers, synthetic: SyntheticIds) -> None:
    for n in range(3):
        ask(synthetic.a, f"paging question {n}", intent("unsupported"))
    url = f"/api/datasets/{synthetic.a}/runs"
    page1 = client.get(url, params={"q": "paging question", "limit": 2}, headers=owner_headers)
    page2 = client.get(url, params={"q": "paging question", "limit": 2, "offset": 2},
                       headers=owner_headers).json()  # fmt: skip
    page1 = page1.json()
    assert page1["total"] == 3 and len(page1["items"]) == 2 and len(page2["items"]) == 1
    assert [r["question"] for r in page1["items"] + page2["items"]] == [
        "paging question 2", "paging question 1", "paging question 0"]  # fmt: skip
    failed = client.get(url, params={"status": "failed"}, headers=owner_headers).json()
    assert all(r["status"] == "failed" for r in failed["items"])
    route = client.get(url, params={"route": "unsupported", "q": "paging"}, headers=owner_headers)
    assert route.json()["total"] == 3
    assert client.get(url, params={"limit": 0}, headers=owner_headers).status_code == 422


def test_run_detail_has_steps_and_queries(ask, client, owner_headers, other_headers,
                                          synthetic: SyntheticIds) -> None:  # fmt: skip
    result, _ = ask(synthetic.a, "Revenue last month?", REVENUE)
    response = client.get(f"/api/runs/{result['run_id']}", headers=owner_headers)
    assert response.status_code == 200
    run = response.json()
    assert run["status"] == "succeeded" and run["route"] == "metric_lookup"
    assert [s["seq"] for s in run["steps"]] == list(range(1, len(run["steps"]) + 1))
    assert run["queries"] and all(q["validation_status"] == "passed" for q in run["queries"])
    assert run["verification"]["passed"] is True
    assert run["answer"]["answer"]["summary"] == result["answer"]["summary"]
    # Another user's run, an unknown run and another user's dataset history are 404.
    assert client.get(f"/api/runs/{result['run_id']}", headers=other_headers).status_code == 404
    assert client.get(f"/api/runs/{uuid.uuid4()}", headers=owner_headers).status_code == 404
    other = client.get(f"/api/datasets/{synthetic.a}/runs", headers=other_headers)
    assert other.status_code == 404
    other = client.get(f"/api/datasets/{synthetic.a}/conversations", headers=other_headers)
    assert other.status_code == 404
