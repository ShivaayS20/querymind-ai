"""Agent nodes (spec 9.2). Each node takes the state and returns an update.

Nodes get their dependencies (the LLM provider and the dataset) from `Deps`, bound by
`app.agent.graph.build_graph`. The dataset comes from the API (ownership already checked),
never from LLM output.
"""

from dataclasses import dataclass

from app.audit.store import AuditContext
from app.llm.base import LLMProvider
from app.metrics.engine import DatasetInfo


@dataclass(frozen=True)
class Deps:
    llm: LLMProvider
    ds: DatasetInfo


def audit_ctx(state: dict) -> AuditContext:
    """The run's context; the executor links each query to the current step itself."""
    return AuditContext(run_id=state["run_id"])


def usage_update(state: dict, usage) -> dict:
    """Accumulate the run's token usage after an LLM call."""
    return {
        "llm_model": usage.model,
        "prompt_tokens": state.get("prompt_tokens", 0) + usage.prompt_tokens,
        "completion_tokens": state.get("completion_tokens", 0) + usage.completion_tokens,
        "_attempt": usage.attempts,
    }
