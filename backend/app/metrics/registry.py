"""Load metrics/registry.yaml, validate every template through sqlguard, sync to the DB.

`{group}` in a template is replaced only by the fixed expressions below. User text never
reaches the SQL: grains and dimensions are looked up by key, and unknown keys are refused.
"""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from sqlalchemy import text

from app.db import app_engine
from app.sqlguard.validator import Rejection, validate

REGISTRY_PATH = Path(__file__).resolve().parents[2] / "metrics" / "registry.yaml"

Dimension = Literal["category", "region", "state", "customer_type"]
DIMENSIONS: tuple[str, ...] = get_args(Dimension)

TOTAL_GROUP = "'total'"
GRAIN_EXPR = {
    "day": "order_date",
    "week": "CAST(DATE_TRUNC('week', order_date) AS DATE)",
    "month": "order_month",
}
DIMENSION_EXPR = {
    "region": "region",
    "state": "state",
    "customer_type": "CASE WHEN is_first_order THEN 'new' ELSE 'returning' END",
    "category": "l.category",  # line-grain templates only
}
KINDS = {"sum", "ratio", "growth", "cohort"}
MEASURES = {"resolved", "item", "net", "none"}
CAPABILITY_VALUES = {"present", "none", "unknown"}


class RegistryError(Exception):
    """The registry is invalid; the application must not start."""


@dataclass(frozen=True)
class Metric:
    key: str
    version: int
    display_name: str
    description: str
    formula: str
    unit: str
    kind: str
    measure: str
    requires: dict[str, tuple[str, ...]]
    grains: tuple[str, ...]
    allowed_dimensions: tuple[str, ...]
    template: str
    category_template: str | None = None
    fixed_dimension: str | None = None

    @property
    def template_sha256(self) -> str:
        source = self.template + "\n--category--\n" + (self.category_template or "")
        return hashlib.sha256(source.encode()).hexdigest()

    def render(self, grain: str | None = None, dimension: str | None = None) -> str:
        """The template with `{group}` replaced by a fixed expression (never user text)."""
        if grain and dimension:
            raise ValueError("use either a grain or a dimension, not both")
        if dimension == "category":
            if self.category_template is None:
                raise ValueError(f"{self.key} has no category template")
            return self.category_template.replace("{group}", DIMENSION_EXPR["category"])
        if dimension:
            group = DIMENSION_EXPR[dimension]
        elif grain:
            group = GRAIN_EXPR[grain]
        else:
            group = TOTAL_GROUP
        return self.template.replace("{group}", group)

    def variants(self) -> list[tuple[str | None, str | None]]:
        """Every (grain, dimension) combination the engine may render."""
        combos: list[tuple[str | None, str | None]] = [(None, None)]
        combos += [(g, None) for g in self.grains]
        combos += [(None, d) for d in self.allowed_dimensions]
        return combos


def _parse_metric(raw: dict) -> Metric:
    try:
        metric = Metric(
            key=raw["key"],
            version=int(raw["version"]),
            display_name=raw["display_name"],
            description=raw["description"],
            formula=raw["formula"],
            unit=raw["unit"],
            kind=raw["kind"],
            measure=raw["measure"],
            requires={k: tuple(v) for k, v in (raw.get("requires") or {}).items()},
            grains=tuple(raw.get("grains") or ()),
            allowed_dimensions=tuple(raw.get("allowed_dimensions") or ()),
            template=raw["template"],
            category_template=raw.get("category_template"),
            fixed_dimension=raw.get("fixed_dimension"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RegistryError(f"invalid metric entry {raw.get('key')!r}: {exc}") from exc
    problems = []
    if metric.kind not in KINDS:
        problems.append(f"unknown kind {metric.kind!r}")
    if metric.measure not in MEASURES:
        problems.append(f"unknown measure {metric.measure!r}")
    if set(metric.grains) - set(GRAIN_EXPR):
        problems.append(f"unknown grains {set(metric.grains) - set(GRAIN_EXPR)}")
    unknown_dims = set(metric.allowed_dimensions) - set(DIMENSION_EXPR)
    if unknown_dims:
        problems.append(f"unknown dimensions {unknown_dims}")
    if "category" in metric.allowed_dimensions and not metric.category_template:
        problems.append("category is allowed but there is no category_template")
    for cap, values in metric.requires.items():
        if set(values) - CAPABILITY_VALUES:
            problems.append(f"requires.{cap} has unknown values {values}")
    if problems:
        raise RegistryError(f"metric {metric.key}: " + "; ".join(problems))
    return metric


def validate_templates(metrics: dict[str, Metric]) -> None:
    """Every renderable variant of every template must pass sqlguard."""
    errors = []
    for metric in metrics.values():
        for grain, dimension in metric.variants():
            result = validate(metric.render(grain, dimension))
            if isinstance(result, Rejection):
                errors.append(f"{metric.key} ({grain or dimension or 'total'}): {result.reason}")
            elif set(result.params) != {"start", "end"}:
                errors.append(f"{metric.key}: template must use exactly :start and :end")
    if errors:
        raise RegistryError("invalid metric templates:\n  " + "\n  ".join(errors))


def read_registry(path: Path) -> dict[str, Any]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"cannot read {path}: {exc}") from exc


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, Metric]:
    document = read_registry(path)
    metrics: dict[str, Metric] = {}
    for raw in document.get("metrics") or []:
        metric = _parse_metric(raw)
        if metric.key in metrics:
            raise RegistryError(f"duplicate metric key {metric.key!r}")
        metrics[metric.key] = metric
    validate_templates(metrics)
    return metrics


@lru_cache
def get_registry() -> dict[str, Metric]:
    return load_registry()


def sync_registry(metrics: dict[str, Metric]) -> None:
    """Upsert into meta.metric_definitions; versions no longer in the YAML become inactive."""
    with app_engine().begin() as conn:
        conn.execute(text("UPDATE meta.metric_definitions SET is_active = false"))
        for m in metrics.values():
            conn.execute(
                text(
                    "INSERT INTO meta.metric_definitions (metric_key, version, display_name, "
                    "description, formula, unit, requires, allowed_dimensions, template_sha256, "
                    "is_active) VALUES (:k, :v, :dn, :d, :f, :u, :req, :dims, :sha, true) "
                    "ON CONFLICT (metric_key, version) DO UPDATE SET "
                    "display_name = EXCLUDED.display_name, description = EXCLUDED.description, "
                    "formula = EXCLUDED.formula, unit = EXCLUDED.unit, "
                    "requires = EXCLUDED.requires, "
                    "allowed_dimensions = EXCLUDED.allowed_dimensions, "
                    "template_sha256 = EXCLUDED.template_sha256, is_active = true"
                ),
                {
                    "k": m.key,
                    "v": m.version,
                    "dn": m.display_name,
                    "d": m.description,
                    "f": m.formula,
                    "u": m.unit,
                    "req": [f"{cap} in {'|'.join(vals)}" for cap, vals in m.requires.items()],
                    "dims": list(m.allowed_dimensions),
                    "sha": m.template_sha256,
                },
            )


def catalogue_entry(metric: Metric) -> dict:
    return {
        "key": metric.key,
        "version": metric.version,
        "display_name": metric.display_name,
        "description": metric.description,
        "formula": metric.formula,
        "unit": metric.unit,
        "requires": {k: list(v) for k, v in metric.requires.items()},
        "grains": list(metric.grains),
        "allowed_dimensions": list(metric.allowed_dimensions),
    }
