"""Shared helpers for API routes that run analytical queries as an audited run."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from app.api.errors import ApiError
from app.audit import store
from app.audit.store import AuditContext
from app.metrics.engine import MetricError
from app.rca.engine import RcaError


def json_numbers(value: Any) -> Any:
    """Exact Decimals from the engines become JSON numbers at the API boundary."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: json_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_numbers(v) for v in value]
    return value


def audited_run(
    user_id: int, dataset_id: int, label: str, fn: Callable[[AuditContext], dict]
) -> dict[str, Any]:
    """Run `fn` inside a meta.audit_runs row (route = 'api'); engine errors become ApiError."""
    ctx = store.start_run(user_id, dataset_id, route="api", question=label)
    try:
        result = fn(ctx)
    except (MetricError, RcaError) as exc:
        store.finish_run(ctx, "failed", str(exc))
        raise ApiError(exc.status, str(exc)) from exc
    except Exception as exc:
        store.finish_run(ctx, "failed", f"{type(exc).__name__}: {exc}")
        raise
    store.finish_run(ctx, "succeeded")
    return {**json_numbers(result), "run_id": str(ctx.run_id)}
