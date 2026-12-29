"""build_evidence → write_answer → verify_answer ─fail(1×)→ write_answer
                                          └fail again→ template_answer → respond (spec 9.5).

`write_answer` asks the LLM for a draft from the evidence only. `verify_answer` runs the
code verifier (app/agent/verify.py); on failure its errors go back to the writer once. If
the second draft also fails, `template_answer` builds a deterministic answer from the
top-ranked evidence, and that answer is verified too: a run never returns an unverified
answer (if even the template failed, the run would fail).
"""

from datetime import date
from typing import Any

from app.agent.evidence import EvidenceBuilder
from app.agent.nodes import Deps, usage_update
from app.agent.nodes.adhoc import adhoc_evidence
from app.agent.nodes.ml import ml_answer, ml_evidence
from app.agent.periods import describe_period
from app.agent.prompts.writer import build_messages
from app.agent.schemas import AnswerDraft
from app.agent.verify import verify
from app.llm.base import LLMError
from app.metrics.engine import catalogue, item_revenue_caveat
from app.metrics.registry import get_registry
from app.rca.engine import Period

MAX_SEGMENTS = 10
MAX_ANSWER_ATTEMPTS = 2  # the first draft plus one regeneration
WRITER_FACTORS = 5  # contributors and offsets given to the writer for an RCA

# What the user reads when the classifier names something no dataset records.
MISSING_DATA_TEXT = {
    "profit": "Profit is not available: this dataset has sales but no costs",
    "cost": "Costs are not recorded in this dataset",
    "stock": "Stock levels are not recorded in this dataset",
    "marketing": "Marketing and campaign data is not recorded in this dataset",
    "targets": "Targets and budgets are not recorded in this dataset",
    "staff": "Staff data is not recorded in this dataset",
    "competitors": "Competitor data is not recorded in this dataset",
    "reviews": "Reviews and ratings are not recorded in this dataset",
    "website_traffic": "Website traffic is not recorded in this dataset",
}


