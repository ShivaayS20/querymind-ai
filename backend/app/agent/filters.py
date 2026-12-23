"""Filter-value check (spec 9.1): requested values must exist in the dataset.

The distinct values of a dimension come from a fixed template query, run through sqlguard
as analyst_ro like every other analytical query. customer_type has fixed values.
"""

from typing import Any

from app.audit.store import AuditContext
from app.metrics.engine import DatasetInfo
from app.sqlguard import executor

FIXED_VALUES = {"customer_type": ("new", "returning")}
VALUE_QUERIES = {
    "region": "SELECT DISTINCT region AS value FROM analytics.order_facts "
    "WHERE region IS NOT NULL ORDER BY 1",
    "state": "SELECT DISTINCT state AS value FROM analytics.order_facts "
    "WHERE state IS NOT NULL ORDER BY 1",
    "category": "SELECT DISTINCT category AS value FROM analytics.order_line_facts "
    "WHERE category IS NOT NULL ORDER BY 1",
}


class FilterValueError(Exception):
    """An unknown filter value; the message is shown to the user as a clarification."""


def known_values(ds: DatasetInfo, dimension: str, ctx: AuditContext) -> list[str]:
    if dimension in FIXED_VALUES:
        return list(FIXED_VALUES[dimension])
    result = executor.execute(ds.dataset_id, VALUE_QUERIES[dimension], {}, "template", ctx)
    if not result.ok:
        detail = result.rejection.reason if result.rejection else result.error
        raise RuntimeError(f"filter value query for {dimension} {result.status}: {detail}")
    return [str(row[0]) for row in result.rows]


def check_filters(
    ds: DatasetInfo, filters: list[dict[str, Any]], ctx: AuditContext
) -> list[dict[str, str]]:
    """The filters with values in the dataset's own spelling; FilterValueError if unknown."""
    checked = []
    for f in filters:
        values = known_values(ds, f["dimension"], ctx)
        by_key = {v.strip().casefold(): v for v in values}
        match = by_key.get(str(f["value"]).strip().casefold())
        if match is None:
            sample = ", ".join(values[:10]) + (", …" if len(values) > 10 else "")
            raise FilterValueError(
                f"I could not find {f['dimension']} \"{f['value']}\" in this dataset. "
                f"Known values: {sample or 'none'}."
            )
        checked.append({"dimension": f["dimension"], "value": match})
    return checked
