"""Compute registry metrics for a dataset (spec 7.2).

`compute` checks capabilities first (unmet → not_available, no query), resolves the
revenue measure and its label, runs the template through sqlguard, computes ratios and
growth in code, and flags periods that touch incomplete months.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.audit.store import AuditContext
from app.metrics.registry import Metric, get_registry
from app.sqlguard import executor

ITEM_REVENUE_CAVEAT = (
    "Refunds and discounts are not recorded in this dataset; "
    "revenue is before refunds and discounts."
)
KNOWN = ("present", "none")


class MetricError(Exception):
    """A metric request that cannot be served (bad grain/dimension or a failed query)."""

    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class DatasetInfo:
    dataset_id: int
    capabilities: dict[str, str]
    complete_months: tuple[date, ...]
    coverage_start: date | None
    coverage_end: date | None
    currency: str = "BRL"

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "DatasetInfo":
        return cls(
            dataset_id=row["dataset_id"],
            capabilities=dict(row.get("capabilities") or {}),
            complete_months=tuple(row.get("complete_months") or ()),
            coverage_start=row.get("coverage_start"),
            coverage_end=row.get("coverage_end"),
            currency=row.get("currency") or "BRL",
        )

    def capability(self, name: str) -> str:
        return self.capabilities.get(name, "unknown")

    @property
    def net_available(self) -> bool:
        return self.capability("refunds") in KNOWN and self.capability("discounts") in KNOWN


# --------------------------------------------------------------------------- helpers


def missing_requirements(metric: Metric, ds: DatasetInfo) -> list[str]:
    return [
        f"{cap} data is {ds.capability(cap)} in this dataset (needs {' or '.join(allowed)})"
        for cap, allowed in metric.requires.items()
        if ds.capability(cap) not in allowed
    ]


def measure_label(metric: Metric, ds: DatasetInfo) -> str | None:
    if metric.measure == "resolved":
        if metric.key == "aov":
            return "Net AOV" if ds.net_available else "Item AOV"
        return "net revenue" if ds.net_available else "item revenue"
    return {"item": "item revenue", "net": "net revenue"}.get(metric.measure)


def months_between(start: date, end: date) -> list[date]:
    months, current = [], start.replace(day=1)
    while current <= end:
        months.append(current)
        current = (current + timedelta(days=32)).replace(day=1)
    return months


def incomplete_months(ds: DatasetInfo, start: date, end: date) -> list[date]:
    complete = set(ds.complete_months)
    return [m for m in months_between(start, end) if m not in complete]


def previous_period(start: date, end: date) -> tuple[date, date]:
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


def buckets(grain: str, start: date, end: date) -> list[date]:
    if grain == "month":
        return months_between(start, end)
    if grain == "week":
        first = start - timedelta(days=start.weekday())
        return [first + timedelta(weeks=i) for i in range((end - first).days // 7 + 1)]
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def ratio(num: Any, den: Any) -> Decimal | None:
    if num is None or not den:
        return None
    return Decimal(num) / Decimal(den)


def change(current: Decimal | None, prior: Decimal | None) -> Decimal | None:
    if current is None or not prior:
        return None
    return (Decimal(current) - Decimal(prior)) / Decimal(prior)


def _run(
    ds: DatasetInfo,
    metric: Metric,
    sql: str,
    start: date,
    end: date,
    ctx: AuditContext,
) -> executor.QueryResult:
    result = executor.execute(
        ds.dataset_id,
        sql,
        {"start": start, "end": end},
        origin="template",
        audit_ctx=ctx,
        metric_key=metric.key,
    )
    if not result.ok:
        detail = result.rejection.reason if result.rejection else result.error
        raise MetricError(f"query for {metric.key} {result.status}: {detail}", status=500)
    return result


# --------------------------------------------------------------------------- compute


def compute(
    ds: DatasetInfo,
    key: str,
    start: date,
    end: date,
    ctx: AuditContext,
    *,
    grain: str | None = None,
    dimension: str | None = None,
) -> dict[str, Any]:
    registry = get_registry()
    if key not in registry:
        raise MetricError(f"unknown metric {key!r}", status=404)
    metric = registry[key]
    if start > end:
        raise MetricError("start must be on or before end")
    if grain and dimension:
        raise MetricError("use either grain or dimension, not both")
    if grain and grain not in metric.grains:
        raise MetricError(f"{key} does not support grain {grain!r}; allowed: {list(metric.grains)}")
    if dimension and dimension not in metric.allowed_dimensions:
        raise MetricError(
            f"{key} does not support dimension {dimension!r}; "
            f"allowed: {list(metric.allowed_dimensions)}"
        )
    if metric.fixed_dimension and not grain:
        dimension = metric.fixed_dimension

    label = measure_label(metric, ds)
    out: dict[str, Any] = {
        "metric": metric.key,
        "version": metric.version,
        "display_name": metric.display_name,
        "unit": metric.unit,
        "measure_used": label,
        "period": {"start": start, "end": end},
        "grain": grain,
        "dimension": dimension,
        "status": "ok",
        "caveats": [],
        "missing": [],
        "value": None,
        "series": None,
        "breakdown": None,
        "query_ids": [],
    }

    missing = missing_requirements(metric, ds)
    if missing:
        out.update(status="not_available", missing=missing)
        out["caveats"].append(f"{metric.display_name} is not available: " + "; ".join(missing))
        return out

    if label in ("item revenue", "Item AOV"):
        out["caveats"].append(ITEM_REVENUE_CAVEAT)

    periods = [(start, end)]
    if metric.kind == "growth":
        prior_start, prior_end = previous_period(start, end)
        periods.append((prior_start, prior_end))
        out["prior_period"] = {"start": prior_start, "end": prior_end}
    partial = sorted({m for s, e in periods for m in incomplete_months(ds, s, e)})
    if partial:
        out["status"] = "partial_period"
        out["caveats"].append(
            "The period includes incomplete months: "
            + ", ".join(m.strftime("%Y-%m") for m in partial)
        )

    sql = metric.render(grain, dimension)

    if metric.kind == "growth":
        current = _scalar(_run(ds, metric, sql, start, end, ctx), out)
        prior = _scalar(_run(ds, metric, sql, *periods[1], ctx), out)
        out.update(current=current, prior=prior, value=change(current, prior))
        if not prior:
            out["caveats"].append("Growth is undefined because the prior period value is 0.")
        return out

    result = _run(ds, metric, sql, start, end, ctx)
    out["query_ids"].append(result.query_id)
    rows = result.dicts()

    if metric.kind == "cohort":
        out["breakdown"] = _cohorts(rows)
        return out

    def value_of(row: dict) -> Decimal | int | None:
        if metric.kind == "ratio":
            return ratio(row["num"], row["den"])
        return row["value"]  # numeric → Decimal, COUNT → int

    if grain:
        by_bucket = {row["bucket"]: value_of(row) for row in rows}
        empty = None if metric.kind == "ratio" else 0
        out["series"] = [
            {"period": b, "value": by_bucket.get(b, empty)} for b in buckets(grain, start, end)
        ]
    elif dimension:
        out["breakdown"] = sorted(
            (
                {
                    "segment": row["bucket"] if row["bucket"] is not None else "unknown",
                    "value": value_of(row),
                }
                for row in rows
            ),
            key=lambda item: (item["value"] is None, -(item["value"] or 0)),
        )
    else:
        row = rows[0] if rows else None
        if metric.kind == "ratio":
            out["value"] = value_of(row) if row else None
            out["numerator"] = row["num"] if row else 0
            out["denominator"] = row["den"] if row else 0
        else:
            out["value"] = value_of(row) if row else 0
    return out


def _scalar(result: executor.QueryResult, out: dict) -> Decimal:
    out["query_ids"].append(result.query_id)
    rows = result.dicts()
    return Decimal(rows[0]["value"]) if rows and rows[0]["value"] is not None else Decimal(0)


def _cohorts(rows: list[dict]) -> list[dict]:
    cohorts: dict[date, dict] = {}
    for row in rows:
        entry = cohorts.setdefault(
            row["bucket"], {"cohort": row["bucket"], "cohort_size": row["den"], "retention": {}}
        )
        if row["n"] is not None:
            entry["retention"][int(row["n"])] = row["num"]
    result = []
    for entry in cohorts.values():
        size = entry["cohort_size"]
        result.append(
            {
                "cohort": entry["cohort"],
                "cohort_size": size,
                "retention": [
                    {
                        "n": n,
                        "retained": entry["retention"].get(n, 0),
                        "value": ratio(entry["retention"].get(n, 0), size),
                    }
                    for n in range(1, 7)
                ],
            }
        )
    return result


def catalogue(ds: DatasetInfo) -> list[dict[str, Any]]:
    from app.metrics.registry import catalogue_entry

    entries = []
    for metric in get_registry().values():
        missing = missing_requirements(metric, ds)
        entries.append(
            {
                **catalogue_entry(metric),
                "available": not missing,
                "missing": missing,
                "measure_used": measure_label(metric, ds),
            }
        )
    return entries


def dashboard(
    ds: DatasetInfo, start: date, end: date, ctx: AuditContext, *, grain: str = "month"
) -> dict[str, Any]:
    """KPIs vs the previous same-length period, the revenue series, top categories, regions."""
    prev_start, prev_end = previous_period(start, end)
    kpis = []
    caveats: list[str] = []
    for key in ("revenue", "order_volume", "aov"):
        current = compute(ds, key, start, end, ctx)
        prior = compute(ds, key, prev_start, prev_end, ctx)
        kpis.append(
            {
                "metric": key,
                "display_name": current["display_name"],
                "unit": current["unit"],
                "measure_used": current["measure_used"],
                "value": current["value"],
                "previous": prior["value"],
                "change": change(current["value"], prior["value"]),
                "status": current["status"],
                "previous_status": prior["status"],
            }
        )
        for caveat in current["caveats"] + [f"Previous period: {c}" for c in prior["caveats"]]:
            if caveat not in caveats and caveat.removeprefix("Previous period: ") not in caveats:
                caveats.append(caveat)
    series = compute(ds, "revenue", start, end, ctx, grain=grain)
    categories = compute(ds, "revenue", start, end, ctx, dimension="category")
    regions = compute(ds, "revenue", start, end, ctx, dimension="region")
    return {
        "period": {"start": start, "end": end},
        "previous_period": {"start": prev_start, "end": prev_end},
        "measure_used": kpis[0]["measure_used"],
        "kpis": kpis,
        "revenue_series": {
            "grain": grain,
            "measure_used": series["measure_used"],
            "status": series["status"],
            "points": series["series"],
        },
        "top_categories": {
            "measure_used": categories["measure_used"],
            "segments": categories["breakdown"][:10],
        },
        "regions": {"measure_used": regions["measure_used"], "segments": regions["breakdown"]},
        "caveats": caveats,
    }
