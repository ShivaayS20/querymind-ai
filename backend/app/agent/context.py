"""retrieve_context for the ad-hoc path (spec 9.2): views and columns from catalog.yaml,
the relevant metric definitions, the canonical rules and 3 worked examples."""

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.metrics.engine import DatasetInfo
from app.metrics.registry import get_registry

CATALOG_PATH = Path(__file__).with_name("catalog.yaml")
DEFAULT_METRICS = ("revenue", "order_volume", "aov")


@lru_cache
def load_catalog() -> dict[str, Any]:
    with CATALOG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_context(ds: DatasetInfo, metric_keys: list[str] | None) -> str:
    catalog = load_catalog()
    registry = get_registry()
    lines = ["Views (the only tables you may query):"]
    for view, spec in catalog["views"].items():
        lines.append(f"{view} — {spec['grain']}")
        lines += [f"  {col}: {desc}" for col, desc in spec["columns"].items()]
    lines.append("\nMetric definitions:")
    for key in [k for k in (metric_keys or DEFAULT_METRICS) if k in registry]:
        m = registry[key]
        lines.append(f"- {m.display_name} ({key}): {m.description} Formula: {m.formula}")
    lines.append("\nRules:")
    lines += [f"- {rule}" for rule in catalog["rules"]]
    months = sorted(ds.complete_months)
    span = f"{months[0]:%Y-%m} to {months[-1]:%Y-%m}" if months else "none"
    lines.append(
        f"\nDataset: data from {ds.coverage_start} to {ds.coverage_end}; complete months "
        f"{span}; capabilities {ds.capabilities}."
    )
    lines.append("\nExamples:")
    for ex in catalog["examples"]:
        lines.append(f"Question: {ex['question']}\nSQL: {ex['sql']}")
    return "\n".join(lines)
