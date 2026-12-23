"""build_evidence → write_answer → verify_answer (→ template_answer) → respond.

Today `write_answer`, `verify_answer` and `template_answer` are deterministic for now:
the answer is a template built from the evidence, and the check only covers
citations. The LLM writer and the full verifier (spec 9.5) come next.
Every number in an answer is an evidence item's `display`, so nothing is invented.
"""

from datetime import date
from typing import Any

from app.agent.evidence import EvidenceBuilder
from app.agent.nodes import Deps
from app.agent.nodes.plan import ML_NOT_READY
from app.agent.periods import describe_period
from app.metrics.engine import catalogue
from app.metrics.registry import get_registry
from app.rca.engine import Period

MAX_SEGMENTS = 10
MAX_ANSWER_ATTEMPTS = 2


def _period(raw: dict[str, Any] | None) -> Period | None:
    if not raw:
        return None
    return Period(date.fromisoformat(str(raw["start"])), date.fromisoformat(str(raw["end"])))


def _first(ids: list[int | None]) -> int | None:
    return next((i for i in ids if i is not None), None)


# --------------------------------------------------------------------------- evidence


def _metric_evidence(ev: EvidenceBuilder, result: dict[str, Any]) -> None:
    metric = get_registry()[result["metric"]]
    period = {"current": result["period"]}
    f = result.get("filter")
    filters = {f["dimension"]: f["value"]} if f else {}
    name = metric.display_name + (f" ({f['dimension']} {f['value']})" if f else "")
    common = {
        "metric_key": metric.key,
        "measure_used": result["measure_used"],
        "source_query_id": _first(result["query_ids"]),
    }
    ids: dict[str, Any] = {}
    result["evidence_ids"] = ids
    if result["status"] == "not_available":
        ids["value"] = ev.add(name, None, metric.unit, period=period, filters=filters,
                              status="not_available", **common)  # fmt: skip
        return
    status = result["status"]
    if metric.kind == "growth":
        ids["current"] = ev.add(f"{name}: revenue, current", result["current"], "currency",
                                period=period, status=status, **common)  # fmt: skip
        ids["prior"] = ev.add(f"{name}: revenue, prior period", result["prior"], "currency",
                              period={"prior": result["prior_period"]}, status=status,
                              **common)  # fmt: skip
    if result["breakdown"] is not None and metric.kind != "cohort":
        ids["segments"] = []
        for s in result["breakdown"][:MAX_SEGMENTS]:
            s["evidence_id"] = ev.add(
                f"{name}, {s['segment']} ({result['dimension']})", s["value"], metric.unit,
                period=period, filters={**filters, result["dimension"]: s["segment"]},
                status=status, **common,
            )  # fmt: skip
            ids["segments"].append(s["evidence_id"])
    elif metric.kind == "cohort":
        ids["cohorts"] = []
        for c in result["breakdown"]:
            label = f"{name}, cohort {c['cohort']:%Y-%m}"
            ids["cohorts"].append(ev.add(f"{label} size", c["cohort_size"], "count",
                                         period=period, status=status, **common))  # fmt: skip
            for r in c["retention"]:
                ev.add(f"{label} month {r['n']}", r["value"], "ratio", period=period,
                       status=status, **common)  # fmt: skip
    else:
        ids["value"] = ev.add(name, result["value"], metric.unit, period=period,
                              filters=filters, status=status, **common)  # fmt: skip
    base = result.get("baseline")
    if base:
        b_common = {**common, "source_query_id": _first(base["query_ids"])}
        both = {"current": result["period"], "baseline": base["period"]}
        ids["baseline"] = ev.add(f"{name}, baseline", base["value"], metric.unit,
                                 period={"baseline": base["period"]}, filters=filters,
                                 status=base["status"], **b_common)  # fmt: skip
        if base["difference"] is not None:
            ids["difference"] = ev.add(f"{name}, change vs baseline", base["difference"],
                                       metric.unit, period=both, filters=filters,
                                       **common)  # fmt: skip
        if base["change"] is not None and metric.unit != "ratio":
            ids["change"] = ev.add(f"{name}, % change vs baseline", base["change"], "ratio",
                                   period=both, filters=filters, **common)  # fmt: skip


