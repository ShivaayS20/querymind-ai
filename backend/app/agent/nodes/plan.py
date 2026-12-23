"""build_plan → run_templates (metric_lookup) or decompose (rca); load_ml_results.

All numbers come from the deterministic engines: the metrics engine and the RCA
engine, both running registry templates through sqlguard. The LLM chose only the metric
keys, periods, dimensions and filters, all validated before this point.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from app.agent.nodes import Deps, audit_ctx
from app.metrics.engine import change, compute
from app.metrics.registry import get_registry
from app.rca.engine import Period, run_rca
from app.rca.templates import DIMENSIONS as RCA_DIMENSIONS

ML_NOT_READY = "Forecasting and anomaly detection are not available yet."


def _period(raw: dict[str, Any] | None) -> Period | None:
    if not raw:
        return None
    return Period(date.fromisoformat(str(raw["start"])), date.fromisoformat(str(raw["end"])))


def build_plan(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    intent = state["intent"]
    periods = state["periods"]
    if state["route"] == "rca":
        dims = [d for d in intent.get("dimensions") or [] if d in RCA_DIMENSIONS]
        return {
            "plan": {
                "kind": "rca",
                "metric": "revenue",
                "current": periods["current"],
                "baseline": periods.get("baseline"),
                "dimensions": dims or None,
            }
        }
    registry = get_registry()
    filters = intent.get("filters") or []
    requested_dims = intent.get("dimensions") or []
    items = []
    for key in intent["metric_keys"]:
        metric = registry[key]
        item: dict[str, Any] = {
            "metric": key,
            "current": periods["current"],
            "baseline": periods.get("baseline"),
            "dimension": None,
            "filter": None,
            "note": None,
        }
        if filters:
            f = filters[0]
            if f["dimension"] in metric.allowed_dimensions:
                item.update(dimension=f["dimension"], filter=f)
            else:
                item["note"] = (
                    f"{metric.display_name} cannot be filtered by {f['dimension']}; "
                    "the value shown is for all data."
                )
        elif requested_dims:
            allowed = [d for d in requested_dims if d in metric.allowed_dimensions]
            if allowed:
                item["dimension"] = allowed[0]
            else:
                item["note"] = (
                    f"{metric.display_name} cannot be broken down by "
                    f"{', '.join(requested_dims)}; the total is shown."
                )
        items.append(item)
    return {"plan": {"kind": "metric_lookup", "items": items}}


def _value(result: dict[str, Any], f: dict[str, str] | None) -> Any:
    """The result's single value; with a filter, the matching breakdown segment."""
    if f is None:
        return result["value"]
    for segment in result.get("breakdown") or []:
        if segment["segment"] == f["value"]:
            return segment["value"]
    metric = get_registry()[result["metric"]]
    return None if metric.kind == "ratio" else 0  # no rows for that value


def run_templates(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    ctx = audit_ctx(state)
    results = []
    for item in state["plan"]["items"]:
        current = _period(item["current"])
        result = compute(
            deps.ds, item["metric"], current.start, current.end, ctx, dimension=item["dimension"]
        )
        if item["note"]:
            result["caveats"].append(item["note"])
        if item["filter"] and result["status"] != "not_available":
            result.update(
                value=_value(result, item["filter"]),
                filter=item["filter"],
                breakdown=None,
                dimension=None,
            )
        baseline = _period(item["baseline"])
        if baseline and result["status"] != "not_available" and result["breakdown"] is None:
            prior = compute(
                deps.ds,
                item["metric"],
                baseline.start,
                baseline.end,
                ctx,
                dimension=item["dimension"],
            )
            prior_value = _value(prior, item["filter"])
            result["baseline"] = {
                "period": prior["period"],
                "value": prior_value,
                "status": prior["status"],
                "query_ids": prior["query_ids"],
                "difference": (
                    Decimal(result["value"]) - Decimal(prior_value)
                    if result["value"] is not None and prior_value is not None
                    else None
                ),
                "change": change(result["value"], prior_value),
            }
            result["caveats"].extend(c for c in prior["caveats"] if c not in result["caveats"])
        results.append(result)
    return {"results": results}


def decompose(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    """The RCA engine: bridge, contributions, ranking and the one-level drill-down."""
    plan = state["plan"]
    result = run_rca(
        deps.ds,
        _period(plan["current"]),
        audit_ctx(state),
        baseline=_period(plan["baseline"]),
        dimensions=plan["dimensions"],
        metric=plan["metric"],
    )
    return {"rca": result}


def load_ml_results(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    return {"answer": {"summary": ML_NOT_READY, "findings": [], "caveats": []}}
