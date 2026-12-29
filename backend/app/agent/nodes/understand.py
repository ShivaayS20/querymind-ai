"""classify_intent → resolve_periods → check_capabilities (spec 9.1, 9.2)."""

from typing import Any

from app.agent.filters import FilterValueError, check_filters
from app.agent.nodes import Deps, audit_ctx, usage_update
from app.agent.periods import PeriodError, resolve_all
from app.agent.prompts.classifier import build_messages
from app.agent.schemas import intent_model
from app.metrics.engine import catalogue, measure_label, missing_requirements
from app.metrics.registry import get_registry

DATA_ROUTES = ("metric_lookup", "rca")
PERIOD_ROUTES = (*DATA_ROUTES, "anomaly")  # a forecast always starts after the data
RCA_METRICS = ("revenue",)
ML_ROUTES = ("forecast", "anomaly")
ML_METRICS = ("revenue",)  # spec 11: the daily revenue series


def classify_intent(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    messages = build_messages(
        state["question"], deps.ds, catalogue(deps.ds), state.get("prior_intent")
    )
    intent, usage = deps.llm.generate_structured(messages, intent_model())
    data = intent.model_dump(mode="json")
    if data.get("missing_data"):
        route = "unsupported"  # never a figure for something the dataset does not hold
    else:
        route = "clarification" if data.get("clarification") else data["intent"]
    return {"intent": data, "route": route, **usage_update(state, usage)}


def resolve_periods(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    if state["route"] not in PERIOD_ROUTES:
        return {"periods": {}, "warnings": []}
    try:
        periods, warnings = resolve_all(state["intent"].get("periods"), deps.ds)
    except PeriodError as exc:
        return {"route": "clarification", "intent": {**state["intent"], "clarification": str(exc)}}
    return {
        "periods": {k: v.as_dict() if v else None for k, v in periods.items()},
        "warnings": warnings,
    }


def _clarify(state: dict[str, Any], message: str) -> dict[str, Any]:
    return {"route": "clarification", "intent": {**state["intent"], "clarification": message}}


def check_capabilities(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    """Resolve the revenue measure, mark unmet metrics not_available (no query is run for
    them later) and check filter values against the data."""
    route = state["route"]
    intent = state["intent"]
    if route in ML_ROUTES:
        keys = list(dict.fromkeys(intent.get("metric_keys") or [])) or ["revenue"]
        if any(k not in ML_METRICS for k in keys):
            return {"route": "unsupported", "intent": {**intent, "unsupported_reason": "ml_metric"}}
        if intent.get("filters"):
            return _clarify(
                state,
                "Forecasts and anomaly checks cover the whole dataset's daily revenue. "
                "Ask without a filter.",
            )
        return {"intent": {**intent, "metric_keys": keys}}
    if route not in DATA_ROUTES:
        return {}
    registry = get_registry()
    keys = list(dict.fromkeys(intent.get("metric_keys") or []))
    if route == "rca":
        keys = keys or ["revenue"]
        if any(k not in RCA_METRICS for k in keys):
            return {
                "route": "unsupported",
                "intent": {**intent, "unsupported_reason": "rca_metric"},
            }
    if not keys:
        return _clarify(state, "Which metric would you like to see, for example revenue?")

    capabilities = {}
    for key in keys:
        metric = registry[key]
        missing = missing_requirements(metric, deps.ds)
        capabilities[key] = {
            "available": not missing,
            "missing": missing,
            "measure_used": measure_label(metric, deps.ds),
        }

    filters = intent.get("filters") or []
    if filters:
        try:
            filters = check_filters(deps.ds, filters, audit_ctx(state))
        except FilterValueError as exc:
            return _clarify(state, str(exc))
        if route == "rca":
            return _clarify(
                state,
                "Root-cause analysis runs over the whole dataset and breaks the change down "
                "by category, region and customer type itself. Ask it without a filter.",
            )
        if len(filters) > 1:
            return _clarify(state, "Please ask with one filter at a time.")
    return {
        "intent": {**intent, "metric_keys": keys, "filters": filters},
        "capabilities": capabilities,
    }
