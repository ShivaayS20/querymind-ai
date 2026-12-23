"""RCA SQL templates from metrics/registry.yaml (`rca_templates`), validated through sqlguard.

`{group}` and `{filter}` are replaced only by the fixed expressions below; a drill-down
segment value is always bound as :parent, never placed in the SQL text.
"""

from functools import lru_cache
from pathlib import Path

import yaml

from app.metrics.registry import REGISTRY_PATH, RegistryError
from app.sqlguard.validator import Rejection, validate

DIMENSIONS = ("category", "region", "state", "customer_type")
DEFAULT_DIMENSIONS = ("category", "region", "customer_type")

# Order-grain expressions (analytics.order_facts).
ORDER_GROUP = {
    "region": "region",
    "state": "state",
    "customer_type": "CASE WHEN is_first_order THEN 'new' ELSE 'returning' END",
}
# Line-grain expressions (the `l` CTE of segments_line).
LINE_GROUP = {
    "category": "l.category",
    "region": "l.region",
    "state": "l.state",
    "customer_type": "CASE WHEN l.is_first_order THEN 'new' ELSE 'returning' END",
}
# Drill-down: parent dimension -> child dimension (spec 8 step 6; state follows region).
DRILL_CHILD = {
    "category": "region",
    "region": "category",
    "customer_type": "category",
    "state": "category",
}
NAMES = ("totals", "segments", "segments_line", "cancellations", "refunds", "monthly")
PARAMS = frozenset({"cur_start", "cur_end", "base_start", "base_end", "parent"})


def render_segments(templates: dict[str, str], dimension: str, parent: str | None = None) -> str:
    """Segment SQL for `dimension`, optionally within one segment of `parent` (drill-down)."""
    if dimension not in DIMENSIONS or (parent is not None and parent not in DIMENSIONS):
        raise KeyError(dimension if dimension not in DIMENSIONS else parent)
    if parent is None and dimension in ORDER_GROUP:
        return templates["segments"].replace("{group}", ORDER_GROUP[dimension])
    sql = templates["segments_line"].replace("{group}", LINE_GROUP[dimension])
    condition = f"AND {LINE_GROUP[parent]} = :parent" if parent else ""
    return sql.replace("{filter}", condition)


def variants(templates: dict[str, str]) -> list[tuple[str, str]]:
    """Every SQL text the engine may run, with a label, for startup validation."""
    out = [(name, templates[name]) for name in ("totals", "cancellations", "refunds", "monthly")]
    for dim in DIMENSIONS:
        out.append((f"segments:{dim}", render_segments(templates, dim)))
    for parent, child in DRILL_CHILD.items():
        out.append((f"drill:{parent}->{child}", render_segments(templates, child, parent)))
    return out


def load_rca_templates(path: Path = REGISTRY_PATH) -> dict[str, str]:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"cannot read {path}: {exc}") from exc
    templates = document.get("rca_templates") or {}
    missing = [n for n in NAMES if n not in templates]
    if missing:
        raise RegistryError(f"missing rca templates: {missing}")
    errors = []
    for label, sql in variants(templates):
        result = validate(sql)
        if isinstance(result, Rejection):
            errors.append(f"{label}: {result.reason}")
        elif set(result.params) - PARAMS:
            errors.append(f"{label}: unexpected parameters {set(result.params) - PARAMS}")
    if errors:
        raise RegistryError("invalid rca templates:\n  " + "\n  ".join(errors))
    return {name: templates[name] for name in NAMES}


@lru_cache
def get_rca_templates() -> dict[str, str]:
    return load_rca_templates()
