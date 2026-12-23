"""The ad-hoc path (spec 9.2, 9.3): retrieve_context → generate_sql (⟲ up to 2 repairs).

Each `generate_sql` step is one attempt: the LLM writes the SQL, and the executor validates
it with sqlguard and only then runs the re-rendered query as analyst_ro, auditing both
outcomes. Generation, validation and execution share one node so that the spec's bounds
(2 SQL repairs, 1 answer regeneration) fit within 12 steps. A
rejection or database error is fed back to the next attempt (the step is recorded as
'retry'); after 2 repairs (3 attempts) the run fails.

Evidence design: each numeric cell of the first 50 result rows is one evidence item,
labelled with the row's non-numeric values and the column name ("state=SP: orders").
Row numbers are kept out of labels and answers: they are not evidence values, so the
verifier would count them as unsupported numbers.
Identifier columns (order_id, customer_id, ...) are never turned into evidence.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.agent.context import build_context
from app.agent.evidence import EvidenceBuilder
from app.agent.nodes import Deps, audit_ctx, usage_update
from app.agent.prompts.sql import build_messages
from app.agent.schemas import SqlDraft
from app.audit.store import ID_COLUMNS
from app.metrics.engine import ITEM_REVENUE_CAVEAT
from app.sqlguard import executor

MAX_SQL_ATTEMPTS = 3  # the first query plus 2 repairs
EVIDENCE_ROWS = 50
_RATIO_WORDS = ("rate", "share", "ratio", "pct", "percent")
_MONEY_WORDS = ("revenue", "amount", "value", "price", "aov", "shipping", "freight",
                "refund", "discount", "sales", "payment", "ticket")  # fmt: skip


class SqlRepairsExhausted(RuntimeError):
    pass


def retrieve_context(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    return {"context": build_context(deps.ds, state["intent"].get("metric_keys"))}


def generate_sql(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    """One SQL attempt: the LLM writes a query, the executor validates it with sqlguard and
    runs it only if it passes. Both outcomes are audited in audit_queries."""
    messages = build_messages(state["question"], state["context"], state.get("sql_feedback", []))
    draft, usage = deps.llm.generate_structured(messages, SqlDraft)
    attempts = state.get("sql_attempts", 0) + 1
    update = {"sql": draft.sql, "sql_attempts": attempts, **usage_update(state, usage)}
    result = executor.execute(deps.ds.dataset_id, draft.sql, {}, "llm", audit_ctx(state))
    if result.ok:
        update["adhoc"] = {
            "columns": result.columns,
            "rows": result.rows[:EVIDENCE_ROWS],
            "row_count": result.row_count,
            "truncated": result.truncated,
            "query_id": result.query_id,
            "sql": result.sql,
        }
        return update
    if result.rejection:
        problem = f"rejected by the SQL validator ({result.rejection.code}): "
        problem += result.rejection.reason
    else:
        problem = f"the database returned an error ({result.status}): {result.error}"
    if attempts >= MAX_SQL_ATTEMPTS:
        raise SqlRepairsExhausted(
            f"no valid query after {MAX_SQL_ATTEMPTS} attempts "
            f"({MAX_SQL_ATTEMPTS - 1} repairs); last problem: {problem}"
        )
    feedback = [*state.get("sql_feedback", []), problem]
    return {**update, "adhoc": None, "sql_feedback": feedback, "_status": "retry"}


def after_sql(state: dict[str, Any]) -> str:
    return "build_evidence" if state.get("adhoc") else "generate_sql"


# --------------------------------------------------------------------------- evidence


def column_unit(column: str, value: Any) -> str:
    name = column.lower()
    if any(word in name for word in _RATIO_WORDS):
        return "ratio"
    if any(word in name for word in _MONEY_WORDS):
        return "currency"
    if isinstance(value, int) or (isinstance(value, Decimal) and value == value.to_integral()):
        return "count"
    return "number"


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def _text(value: Any) -> str:
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date().isoformat()
    if isinstance(value, datetime | date):
        return value.isoformat()
    return "null" if value is None else str(value)


def adhoc_evidence(
    ev: EvidenceBuilder, adhoc: dict[str, Any], revenue_label: str
) -> tuple[list[list[str]], list[str]]:
    """Evidence items for the rows; returns the ids per row and the caveats."""
    columns = adhoc["columns"]
    keep = [i for i, c in enumerate(columns) if c.lower() not in ID_COLUMNS]
    row_ids: list[list[str]] = []
    uses_revenue = False
    for row in adhoc["rows"]:
        dims = {columns[i]: _text(row[i]) for i in keep if not _is_number(row[i])}
        where = ", ".join(f"{k}={v}" for k, v in dims.items())
        ids = []
        for i in keep:
            if not _is_number(row[i]):
                continue
            column = columns[i]
            is_revenue = "revenue" in column.lower()
            uses_revenue = uses_revenue or is_revenue
            ids.append(
                ev.add(
                    f"{where}: {column}" if where else column,
                    row[i],
                    column_unit(column, row[i]),
                    filters=dims,
                    measure_used=revenue_label if is_revenue else None,
                    source_query_id=adhoc["query_id"],
                )
            )
        row_ids.append(ids)
    caveats = []
    if uses_revenue and revenue_label == "item revenue":
        caveats.append(ITEM_REVENUE_CAVEAT)
    if adhoc["row_count"] > EVIDENCE_ROWS:
        caveats.append(
            "The query returned more rows than the evidence covers; "
            "only the first rows are used."
        )
    if adhoc["truncated"]:
        caveats.append("The query result was cut at the row limit.")
    return row_ids, caveats
