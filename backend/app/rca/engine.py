"""Deterministic root-cause analysis of a revenue change (spec 8). No LLM involved.

Pure functions (bridge, contributions, rank_factors, drill_decision, history) do the maths
and are unit-tested with hand-calculated values; `run_rca` runs the sqlguard templates and
turns every number into an evidence item (spec 9.5).
"""

import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.agent.evidence import EvidenceBuilder
from app.audit.store import AuditContext
from app.config import get_settings
from app.metrics.engine import DatasetInfo, incomplete_months, item_revenue_caveat
from app.rca.templates import (
    DEFAULT_DIMENSIONS,
    DIMENSIONS,
    DRILL_CHILD,
    get_rca_templates,
    render_segments,
)
from app.sqlguard import executor

ZERO = Decimal(0)
OTHER = "Other"
HISTORY_MONTHS = 13


class RcaError(Exception):
    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- periods


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def as_dict(self) -> dict[str, date]:
        return {"start": self.start, "end": self.end}

    def overlaps(self, other: "Period") -> bool:
        return self.start <= other.end and other.start <= self.end


def add_months(day: date, months: int) -> date:
    """First day of the month `months` away from the month of `day`."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def whole_months(period: Period) -> int | None:
    """Number of calendar months if the period is exactly whole months, else None."""
    if period.start.day != 1 or (period.end + timedelta(days=1)).day != 1:
        return None
    return (period.end.year - period.start.year) * 12 + period.end.month - period.start.month + 1


def default_baseline(current: Period) -> Period:
    """The previous period of the same length: the same number of calendar months when the
    current period is whole months, otherwise the same number of days."""
    months = whole_months(current)
    if months:
        return Period(add_months(current.start, -months), current.start - timedelta(days=1))
    length = (current.end - current.start).days + 1
    end = current.start - timedelta(days=1)
    return Period(end - timedelta(days=length - 1), end)


# --------------------------------------------------------------------------- maths


def _num(value: Any) -> Decimal:
    return Decimal(value) if value is not None else ZERO


def bridge(r0: Decimal, n0: int, r1: Decimal, n1: int, tolerance: Decimal) -> dict[str, Any]:
    """Exact midpoint bridge: volume + AOV effect = ΔR (residual asserted ≤ tolerance)."""
    a0 = r0 / n0 if n0 else ZERO
    a1 = r1 / n1 if n1 else ZERO
    delta = r1 - r0
    volume = (n1 - n0) * (a0 + a1) / 2
    aov_effect = (a1 - a0) * (n0 + n1) / 2
    residual = volume + aov_effect - delta
    if abs(residual) > tolerance:
        raise RcaError(f"bridge residual {residual} exceeds {tolerance}", status=500)
    return {
        "revenue0": r0,
        "orders0": n0,
        "aov0": a0 if n0 else None,
        "revenue1": r1,
        "orders1": n1,
        "aov1": a1 if n1 else None,
        "delta_revenue": delta,
        "delta_orders": n1 - n0,
        "delta_aov": a1 - a0 if n0 and n1 else None,
        "growth": delta / r0 if r0 else None,
        "volume_effect": volume,
        "aov_effect": aov_effect,
        "residual": residual,
    }


def _segment(row: dict) -> dict[str, Any]:
    r0, r1 = _num(row.get("r0")), _num(row.get("r1"))
    n0, n1 = int(row.get("n0") or 0), int(row.get("n1") or 0)
    a0 = r0 / n0 if n0 else None
    a1 = r1 / n1 if n1 else None
    return {
        "segment": str(row["segment"]) if row.get("segment") is not None else "unknown",
        "revenue0": r0,
        "revenue1": r1,
        "delta": r1 - r0,
        "orders0": n0,
        "orders1": n1,
        "orders_change": n1 - n0,
        "aov0": a0,
        "aov1": a1,
        "aov_change": a1 - a0 if a0 is not None and a1 is not None else None,
    }


def contributions(
    dimension: str, rows: list[dict], total_delta: Decimal, top_n: int, tolerance: Decimal
) -> dict[str, Any]:
    """Segment changes for one dimension: top `top_n` by |ΔR_s|, the rest as "Other".
    The segments (with Other) must sum to `total_delta`."""
    segments = sorted((_segment(r) for r in rows), key=lambda s: (-abs(s["delta"]), s["segment"]))
    total = sum((s["delta"] for s in segments), ZERO)
    if abs(total - total_delta) > tolerance:
        raise RcaError(f"{dimension} segments sum to {total}, expected {total_delta}", status=500)
    for s in segments:
        s["share"] = s["delta"] / total_delta if total_delta else None
    top, rest = segments[:top_n], segments[top_n:]
    other = None
    if rest:
        delta = sum((s["delta"] for s in rest), ZERO)
        other = {
            "segment": OTHER,
            "grouped_segments": len(rest),
            "revenue0": sum((s["revenue0"] for s in rest), ZERO),
            "revenue1": sum((s["revenue1"] for s in rest), ZERO),
            "delta": delta,
            "share": delta / total_delta if total_delta else None,
        }
    return {"dimension": dimension, "segments": top, "other": other}


def rank_factors(
    dimension_results: list[dict], total_delta: Decimal
) -> tuple[list[dict], list[dict]]:
    """Contributors move with ΔR, offsets against it; each ranked by |ΔR_s| across dimensions.
    "Other" is not a factor."""
    contributors: list[dict] = []
    offsets: list[dict] = []
    if total_delta == 0:
        return contributors, offsets
    for result in dimension_results:
        for s in result["segments"]:
            if s["delta"] == 0:
                continue
            entry = {
                "dimension": result["dimension"],
                "segment": s["segment"],
                "delta": s["delta"],
                "share": s["share"],
                "evidence_ids": {
                    k: v for k, v in s.get("evidence_ids", {}).items() if k in ("delta", "share")
                },
            }
            same_sign = (s["delta"] > 0) == (total_delta > 0)
            (contributors if same_sign else offsets).append(entry)
    key = lambda f: (-abs(f["delta"]), f["dimension"], f["segment"])  # noqa: E731
    return sorted(contributors, key=key), sorted(offsets, key=key)


def drill_decision(
    contributors: list[dict], revenue0: Decimal, min_share: Decimal, min_change_ratio: Decimal
) -> tuple[dict | None, str]:
    """The top contributor to drill into, or None with the reason (spec 8 step 6)."""
    if not contributors:
        return None, "there is no contributor"
    top = contributors[0]
    share = top["share"]
    if share is None or abs(share) < min_share:
        return None, "the top contributor's share is below the threshold"
    if abs(top["delta"]) < min_change_ratio * abs(revenue0):
        return None, "the top contributor's change is below the threshold"
    if top["segment"] == "unknown":
        return None, "the top contributor is the unknown segment"
    return top, "the top contributor's share and change are both above the thresholds"


def history(
    monthly: dict[date, Decimal], complete: set[date], month: date, since: date | None = None
) -> dict[str, Any]:
    """Rank this month's change among the monthly changes in the 13 months ending at `month`.
    Only changes between two consecutive complete months are counted. Months before `since`,
    where the dataset starts, are left out: they are missing, not zero."""
    months = [add_months(month, -i) for i in range(HISTORY_MONTHS - 1, -1, -1)]
    if since is not None:
        months = [m for m in months if m >= since.replace(day=1)]
    series = [
        {"month": m, "revenue": monthly.get(m, ZERO), "complete": m in complete} for m in months
    ]
    changes = [
        {"month": cur["month"], "change": cur["revenue"] - prev["revenue"]}
        for prev, cur in zip(series, series[1:], strict=False)
        if prev["complete"] and cur["complete"]
    ]
    base = {"month": month, "months": series, "changes": changes}
    current = next((c for c in changes if c["month"] == month), None)
    if current is None:
        return {
            **base,
            "status": "not_available",
            "reason": "this month or the month before it is not complete",
        }
    value = current["change"]
    values = [c["change"] for c in changes]
    if value < 0:
        direction, rank = "decline", 1 + sum(1 for v in values if v < value)
    elif value > 0:
        direction, rank = "increase", 1 + sum(1 for v in values if v > value)
    else:
        direction, rank = "no change", None
    n = len(values)
    if rank == 1:
        label = f"largest {direction} among the last {n} monthly changes"
    elif rank:
        label = f"#{rank} largest {direction} among the last {n} monthly changes"
    else:
        label = "no change from the previous month"
    return {
        **base,
        "status": "ok",
        "change": value,
        "direction": direction,
        "rank": rank,
        "of_n": n,
        "median_abs_change": statistics.median(abs(v) for v in values),
        "label": label,
    }


# --------------------------------------------------------------------------- orchestration


def _run(ds: DatasetInfo, sql: str, params: dict, ctx: AuditContext) -> executor.QueryResult:
    result = executor.execute(
        ds.dataset_id, sql, params, origin="template", audit_ctx=ctx, metric_key="revenue"
    )
    if not result.ok:
        detail = result.rejection.reason if result.rejection else result.error
        raise RcaError(f"RCA query {result.status}: {detail}", status=500)
    if result.truncated:
        raise RcaError("an RCA query hit the row limit; its segments would not sum", status=500)
    return result


def run_rca(
    ds: DatasetInfo,
    current: Period,
    ctx: AuditContext,
    *,
    baseline: Period | None = None,
    dimensions: list[str] | None = None,
    metric: str = "revenue",
) -> dict[str, Any]:
    settings = get_settings()
    tolerance = Decimal(str(settings.rca_residual_tolerance))
    if metric != "revenue":
        raise RcaError("root-cause analysis supports the revenue metric only")
    dims = list(dict.fromkeys(dimensions or DEFAULT_DIMENSIONS))
    unknown = [d for d in dims if d not in DIMENSIONS]
    if unknown:
        raise RcaError(f"unknown dimensions {unknown}; allowed: {list(DIMENSIONS)}")
    absent = [d for d in dims if not ds.has_dimension(d)]
    dims = [d for d in dims if d not in absent]
    if current.start > current.end:
        raise RcaError("current.start must be on or before current.end")
    baseline = baseline or default_baseline(current)
    if baseline.start > baseline.end:
        raise RcaError("baseline.start must be on or before baseline.end")
    same_period = baseline == current
    if not same_period and baseline.overlaps(current):
        raise RcaError("the baseline must not overlap the current period")

    templates = get_rca_templates()
    label = "net revenue" if ds.net_available else "item revenue"
    aov_label = "Net AOV" if ds.net_available else "Item AOV"
    ev = EvidenceBuilder(ds.currency)
    caveats: list[str] = []
    if label == "item revenue":
        caveats.append(item_revenue_caveat(ds))
    if absent:
        caveats.append(
            "No breakdown by "
            + " or ".join(d.replace("_", " ") for d in absent)
            + ": this dataset does not record it."
        )
    partial = sorted(
        set(incomplete_months(ds, current.start, current.end))
        | set(incomplete_months(ds, baseline.start, baseline.end))
    )
    status = "partial_period" if partial else "ok"
    if partial:
        caveats.append(
            "The periods include incomplete months: "
            + ", ".join(m.strftime("%Y-%m") for m in partial)
        )
    params = {
        "cur_start": current.start,
        "cur_end": current.end,
        "base_start": baseline.start,
        "base_end": baseline.end,
    }
    p_cur = {"current": current.as_dict()}
    p_base = {"baseline": baseline.as_dict()}
    p_both = {**p_cur, **p_base}

    # 1–2. Totals and the exact bridge.
    totals_q = _run(ds, templates["totals"], params, ctx)
    row = totals_q.dicts()[0]
    totals = bridge(
        _num(row["r0"]), int(row["n0"] or 0), _num(row["r1"]), int(row["n1"] or 0), tolerance
    )
    delta = totals["delta_revenue"]
    rev = {"metric_key": "revenue", "measure_used": label, "status": status}
    qid = {"source_query_id": totals_q.query_id}
    for key, name, unit, period, extra in (
        ("revenue0", "Revenue, baseline", "currency", p_base, rev),
        ("revenue1", "Revenue, current", "currency", p_cur, rev),
        ("delta_revenue", "Revenue change", "currency", p_both, rev),
        ("growth", "Revenue growth", "ratio", p_both, rev),
        ("orders0", "Orders, baseline", "count", p_base, {"metric_key": "order_volume"}),
        ("orders1", "Orders, current", "count", p_cur, {"metric_key": "order_volume"}),
        ("delta_orders", "Order change", "count", p_both, {"metric_key": "order_volume"}),
        ("aov0", f"{aov_label}, baseline", "currency", p_base, {"metric_key": "aov"}),
        ("aov1", f"{aov_label}, current", "currency", p_cur, {"metric_key": "aov"}),
        ("delta_aov", f"{aov_label} change", "currency", p_both, {"metric_key": "aov"}),
        ("volume_effect", "Volume effect", "currency", p_both, rev),
        ("aov_effect", "AOV effect", "currency", p_both, rev),
        ("residual", "Bridge residual", "currency", p_both, rev),
    ):
        ev.attach(totals, key, name, unit, period=period, **qid, **extra)
    if same_period:
        caveats.append("The current and baseline periods are the same; there is no change.")
    elif delta == 0:
        caveats.append("Revenue did not change between the periods; there is nothing to attribute.")

    # 3. Segment contributions per dimension.
    def attach_segments(result: dict, query_id: int, parent: dict | None = None) -> None:
        base_filters = {"dimension": result["dimension"], **({"within": parent} if parent else {})}
        within = f" within {parent['segment']}" if parent else ""
        for s in result["segments"] + ([result["other"]] if result["other"] else []):
            f = {**base_filters, "segment": s["segment"]}
            name = f"{s['segment']} ({result['dimension']}{within})"
            common = {"filters": f, "source_query_id": query_id, "status": status}
            for key, what, unit, period in (
                ("revenue0", "revenue, baseline", "currency", p_base),
                ("revenue1", "revenue, current", "currency", p_cur),
                ("delta", "revenue change", "currency", p_both),
                ("share", "share of the change", "ratio", p_both),
                ("grouped_segments", "segments grouped", "count", p_both),
            ):
                ev.attach(s, key, f"{name} {what}", unit, period=period,
                          metric_key="revenue", measure_used=label, **common)  # fmt: skip
            for key, what, unit, period, metric_key in (
                ("orders0", "orders, baseline", "count", p_base, "order_volume"),
                ("orders1", "orders, current", "count", p_cur, "order_volume"),
                ("orders_change", "order change", "count", p_both, "order_volume"),
                ("aov0", f"{aov_label}, baseline", "currency", p_base, "aov"),
                ("aov1", f"{aov_label}, current", "currency", p_cur, "aov"),
                ("aov_change", f"{aov_label} change", "currency", p_both, "aov"),
            ):
                ev.attach(s, key, f"{name} {what}", unit, period=period,
                          metric_key=metric_key, **common)  # fmt: skip

    dimension_results = []
    for dim in dims:
        q = _run(ds, render_segments(templates, dim), params, ctx)
        result = contributions(dim, q.dicts(), delta, settings.rca_top_segments, tolerance)
        attach_segments(result, q.query_id)
        dimension_results.append(result)

    # 5. Ranking.
    contributors, offsets = rank_factors(dimension_results, delta)

    # 6. Drill-down, at most one level.
    top, reason = drill_decision(
        contributors,
        totals["revenue0"],
        Decimal(str(settings.rca_drill_min_share)),
        Decimal(str(settings.rca_drill_min_change_ratio)),
    )
    child = DRILL_CHILD[top["dimension"]] if top else None
    if child and not ds.has_dimension(child):
        top, reason = None, f"this dataset has no {child} data to look into"
    drilldown: dict[str, Any] = {"triggered": False, "reason": reason}
    if top is not None:
        parent = {"dimension": top["dimension"], "segment": top["segment"]}
        q = _run(
            ds,
            render_segments(templates, child, top["dimension"]),
            {**params, "parent": top["segment"]},
            ctx,
        )
        result = contributions(child, q.dicts(), top["delta"], settings.rca_top_segments, tolerance)
        attach_segments(result, q.query_id, parent)
        drilldown = {"triggered": True, "reason": reason, "parent": parent, **result}

    # 4. Cancellations and refunds.
    if ds.capability("cancellations") == "present":
        cq = _run(ds, templates["cancellations"], params, ctx)
        c = cq.dicts()[0]
        cancellations: dict[str, Any] = {
            "status": "ok",
            "orders0": c["orders0"],
            "cancelled0": c["cancelled0"],
            "cancelled_value0": _num(c["cancelled_value0"]),
            "rate0": Decimal(c["cancelled0"]) / c["orders0"] if c["orders0"] else None,
            "orders1": c["orders1"],
            "cancelled1": c["cancelled1"],
            "cancelled_value1": _num(c["cancelled_value1"]),
            "rate1": Decimal(c["cancelled1"]) / c["orders1"] if c["orders1"] else None,
        }
        for key, name, unit, period, metric_key in (
            ("orders0", "Orders placed, baseline", "count", p_base, "cancellation_rate"),
            ("cancelled0", "Cancelled orders, baseline", "count", p_base, "cancellation_rate"),
            ("cancelled_value0", "Cancelled order value, baseline", "currency", p_base,
             "cancelled_order_value"),
            ("rate0", "Cancellation rate, baseline", "ratio", p_base, "cancellation_rate"),
            ("orders1", "Orders placed, current", "count", p_cur, "cancellation_rate"),
            ("cancelled1", "Cancelled orders, current", "count", p_cur, "cancellation_rate"),
            ("cancelled_value1", "Cancelled order value, current", "currency", p_cur,
             "cancelled_order_value"),
            ("rate1", "Cancellation rate, current", "ratio", p_cur, "cancellation_rate"),
        ):  # fmt: skip
            ev.attach(cancellations, key, name, unit, period=period, metric_key=metric_key,
                      source_query_id=cq.query_id, status=status)  # fmt: skip
    else:
        keys = ("orders", "cancelled", "cancelled_value", "rate")
        cancellations = {
            **{f"{k}{i}": None for i in (0, 1) for k in keys},
            "status": "not_available",
            "missing": [
                f"cancellations data is {ds.capability('cancellations')} in this dataset "
                "(needs present)"
            ],
            "evidence_id": ev.add("Cancellations", None, "count", period=p_both,
                                  metric_key="cancellation_rate", status="not_available"),
        }  # fmt: skip

    if ds.capability("refunds") == "present":
        rq = _run(ds, templates["refunds"], params, ctx)
        r = rq.dicts()[0]
        refunds: dict[str, Any] = {
            "status": "ok",
            "refunds0": _num(r["refunds0"]),
            "rate0": _num(r["refunds0"]) / _num(r["item0"]) if r["item0"] else None,
            "refunds1": _num(r["refunds1"]),
            "rate1": _num(r["refunds1"]) / _num(r["item1"]) if r["item1"] else None,
        }
        for key, name, unit, period, metric_key in (
            ("refunds0", "Refunds, baseline", "currency", p_base, "refund_rate_value"),
            ("rate0", "Refund rate (value), baseline", "ratio", p_base, "refund_rate_value"),
            ("refunds1", "Refunds, current", "currency", p_cur, "refund_rate_value"),
            ("rate1", "Refund rate (value), current", "ratio", p_cur, "refund_rate_value"),
        ):
            ev.attach(refunds, key, name, unit, period=period, metric_key=metric_key,
                      source_query_id=rq.query_id, status=status)  # fmt: skip
    else:
        missing = f"refunds data is {ds.capability('refunds')} in this dataset (needs present)"
        refunds = {
            "status": "not_available",
            "missing": [missing],
            "evidence_id": ev.add(
                "Refund impact",
                None,
                "currency",
                period=p_both,
                metric_key="refund_rate_value",
                status="not_available",
            ),  # fmt: skip
        }

    # 7. Historical context (current period = one calendar month).
    if whole_months(current) == 1:
        window = Period(add_months(current.start, -(HISTORY_MONTHS - 1)), current.end)
        hq = _run(ds, templates["monthly"], {"cur_start": window.start, "cur_end": window.end}, ctx)
        monthly = {row["month"]: _num(row["revenue"]) for row in hq.dicts()}
        hist = history(monthly, set(ds.complete_months), current.start, ds.coverage_start)
        common = {"metric_key": "revenue", "measure_used": label, "source_query_id": hq.query_id}
        for m in hist["months"]:
            period = {"month": m["month"]}
            ev.attach(m, "revenue", f"Revenue {m['month']:%Y-%m}", "currency",
                      period=period, status="ok" if m["complete"] else "partial_period",
                      **common)  # fmt: skip
        for ch in hist["changes"]:
            ev.attach(ch, "change", f"Revenue change {ch['month']:%Y-%m} vs previous month",
                      "currency", period={"month": ch["month"]}, **common)  # fmt: skip
        if hist["status"] == "ok":
            hp = {"window": window.as_dict()}
            ev.attach(hist, "change", "Month-over-month revenue change", "currency",
                      period=p_cur, **common)  # fmt: skip
            ev.attach(hist, "rank", f"Rank of this change ({hist['direction']})", "rank",
                      period=hp, **common)  # fmt: skip
            ev.attach(hist, "of_n", "Monthly changes compared", "count", period=hp, **common)
            ev.attach(hist, "median_abs_change", "Median absolute monthly change", "currency",
                      period=hp, **common)  # fmt: skip
    else:
        hist = {
            "status": "not_applicable",
            "reason": "historical context is computed when the current period is one month",
        }

    return {
        "metric": metric,
        "measure_used": label,
        "status": status,
        "current": current.as_dict(),
        "baseline": baseline.as_dict(),
        "dimensions": dims,
        "totals": totals,
        "contributions": dimension_results,
        "contributors": contributors,
        "offsets": offsets,
        "drilldown": drilldown,
        "cancellations": cancellations,
        "refunds": refunds,
        "history": hist,
        "caveats": caveats,
        "evidence": ev.as_list(),
    }
