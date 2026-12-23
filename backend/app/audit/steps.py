"""The node wrapper (spec 9.2, 10): every agent node writes its own audit_steps row.

`audited_node` wraps a node function `fn(state) -> update` and:
  - refuses to start once the run has used `max_steps` steps or passed its deadline;
  - inserts the step row first (so the queries the node runs can reference it) and sets
    `current_step`, which the executor uses to link audit_queries to the step;
  - raises StateViolation if the node tries to write a read-only key (dataset_id, ...);
  - records ok or failed, the attempt count, input and output summaries (2 KB each),
    the error and the latency, even when the node raises.

A node may put `_attempt` in its update (for example 2 after an LLM retry) and `_status`
("retry" when its work will be repeated, such as a rejected SQL query); the wrapper removes
both from the update and stores them on the step.
"""

import time
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any

from app.audit import store
from app.audit.store import AuditContext

# State keys too large for a step summary; they are summarised by size instead.
LARGE_KEYS = frozenset({"evidence", "rca", "results", "answer", "draft"})


class StateViolation(RuntimeError):
    """A node tried to change a read-only state key."""


class StepLimitExceeded(RuntimeError):
    pass


class RunTimeout(RuntimeError):
    pass


def _brief(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key in LARGE_KEYS and value is not None:
            out[key] = {"size": len(value)} if hasattr(value, "__len__") else "…"
        elif key not in ("deadline",):
            out[key] = value
    return out


def audited_node(
    name: str,
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    read_only: Iterable[str],
    max_steps: int,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    protected = frozenset(read_only)

    @wraps(fn)
    def node(state: dict[str, Any]) -> dict[str, Any]:
        steps = state.get("steps", 0)
        seq = steps + 1
        step_id = store.start_step(state["run_id"], seq, name, _brief(state))
        token = store.current_step.set(AuditContext(state["run_id"], step_id))
        started = time.perf_counter()
        attempt = 1
        status = "ok"
        try:
            if steps >= max_steps:
                raise StepLimitExceeded(f"the run reached the limit of {max_steps} steps")
            if time.monotonic() > state.get("deadline", float("inf")):
                raise RunTimeout("the run exceeded its time limit")
            update = dict(fn(state) or {})
            attempt = int(update.pop("_attempt", 1))
            status = str(update.pop("_status", "ok"))
            touched = protected & set(update)
            if touched:
                raise StateViolation(f"node {name!r} tried to change {sorted(touched)}")
        except Exception as exc:
            attempt = int(getattr(exc, "attempts", attempt))
            store.finish_step(
                step_id,
                "failed",
                attempt=attempt,
                error=f"{type(exc).__name__}: {exc}"[:2000],
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            raise
        finally:
            store.current_step.reset(token)
        store.finish_step(
            step_id,
            status,
            attempt=attempt,
            output_summary=_brief(update),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return {**update, "steps": seq}

    return node
