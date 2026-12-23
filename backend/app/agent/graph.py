"""The LangGraph workflow (spec 9.2).

classify_intent → resolve_periods → check_capabilities → route
  metric_lookup → build_plan → run_templates → build_evidence
  rca           → build_plan → decompose → build_evidence   (decompose runs the RCA engine,
                                                             which runs its own templates)
  adhoc         → retrieve_context → generate_sql (⟲ at most 2 repairs) → build_evidence
                  (each generate_sql step writes, validates with sqlguard and executes)
  forecast / anomaly → load_ml_results → build_evidence
  unsupported / clarification → respond
build_evidence → write_answer → verify_answer ─fail(1×)→ write_answer
                                              └fail again→ template_answer → respond
(a regeneration is skipped for the template answer when it would not fit in 12 steps)
→ respond

Every node is wrapped by `audited_node`: one audit_steps row per node, a 12-step limit,
the run deadline and the read-only dataset_id are enforced there.
"""

from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agent.nodes import Deps
from app.agent.nodes.adhoc import after_sql, generate_sql, retrieve_context
from app.agent.nodes.answer import (
    after_verify,
    build_evidence,
    respond,
    template_answer,
    verify_answer,
    write_answer,
)
from app.agent.nodes.ml import load_ml_results
from app.agent.nodes.plan import build_plan, decompose, run_templates
from app.agent.nodes.understand import check_capabilities, classify_intent, resolve_periods
from app.agent.schemas import READ_ONLY_KEYS, AgentState
from app.audit.steps import audited_node

MAX_STEPS = 12
RUN_TIMEOUT_SECONDS = 60

NODES = {
    "classify_intent": classify_intent,
    "resolve_periods": resolve_periods,
    "check_capabilities": check_capabilities,
    "build_plan": build_plan,
    "run_templates": run_templates,
    "decompose": decompose,
    "retrieve_context": retrieve_context,
    "generate_sql": generate_sql,
    "build_evidence": build_evidence,
    "write_answer": write_answer,
    "verify_answer": verify_answer,
    "template_answer": template_answer,
    "load_ml_results": load_ml_results,
    "respond": respond,
}


def after_checks(state: dict[str, Any]) -> str:
    route = state["route"]
    if route in ("metric_lookup", "rca"):
        return "build_plan"
    if route == "adhoc":
        return "retrieve_context"
    if route in ("forecast", "anomaly"):
        return "load_ml_results"
    return "respond"


def after_plan(state: dict[str, Any]) -> str:
    return "decompose" if state["plan"]["kind"] == "rca" else "run_templates"


def build_graph(deps: Deps, nodes: dict[str, Any] | None = None, *, max_steps: int = MAX_STEPS):
    """Compile the graph. `nodes` can replace node functions (tests use it)."""
    functions = {**NODES, **(nodes or {})}
    graph = StateGraph(AgentState)
    for name, fn in functions.items():
        graph.add_node(
            name,
            audited_node(
                name, partial(fn, deps=deps), read_only=READ_ONLY_KEYS, max_steps=max_steps
            ),
        )
    graph.add_edge(START, "classify_intent")
    graph.add_edge("classify_intent", "resolve_periods")
    graph.add_edge("resolve_periods", "check_capabilities")
    graph.add_conditional_edges(
        "check_capabilities",
        after_checks,
        {
            "build_plan": "build_plan",
            "retrieve_context": "retrieve_context",
            "load_ml_results": "load_ml_results",
            "respond": "respond",
        },
    )
    graph.add_edge("retrieve_context", "generate_sql")
    graph.add_conditional_edges(
        "generate_sql",
        after_sql,
        {"build_evidence": "build_evidence", "generate_sql": "generate_sql"},
    )
    graph.add_conditional_edges(
        "build_plan", after_plan, {"decompose": "decompose", "run_templates": "run_templates"}
    )
    graph.add_edge("run_templates", "build_evidence")
    graph.add_edge("decompose", "build_evidence")
    graph.add_edge("build_evidence", "write_answer")
    graph.add_edge("write_answer", "verify_answer")
    graph.add_conditional_edges(
        "verify_answer",
        partial(after_verify, max_steps=max_steps),
        {
            "respond": "respond",
            "write_answer": "write_answer",
            "template_answer": "template_answer",
        },
    )
    graph.add_edge("template_answer", "respond")
    graph.add_edge("load_ml_results", "build_evidence")
    graph.add_edge("respond", END)
    return graph.compile()
