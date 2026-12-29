"""Routes, periods and capabilities through the graph, with FakeLLM."""

from app.agent.runner import run_question
from app.llm.fake import FakeLLM
from app.metrics.engine import ITEM_REVENUE_CAVEAT, DatasetInfo
from tests.agent.agent_helpers import (
    LAST_MONTH,
    evidence_by_label,
    intent,
    nodes,
    query_rows,
    run_row,
    step_rows,
)
from tests.fixtures.synthetic import SyntheticIds

# No AnswerDraft is scripted here, so both writer attempts fail and the verified template
# answer is delivered (the answer flow itself is tested in test_answer_flow.py).
FALLBACK = ["build_evidence", "write_answer", "verify_answer", "write_answer", "verify_answer",
            "template_answer", "respond"]  # fmt: skip
METRIC_PATH = ["classify_intent", "resolve_periods", "check_capabilities", "build_plan",
               "run_templates", *FALLBACK]  # fmt: skip


def test_metric_lookup_reaches_respond(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, _ = ask(synthetic.a, "AOV last month?", intent(metric_keys=["aov"], periods=LAST_MONTH))
    assert result["route"] == "metric_lookup"
    assert nodes(app_conn, result["run_id"]) == METRIC_PATH
    aov = evidence_by_label(result)["Average order value"]
    assert aov["value"] == 92.75 and aov["measure_used"] == "Item AOV"
    assert ITEM_REVENUE_CAVEAT in result["answer"]["caveats"]


def test_rca_reaches_respond_with_template_answer(ask, synthetic: SyntheticIds, app_conn) -> None:
    rca = intent("rca", metric_keys=["revenue"], periods=LAST_MONTH)
    result, _ = ask(synthetic.a, "Why did revenue change last month?", rca)
    assert result["route"] == "rca" and result["status"] == "succeeded"
    assert nodes(app_conn, result["run_id"]) == [
        "classify_intent", "resolve_periods", "check_capabilities", "build_plan", "decompose",
        *FALLBACK,
    ]  # fmt: skip
    answer = result["answer"]
    # Feb 2018 vs Jan 2018 (dataset A): 180.00 -> 185.50.
    assert "R$ 185.50" in answer["summary"] and "R$ 180.00" in answer["summary"]
    assert "R$ 5.50" in answer["summary"]
    by_id = {e["id"]: e for e in result["evidence"]}
    for finding in answer["findings"]:
        assert finding["evidence_ids"] and all(i in by_id for i in finding["evidence_ids"])
    garden = next(f for f in answer["findings"] if f["text"].startswith("garden (category)"))
    assert garden["kind"] == "contributor" and "R$ 140.00" in garden["text"]
    assert run_row(app_conn, result["run_id"])["verification"]["passed"] is True
    assert len(result["queries"]) == len(query_rows(app_conn, result["run_id"])) > 0
    assert {q["node"] for q in result["queries"]} == {"decompose"}


def test_rca_always_reports_drilldown_and_impact(ask, synthetic: SyntheticIds) -> None:
    # The writer mentions none of them; code adds all three, with evidence and the months.
    rca = intent("rca", metric_keys=["revenue"], periods=LAST_MONTH)
    draft = {
        "summary": "Item revenue changed in 2018-02, compared with 2018-01.",
        "findings": [{"text": "Item revenue is compared for both months.",
                      "evidence_ids": ["E1"], "kind": "change"}],
        "caveats": [],
    }  # fmt: skip
    result, llm = ask(synthetic.a, "Why did revenue change last month?", rca, drafts=[draft])
    assert result["verification"]["fallback"] is None
    drill, cancelled, refunds = result["answer"]["findings"][-3:]
    assert drill["text"].startswith("Within garden, by ") and drill["evidence_ids"]
    assert cancelled["text"] == (
        "Cancelled or unavailable orders: 1 (33.3% of orders placed) worth R$ 40.00 in 2018-02, "
        "against 0 (0.0%) worth R$ 0.00 in 2018-01."
    )
    assert len(cancelled["evidence_ids"]) == 6
    assert refunds["text"].startswith("Refund impact is not available")
    prompt = next(m[-1].content for name, m in llm.calls if name == "AnswerDraft")
    assert "Cancelled orders" not in prompt and "Refund impact" not in prompt


def test_unsupported_lists_available_metrics(ask, synthetic: SyntheticIds, app_conn) -> None:
    result, _ = ask(synthetic.a, "Delete the orders table", intent("unsupported"))
    assert result["route"] == "unsupported"
    assert "Revenue" in result["answer"]["summary"]
    assert "Refund rate (value)" not in result["answer"]["summary"]  # not available on A
    assert nodes(app_conn, result["run_id"]) == [
        "classify_intent", "resolve_periods", "check_capabilities", "respond"]  # fmt: skip
    assert query_rows(app_conn, result["run_id"]) == []


def test_forecast_reaches_respond(ask, synthetic: SyntheticIds, app_conn) -> None:
    # Dataset B never has a trained forecast (see test_ml_agent.py for the trained case).
    result, _ = ask(synthetic.b, "Revenue next month?", intent("forecast", metric_keys=["revenue"]))
    assert (
        result["route"] == "forecast"
        and "No forecast has been trained" in result["answer"]["summary"]
    )
    path = nodes(app_conn, result["run_id"])
    assert path[3:5] == ["load_ml_results", "build_evidence"] and path[-1] == "respond"


def test_rca_on_another_metric_is_unsupported(ask, synthetic: SyntheticIds) -> None:
    result, _ = ask(synthetic.a, "Why did AOV drop?", intent("rca", metric_keys=["aov"]))
    assert result["route"] == "unsupported"
    assert result["answer"]["summary"].startswith("Root-cause analysis covers revenue only.")


def test_refund_rate_on_olist_like_data_runs_no_query(
    ask, synthetic: SyntheticIds, app_conn
) -> None:
    refund = intent(metric_keys=["refund_rate_value"], periods=LAST_MONTH)
    result, _ = ask(synthetic.a, "What was the refund rate last month?", refund)
    assert result["status"] == "succeeded"
    item = evidence_by_label(result)["Refund rate (value)"]
    assert item["status"] == "not_available" and item["value"] is None
    assert item["display"] == "not available"
    assert result["answer"]["findings"][0]["kind"] == "caveat"
    assert query_rows(app_conn, result["run_id"]) == []


def test_partial_month_gets_a_warning_and_the_default(ask, synthetic: SyntheticIds) -> None:
    march = intent(metric_keys=["revenue"], periods={"current": {
        "kind": "explicit", "start": "2018-03-01", "end": "2018-03-31"}})  # fmt: skip
    result, _ = ask(synthetic.a, "Revenue in March 2018?", march)
    revenue = evidence_by_label(result)["Revenue"]
    assert revenue["period"]["current"] == {"start": "2018-02-01", "end": "2018-02-28"}
    assert any("2018-03" in c and "using 2018-02" in c for c in result["answer"]["caveats"])


def test_baseline_comparison_is_computed_in_code(ask, synthetic: SyntheticIds) -> None:
    compare = intent(metric_keys=["revenue"], periods={
        "current": {"kind": "latest"},
        "baseline": {"kind": "relative", "unit": "month", "offset": -2}})  # fmt: skip
    result, _ = ask(synthetic.a, "Revenue last month vs the month before?", compare)
    e = evidence_by_label(result)
    assert e["Revenue, baseline"]["value"] == 180.0
    assert e["Revenue, change vs baseline"]["value"] == 5.5
    assert e["Revenue, % change vs baseline"]["display"] == "3.1%"


def test_step_limit_is_enforced(synthetic: SyntheticIds, app_conn) -> None:
    llm = FakeLLM({"Intent": [intent(metric_keys=["revenue"], periods=LAST_MONTH)]})
    ds = DatasetInfo(synthetic.a, {}, (), None, None)
    result = run_question(llm, synthetic.owner_user_id, ds, "Revenue?", max_steps=3)
    assert result["status"] == "failed" and "limit of 3 steps" in result["answer"]["summary"]
    steps = step_rows(app_conn, result["run_id"])
    assert [s["status"] for s in steps] == ["ok", "ok", "ok", "failed"]
    assert "StepLimitExceeded" in steps[-1]["error"]
    assert run_row(app_conn, result["run_id"])["status"] == "failed"


def test_missing_data_is_named_and_no_figure_is_given(ask, synthetic: SyntheticIds, app_conn):
    # Even if the model also names a metric or asks back, no query may run.
    reply = intent("metric_lookup", metric_keys=["revenue"], missing_data="profit",
                   clarification="Which period?")  # fmt: skip
    result, _ = ask(synthetic.a, "What is my profit?", reply)
    assert result["route"] == "unsupported"
    assert "Profit is not available" in result["answer"]["summary"]
    assert query_rows(app_conn, result["run_id"]) == []


def test_every_missing_data_topic_has_a_message() -> None:
    from typing import get_args

    from app.agent.nodes.answer import MISSING_DATA_TEXT
    from app.agent.schemas import MissingData

    assert set(MISSING_DATA_TEXT) == set(get_args(MissingData))