def build_evidence(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    if state.get("rca") is not None:
        return {"evidence": state["rca"]["evidence"]}
    ev = EvidenceBuilder(deps.ds.currency)
    results = state["results"]
    for result in results:
        _metric_evidence(ev, result)
    return {"evidence": ev.as_list(), "results": results}


# --------------------------------------------------------------------------- answer


def _display(evidence: dict[str, dict], evidence_id: str | None) -> str:
    return evidence[evidence_id]["display"] if evidence_id else "not available"


def _caveats(state: dict[str, Any], extra: list[str]) -> list[str]:
    return list(dict.fromkeys([*state.get("warnings", []), *extra]))


def _metric_answer(state: dict[str, Any], evidence: dict[str, dict]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    caveats: list[str] = []
    for result in state["results"]:
        ids = result["evidence_ids"]
        name = evidence[_first_id(ids)]["label"] if _first_id(ids) else result["display_name"]
        when = describe_period(_period(result["period"]))
        caveats.extend(result["caveats"])
        if result["status"] == "not_available":
            findings.append({
                "text": f"{result['display_name']} is not available for this dataset: "
                        + "; ".join(result["missing"]) + ".",
                "evidence_ids": [ids["value"]], "kind": "caveat",
            })  # fmt: skip
            continue
        if "segments" in ids:
            parts = [
                f"{evidence[i]['label'].split(', ', 1)[-1]} {evidence[i]['display']}"
                for i in ids["segments"][:5]
            ]
            findings.append({"text": f"{result['display_name']} in {when}, by "
                                     f"{result['dimension']}: " + "; ".join(parts) + ".",
                             "evidence_ids": ids["segments"][:5], "kind": "context"})  # fmt: skip
        elif "cohorts" in ids:
            findings.append({"text": f"{result['display_name']}: {len(ids['cohorts'])} "
                                     "cohorts; see the evidence for each month's retention.",
                             "evidence_ids": ids["cohorts"], "kind": "context"})  # fmt: skip
        else:
            text = f"{name} in {when}: {_display(evidence, ids.get('value'))}"
            if result.get("measure_used"):
                text += f" ({result['measure_used']})"
            findings.append({"text": text + ".", "evidence_ids": [ids["value"]],
                             "kind": "context"})  # fmt: skip
        if "baseline" in ids:
            base_when = describe_period(_period(result["baseline"]["period"]))
            cited = [ids["baseline"], *(ids[k] for k in ("difference", "change") if k in ids)]
            text = f"Compared with {base_when} ({_display(evidence, ids['baseline'])})"
            if "difference" in ids:
                text += f", the change is {_display(evidence, ids['difference'])}"
            if "change" in ids:
                text += f" ({_display(evidence, ids['change'])})"
            findings.append({"text": text + ".", "evidence_ids": cited, "kind": "change"})
    summary = findings[0]["text"] if findings else "No result."
    return {"summary": summary, "findings": findings, "caveats": _caveats(state, caveats)}


def _first_id(ids: dict[str, Any]) -> str | None:
    value = ids.get("value")
    return value if isinstance(value, str) else None


def _rca_answer(state: dict[str, Any], evidence: dict[str, dict]) -> dict[str, Any]:
    rca = state["rca"]
    ids = rca["totals"]["evidence_ids"]
    cur = describe_period(_period(rca["current"]))
    base = describe_period(_period(rca["baseline"]))
    label = rca["measure_used"]
    growth = f" ({_display(evidence, ids['growth'])})" if "growth" in ids else ""
    summary = (
        f"Revenue ({label}) was {_display(evidence, ids['revenue1'])} in {cur} against "
        f"{_display(evidence, ids['revenue0'])} in {base}, a change of "
        f"{_display(evidence, ids['delta_revenue'])}{growth}."
    )
    findings: list[dict[str, Any]] = [
        {"text": summary, "kind": "change",
         "evidence_ids": [ids[k] for k in ("revenue1", "revenue0", "delta_revenue", "growth")
                          if k in ids]},
    ]  # fmt: skip
    if "volume_effect" in ids and "aov_effect" in ids:
        findings.append({
            "text": f"Orders went from {_display(evidence, ids.get('orders0'))} to "
                    f"{_display(evidence, ids.get('orders1'))}: the volume effect is "
                    f"{_display(evidence, ids['volume_effect'])} and the average order value "
                    f"effect is {_display(evidence, ids['aov_effect'])}.",
            "evidence_ids": [ids[k] for k in ("orders0", "orders1", "volume_effect",
                                              "aov_effect") if k in ids],
            "kind": "change",
        })  # fmt: skip
    for kind, factors, limit in (("contributor", rca["contributors"], 3),
                                 ("offset", rca["offsets"], 2)):  # fmt: skip
        for f in factors[:limit]:
            e = f["evidence_ids"]
            share = f", {_display(evidence, e['share'])} of the change" if "share" in e else ""
            findings.append({
                "text": f"{f['segment']} ({f['dimension']}): "
                        f"{_display(evidence, e.get('delta'))}{share}.",
                "evidence_ids": list(e.values()), "kind": kind,
            })  # fmt: skip
    drill = rca["drilldown"]
    if drill.get("triggered"):
        parts = [
            f"{s['segment']} {_display(evidence, s['evidence_ids'].get('delta'))}"
            for s in drill["segments"][:3]
            if s.get("evidence_ids", {}).get("delta")
        ]
        if parts:
            findings.append({
                "text": f"Within {drill['parent']['segment']}, by {drill['dimension']}: "
                        + "; ".join(parts) + ".",
                "evidence_ids": [s["evidence_ids"]["delta"] for s in drill["segments"][:3]
                                 if s.get("evidence_ids", {}).get("delta")],
                "kind": "contributor",
            })  # fmt: skip
    hist = rca["history"]
    if hist.get("status") == "ok" and "rank" in hist.get("evidence_ids", {}):
        h = hist["evidence_ids"]
        findings.append({
            "text": f"This is the {_display(evidence, h['rank'])} largest {hist['direction']} "
                    f"among the last {_display(evidence, h.get('of_n'))} monthly changes "
                    f"(median absolute change {_display(evidence, h.get('median_abs_change'))}).",
            "evidence_ids": [v for k, v in h.items() if k in ("rank", "of_n",
                                                            "median_abs_change")],
            "kind": "context",
        })  # fmt: skip
    refunds = rca["refunds"]
    if refunds.get("status") == "not_available":
        findings.append({"text": "Refund impact is not available: " + "; ".join(
            refunds["missing"]) + ".", "evidence_ids": [refunds["evidence_id"]],
            "kind": "caveat"})  # fmt: skip
    return {"summary": summary, "findings": findings, "caveats": _caveats(state, rca["caveats"])}


def template(state: dict[str, Any]) -> dict[str, Any]:
    evidence = {e["id"]: e for e in state["evidence"]}
    if state.get("rca") is not None:
        return _rca_answer(state, evidence)
    return _metric_answer(state, evidence)


def write_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    return {"draft": template(state), "answer_attempts": state.get("answer_attempts", 0) + 1}


def verify_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    """Placeholder check: every finding cites at least one evidence item that exists."""
    known = {e["id"] for e in state["evidence"]}
    errors = []
    for i, finding in enumerate(state["draft"]["findings"]):
        cited = finding.get("evidence_ids") or []
        if not cited:
            errors.append(f"finding {i + 1} cites no evidence")
        errors.extend(f"finding {i + 1} cites unknown {e}" for e in cited if e not in known)
    return {
        "verification": {
            "passed": not errors,
            "errors": errors,
            "checks": ["citations"],
            "note": "Citations only; the full verifier (spec 9.5) is not built yet.",
        }
    }


def template_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    return {"draft": template(state)}


def after_verify(state: dict[str, Any]) -> str:
    if state["verification"]["passed"]:
        return "respond"
    if state.get("answer_attempts", 0) < MAX_ANSWER_ATTEMPTS:
        return "write_answer"
    return "template_answer"


# --------------------------------------------------------------------------- respond


def respond(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    route = state["route"]
    intent = state.get("intent") or {}
    if state.get("draft") is not None:
        answer = state["draft"]
    elif state.get("answer") is not None:
        answer = state["answer"]
    elif route == "clarification":
        text = intent.get("clarification") or "Could you rephrase the question?"
        answer = {"summary": text, "findings": [], "caveats": [], "clarification": text}
    elif route in ("forecast", "anomaly"):
        answer = {"summary": ML_NOT_READY, "findings": [], "caveats": []}
    elif route == "adhoc":
        answer = {
            "summary": "Questions outside the metric catalogue are not supported yet; "
            "ask about one of the catalogue's metrics.",
            "findings": [],
            "caveats": [],
        }
    else:
        available = [m["display_name"] for m in catalogue(deps.ds) if m["available"]]
        reason = (
            "Root-cause analysis covers revenue only. "
            if intent.get("unsupported_reason") == "rca_metric"
            else "I can't answer that question. "
        )
        answer = {
            "summary": reason + "I can answer questions about: " + ", ".join(available) + ".",
            "findings": [],
            "caveats": [],
        }
    return {"answer": answer}
