"""Forecast and anomaly intents through the agent (FakeLLM): evidence and verified answers.

Dataset A, Feb 2018: valid orders o3 100.00 on 02-05 and o5 85.50 on 02-25; every other
day has no revenue, so both order days are flagged (MAD = 0 guard, z undefined).
"""

import numpy as np
import pandas as pd
import pytest

from app.agent.nodes.ml import FORECAST_CAVEAT, NO_FORECAST
from app.agent.verify import extract_numbers
from app.ml import store
from app.ml.series import DailySeries
from tests.agent.agent_helpers import LAST_MONTH, evidence_by_label, intent, nodes
from tests.fixtures.synthetic import SyntheticIds

ANOMALY = intent("anomaly", metric_keys=["revenue"], periods=LAST_MONTH)
FORECAST = intent("forecast", metric_keys=["revenue"])
ML_PATH = ["classify_intent", "resolve_periods", "check_capabilities", "load_ml_results",
           "build_evidence", "write_answer", "verify_answer"]  # fmt: skip


def test_anomaly_question_gives_evidence_and_a_verified_answer(
    ask, synthetic: SyntheticIds, app_conn
) -> None:
    result, _ = ask(synthetic.a, "Any unusual days last month?", ANOMALY)
    assert result["status"] == "succeeded" and result["route"] == "anomaly"
    e = evidence_by_label(result)
    assert e["Anomalous days in the period"]["value"] == 2
    assert e["Anomalous days in the period"]["period"] == {"start": "2018-02-01",
                                                          "end": "2018-02-28"}  # fmt: skip
    assert e["Revenue on 2018-02-05"]["display"] == "R$ 100.00"
    assert e["Revenue on 2018-02-25"]["measure_used"] == "item revenue"
    assert not any(label.startswith("Robust z-score") for label in e)  # MAD = 0: no z
    assert result["verification"]["passed"] and result["verification"]["fallback"] == "template"
    answer = result["answer"]
    assert "R$ 85.50" in answer["findings"][2]["text"]
    assert "same value" in answer["findings"][1]["text"]
    assert nodes(app_conn, result["run_id"])[:5] == ML_PATH[:5]
    # The series query ran through sqlguard as a registry template, linked to the ML step.
    origins = {(q["origin"], q["node"]) for q in result["queries"]}
    assert origins == {("template", "load_ml_results")}


def test_anomaly_answer_from_the_writer_is_verified(ask, synthetic: SyntheticIds) -> None:
    draft = {
        "summary": "Daily item revenue had unusual days in 2018-02.",
        "findings": [{"text": "On 2018-02-05 item revenue was R$ 100.00 against a median of "
                              "R$ 0.00.", "evidence_ids": ["E2", "E3"], "kind": "context"}],
        "caveats": [],
    }  # fmt: skip
    result, _ = ask(synthetic.a, "Any unusual days last month?", ANOMALY, drafts=[draft])
    assert result["verification"]["passed"] and result["verification"]["fallback"] is None
    assert result["answer"]["summary"] == draft["summary"]


def test_forecast_without_a_trained_run_is_not_available(ask, synthetic: SyntheticIds) -> None:
    # Nothing ever trains a forecast for dataset B.
    result, _ = ask(synthetic.b, "Forecast revenue for next month", FORECAST)
    assert result["status"] == "succeeded" and result["route"] == "forecast"
    assert result["answer"]["summary"] == NO_FORECAST
    assert [e["status"] for e in result["evidence"]] == ["not_available"]
    assert extract_numbers(result["answer"]["summary"]) == []


@pytest.fixture
def trained_a(synthetic: SyntheticIds, monkeypatch: pytest.MonkeyPatch) -> dict:
    rng = np.random.default_rng(1)
    days = np.arange(300)
    y = pd.Series(500 + 100 * np.sin(days * 2 * np.pi / 7) + rng.normal(0, 10, 300),
                  index=pd.date_range("2017-05-01", periods=300))  # fmt: skip
    monkeypatch.setattr(store, "daily_revenue",
                        lambda ds, ctx, *a, **k: DailySeries(y, "item revenue", ()))  # fmt: skip
    from app.audit.store import start_run
    from app.metrics.engine import DatasetInfo

    ctx = start_run(1, synthetic.a, route="api", question="test training")
    return store.train(DatasetInfo(synthetic.a, {}, (), None, None), ctx)


def test_forecast_question_uses_the_latest_run(ask, synthetic: SyntheticIds, trained_a) -> None:
    result, _ = ask(synthetic.a, "Forecast revenue for the next four weeks", FORECAST)
    assert result["status"] == "succeeded" and result["verification"]["passed"]
    e = evidence_by_label(result)
    total = e["Forecast revenue, next four weeks (total)"]
    assert total["status"] == "forecast" and total["measure_used"] == "item revenue"
    assert total["value"] == pytest.approx(sum(p["forecast"] for p in trained_a["future"]))
    first = trained_a["future"][0]
    day = e[f"Forecast revenue on {first['date']}"]
    assert day["value"] == first["forecast"] and day["status"] == "forecast"
    model = trained_a["model_name"]
    assert e[f"Test MAE ({model} model)"]["value"] == round(trained_a["mae"], 2)
    assert e["Test MAE (seasonal-naive baseline)"]["value"] == round(trained_a["baseline_mae"], 2)
    answer = result["answer"]
    assert answer["summary"].startswith("Forecast revenue (item revenue)")
    assert FORECAST_CAVEAT in answer["caveats"]
    assert any("seasonal-naive baseline" in c for c in answer["caveats"])


def test_ml_questions_on_other_metrics_are_unsupported(ask, synthetic: SyntheticIds) -> None:
    result, _ = ask(synthetic.a, "Forecast the cancellation rate",
                    intent("forecast", metric_keys=["cancellation_rate"]))  # fmt: skip
    assert result["route"] == "unsupported"
    assert result["answer"]["summary"].startswith("Forecasts and anomaly checks cover daily")
