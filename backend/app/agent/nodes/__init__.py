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