class TemplateVerificationError(RuntimeError):
    """The deterministic fallback failed verification; the run fails instead."""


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
    if state.get("ml") is not None:
        ml = ml_evidence(ev, state["ml"])
        return {"evidence": ev.as_list(), "ml": ml}
    if state.get("adhoc") is not None:
        label = "net revenue" if deps.ds.net_available else "item revenue"
        row_ids, caveats = adhoc_evidence(ev, state["adhoc"], label, item_revenue_caveat(deps.ds))
        adhoc = {**state["adhoc"], "row_evidence_ids": row_ids, "caveats": caveats}
        return {"evidence": ev.as_list(), "adhoc": adhoc}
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
            label = f" ({result['measure_used']})" if result.get("measure_used") else ""
            findings.append({"text": f"{result['display_name']}{label} in {when}, by "
                                     f"{result['dimension']}: " + "; ".join(parts) + ".",
                             "evidence_ids": ids["segments"][:5], "kind": "context"})  # fmt: skip
        elif "cohorts" in ids:
            findings.append({"text": f"{result['display_name']}: see the evidence for each "
                                     "cohort's size and monthly retention.",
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
    return {"summary": summary, "findings": findings, "caveats": _caveats(state, rca["caveats"])}


def rca_code_findings(rca: dict[str, Any], evidence: dict[str, dict]) -> list[dict[str, Any]]:
    """The drill-down, and cancellation and refund impact (spec 8 steps 4 and 6). Code adds
    these to every root-cause answer, so they never depend on what the writer mentions."""
    findings: list[dict[str, Any]] = []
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
    cur = describe_period(_period(rca["current"]))
    base = describe_period(_period(rca["baseline"]))

    def show(ids: dict[str, str], key: str) -> str:
        return _display(evidence, ids.get(key))

    c = rca["cancellations"].get("evidence_ids", {})
    if rca["cancellations"]["status"] == "not_available":
        findings.append({
            "text": "Cancellations are not available: "
                    + "; ".join(rca["cancellations"]["missing"]) + ".",
            "evidence_ids": [rca["cancellations"]["evidence_id"]], "kind": "caveat",
        })  # fmt: skip
    else:
        findings.append({
        "text": f"Cancelled or unavailable orders: {show(c, 'cancelled1')} "
                f"({show(c, 'rate1')} of orders placed) worth {show(c, 'cancelled_value1')} "
                f"in {cur}, against {show(c, 'cancelled0')} ({show(c, 'rate0')}) worth "
                f"{show(c, 'cancelled_value0')} in {base}.",
        "evidence_ids": [c[k] for k in ("cancelled1", "rate1", "cancelled_value1", "cancelled0",
                                        "rate0", "cancelled_value0") if k in c],
        "kind": "context",
    })  # fmt: skip
    refunds = rca["refunds"]
    if refunds["status"] == "not_available":
        findings.append({
            "text": "Refund impact is not available: " + "; ".join(refunds["missing"]) + ".",
            "evidence_ids": [refunds["evidence_id"]], "kind": "caveat",
        })  # fmt: skip
    else:
        r = refunds.get("evidence_ids", {})
        findings.append({
            "text": f"Refunds were {show(r, 'refunds1')} ({show(r, 'rate1')}) in {cur}, "
                    f"against {show(r, 'refunds0')} ({show(r, 'rate0')}) in {base}.",
            "evidence_ids": list(r.values()), "kind": "context",
        })  # fmt: skip
    return findings


def _adhoc_answer(state: dict[str, Any], evidence: dict[str, dict]) -> dict[str, Any]:
    findings = []
    for ids in state["adhoc"]["row_evidence_ids"][:5]:
        if not ids:
            continue
        parts = [evidence[i]["label"].rsplit(": ", 1) for i in ids]
        head = parts[0][0] + ": " if len(parts[0]) == 2 else ""
        values = "; ".join(
            f"{p[-1]} {evidence[i]['display']}" for p, i in zip(parts, ids, strict=False)
        )
        findings.append({"text": f"{head}{values}.", "evidence_ids": ids, "kind": "context"})
    if not findings:
        summary = "The query returned no numeric results."
    else:
        summary = "Query results, first row: " + findings[0]["text"]
    labels = sorted({evidence[i]["measure_used"] for f in findings for i in f["evidence_ids"]
                     if evidence[i].get("measure_used")})  # fmt: skip
    if labels:
        summary += f" Revenue is {labels[0]}."
    return {"summary": summary, "findings": findings, "caveats": required_caveats(state)}


def template(state: dict[str, Any]) -> dict[str, Any]:
    evidence = {e["id"]: e for e in state["evidence"]}
    if state.get("rca") is not None:
        return _rca_answer(state, evidence)
    if state.get("adhoc") is not None:
        return _adhoc_answer(state, evidence)
    if state.get("ml") is not None:
        return ml_answer(state["ml"], evidence, required_caveats(state))
    return _metric_answer(state, evidence)


def required_caveats(state: dict[str, Any]) -> list[str]:
    """The caveats code produced for this run; the delivered answer always carries them."""
    extra: list[str] = []
    if state.get("rca") is not None:
        extra = state["rca"]["caveats"]
    elif state.get("adhoc") is not None:
        extra = state["adhoc"].get("caveats", [])
    elif state.get("ml") is not None:
        extra = state["ml"].get("caveats", [])
    else:
        for result in state.get("results") or []:
            extra.extend(result["caveats"])
    return _caveats(state, extra)


def needs_partial_caveat(state: dict[str, Any]) -> bool:
    if state.get("warnings"):
        return True
    if state.get("rca") is not None:
        return state["rca"]["status"] == "partial_period"
    return any(r["status"] == "partial_period" for r in state.get("results") or [])


def writer_evidence(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The evidence given to the writer: everything for metric and ad-hoc answers; for an
    RCA, the totals, the top factors and history. The drill-down, cancellations and refunds
    are left out because code adds those findings itself (`rca_code_findings`)."""
    evidence = state["evidence"]
    rca = state.get("rca")
    if rca is None:
        return evidence
    wanted: list[str] = list(rca["totals"].get("evidence_ids", {}).values())
    for factor in rca["contributors"][:WRITER_FACTORS] + rca["offsets"][:WRITER_FACTORS]:
        wanted += list(factor["evidence_ids"].values())
    wanted += list(rca["history"].get("evidence_ids", {}).values())
    keep = set(wanted)
    return [e for e in evidence if e["id"] in keep]


def write_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    attempts = state.get("answer_attempts", 0) + 1
    evidence = writer_evidence(state)
    labels = sorted({e["measure_used"] for e in evidence if e.get("measure_used")})
    messages = build_messages(
        state["question"],
        state.get("periods"),
        labels,
        required_caveats(state),
        evidence,
        state.get("answer_feedback", []),
    )
    try:
        draft, usage = deps.llm.generate_structured(messages, AnswerDraft)
    except LLMError as exc:
        # An unusable draft counts as a failed attempt; the flow goes on to the
        # regeneration or the template answer.
        return {
            "draft": None,
            "answer_attempts": attempts,
            "answer_feedback": [f"the writer returned no usable answer: {exc}"],
        }
    return {
        "draft": draft.model_dump(mode="json"),
        "answer_attempts": attempts,
        **usage_update(state, usage),
    }


def verify_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    history = (state.get("verification") or {}).get("attempts", [])
    draft = state.get("draft")
    if draft is None:
        result = {
            "passed": False,
            "unsupported_numbers": [],
            "errors": list(state.get("answer_feedback", [])),
            "claims_total": 0,
            "claims_unsupported": 0,
        }
    else:
        result = verify(draft, state["evidence"], partial=needs_partial_caveat(state)).as_dict()
    attempts = [*history, result]
    return {
        "verification": {**result, "fallback": None, "attempts": attempts},
        "answer_feedback": result["errors"],
    }


# A regeneration needs write_answer and verify_answer, and may still end in
# template_answer before respond.
REGENERATION_STEPS = 4


def after_verify(state: dict[str, Any], max_steps: int) -> str:
    if state["verification"]["passed"]:
        return "respond"
    room = state.get("steps", 0) + REGENERATION_STEPS <= max_steps
    if state.get("answer_attempts", 0) < MAX_ANSWER_ATTEMPTS and room:
        return "write_answer"
    return "template_answer"


def template_answer(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    draft = template(state)
    result = verify(draft, state["evidence"], partial=needs_partial_caveat(state)).as_dict()
    if not result["passed"]:
        raise TemplateVerificationError("; ".join(result["errors"]))
    attempts = (state.get("verification") or {}).get("attempts", [])
    return {
        "draft": draft,
        "fallback": True,
        "verification": {**result, "fallback": "template", "attempts": [*attempts, result]},
    }


# --------------------------------------------------------------------------- respond


def respond(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    route = state["route"]
    intent = state.get("intent") or {}
    if state.get("draft") is not None and (state.get("verification") or {}).get("passed"):
        answer = dict(state["draft"])
        # Code-generated caveats are always delivered, even if the writer dropped one.
        answer["caveats"] = list(dict.fromkeys([*answer.get("caveats", []),
                                                *required_caveats(state)]))  # fmt: skip
        if state.get("rca") is not None:
            added = rca_code_findings(state["rca"], {e["id"]: e for e in state["evidence"]})
            answer["findings"] = [*answer["findings"], *added]
            check = verify(answer, state["evidence"], partial=needs_partial_caveat(state))
            if not check.passed:
                raise TemplateVerificationError("; ".join(check.errors))
    elif state.get("answer") is not None:
        answer = state["answer"]
    elif route == "clarification":
        text = intent.get("clarification") or "Could you rephrase the question?"
        answer = {"summary": text, "findings": [], "caveats": [], "clarification": text}
    elif route == "adhoc":
        answer = {
            "summary": "Questions outside the metric catalogue are not supported yet; "
            "ask about one of the catalogue's metrics.",
            "findings": [],
            "caveats": [],
        }
    else:
        available = [m["display_name"] for m in catalogue(deps.ds) if m["available"]]
        missing = MISSING_DATA_TEXT.get(intent.get("missing_data") or "")
        reason = (
            f"{missing}, so I can't answer that. "
            if missing
            else {
                "rca_metric": "Root-cause analysis covers revenue only. ",
                "ml_metric": "Forecasts and anomaly checks cover daily revenue only. ",
            }.get(intent.get("unsupported_reason"), "I can't answer that question. ")
        )
        answer = {
            "summary": reason + "I can answer questions about: " + ", ".join(available) + ".",
            "findings": [],
            "caveats": [],
        }
    return {"answer": answer}
