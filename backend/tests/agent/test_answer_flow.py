"""write_answer → verify_answer → regeneration → template answer (FakeLLM).

Dataset A, "revenue last month": one evidence item, E1 = Revenue 2018-02, R$ 185.50
(item revenue), and the item-revenue caveat.
"""

from app.metrics.engine import ITEM_REVENUE_CAVEAT
from tests.agent.agent_helpers import LAST_MONTH, intent, nodes, run_row
from tests.fixtures.synthetic import SyntheticIds

REVENUE = intent(metric_keys=["revenue"], periods=LAST_MONTH)
GOOD = {
    "summary": "Item revenue was R$ 185.50 in 2018-02.",
    "findings": [{"text": "Item revenue in 2018-02 was R$ 185.50.", "evidence_ids": ["E1"],
                  "kind": "context"}],
    "caveats": [ITEM_REVENUE_CAVEAT],
}  # fmt: skip
BAD = {  # 190.00 is not in the evidence
    "summary": "Item revenue was R$ 190.00 in 2018-02.",
    "findings": [{"text": "Item revenue in 2018-02 was R$ 190.00.", "evidence_ids": ["E1"],
                  "kind": "context"}],
    "caveats": [ITEM_REVENUE_CAVEAT],
}  # fmt: skip
CAUSAL = {**GOOD, "summary": "Item revenue was R$ 185.50 in 2018-02, due to February."}

TAIL = ["build_evidence", "write_answer", "verify_answer"]


def writer_prompts(llm) -> list[str]:
    return [messages[-1].content for name, messages in llm.calls if name == "AnswerDraft"]


def test_a_good_draft_is_delivered(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, llm = ask(synthetic.a, "Revenue last month?", REVENUE, drafts=[GOOD])
    assert result["answer"]["summary"] == GOOD["summary"]
    assert result["verification"]["passed"] and result["verification"]["fallback"] is None
    assert result["verification"]["claims_total"] == 2
    assert nodes(app_conn, result["run_id"])[-4:] == [*TAIL, "respond"]
    prompt = writer_prompts(llm)[0]
    assert '"display": "R$ 185.50"' in prompt and "item revenue" in prompt


def test_a_bad_draft_is_regenerated_with_the_errors(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, llm = ask(synthetic.a, "Revenue last month?", REVENUE, drafts=[BAD, GOOD])
    assert result["answer"]["summary"] == GOOD["summary"]
    first, second = result["verification"]["attempts"]
    assert not first["passed"] and second["passed"]
    assert {"where": "finding 1", "number": "R$ 190.00"} in first["unsupported_numbers"]
    assert "R$ 190.00 (finding 1)" in writer_prompts(llm)[1]  # the errors are fed back
    assert "check every other rule too" in writer_prompts(llm)[1]
    assert "check every other rule too" not in writer_prompts(llm)[0]
    assert nodes(app_conn, result["run_id"])[-6:] == [*TAIL, "write_answer", "verify_answer",
                                                      "respond"]  # fmt: skip


def test_two_bad_drafts_give_the_template_answer(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, _ = ask(synthetic.a, "Revenue last month?", REVENUE, drafts=[BAD, CAUSAL])
    answer = result["answer"]
    assert answer["summary"] == "Revenue in 2018-02: R$ 185.50 (item revenue)."
    assert answer["findings"][0]["evidence_ids"] == ["E1"]
    assert ITEM_REVENUE_CAVEAT in answer["caveats"]
    verification = result["verification"]
    assert verification["passed"] and verification["fallback"] == "template"
    assert [a["passed"] for a in verification["attempts"]] == [False, False, True]
    assert 'causal wording is not allowed: "due to"' in verification["attempts"][1]["errors"]
    assert nodes(app_conn, result["run_id"])[-3:] == ["verify_answer", "template_answer",
                                                      "respond"]  # fmt: skip
    # The verification result is stored with the run.
    stored = run_row(app_conn, result["run_id"])["verification"]
    assert stored["fallback"] == "template" and len(stored["attempts"]) == 3


def test_invalid_writer_output_falls_back_to_the_template(ask, synthetic: SyntheticIds) -> None:
    result, _ = ask(synthetic.a, "Revenue last month?", REVENUE,
                    drafts=["not json", "still not json", "{", "nope"])  # fmt: skip
    assert result["status"] == "succeeded"
    assert result["verification"]["fallback"] == "template"
    assert "writer returned no usable answer" in result["verification"]["attempts"][0]["errors"][0]


def test_code_caveats_are_always_delivered(ask, synthetic: SyntheticIds) -> None:
    # The writer dropped the caveat; the answer passes the checks and still carries it.
    no_caveat = {**GOOD, "caveats": []}
    result, _ = ask(synthetic.a, "Revenue last month?", REVENUE, drafts=[no_caveat])
    assert result["verification"]["passed"] and result["verification"]["fallback"] is None
    assert result["answer"]["caveats"] == [ITEM_REVENUE_CAVEAT]


def test_not_available_metric_answer_has_no_number(ask, synthetic: SyntheticIds) -> None:
    refund = intent(metric_keys=["refund_rate_value"], periods=LAST_MONTH)
    with_number = {
        "summary": "The refund rate is 0.0%.",
        "findings": [{"text": "The refund rate is 0.0%.", "evidence_ids": ["E1"],
                      "kind": "caveat"}],
        "caveats": [],
    }  # fmt: skip
    result, _ = ask(synthetic.a, "What is the refund rate?", refund,
                    drafts=[with_number, with_number])  # fmt: skip
    errors = result["verification"]["attempts"][0]["errors"]
    assert "finding 1 gives a number for a metric that is not available" in errors
    assert result["verification"]["fallback"] == "template"
    assert result["answer"]["summary"].startswith("Refund rate (value) is not available")
