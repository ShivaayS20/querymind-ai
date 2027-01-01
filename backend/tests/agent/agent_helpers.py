"""Helpers for the agent tests: intents, audit row readers.

Dataset A (tests/fixtures/synthetic.py): complete months 2018-01 and 2018-02, coverage to
2018-03-03 (March is partial), item revenue only (refunds and discounts unknown).
  Feb 2018 valid orders: o3 100.00 (c1, SP), o5 85.50 (c3, BA) → revenue 185.50, 2 orders.
  Jan 2018 valid orders: o1 150.00, o2 30.00 → revenue 180.00.
"""

from typing import Any

from sqlalchemy import Connection, text

from app.metrics.engine import ITEM_REVENUE_CAVEAT

LAST_MONTH = {"current": {"kind": "relative", "unit": "month", "offset": -1}}


def intent(kind: str = "metric_lookup", **fields: Any) -> dict[str, Any]:
    return {"intent": kind, "metric_keys": [], "periods": {}, "dimensions": [], "filters": [],
            "clarification": None, **fields}  # fmt: skip


# A question about last month's revenue, and a draft answer that passes verification.
REVENUE = intent(metric_keys=["revenue"], periods=LAST_MONTH)
GOOD_DRAFT = {
    "summary": "Item revenue was R$ 185.50 in 2018-02.",
    "findings": [{"text": "Item revenue in 2018-02 was R$ 185.50.", "evidence_ids": ["E1"],
                  "kind": "context"}],
    "caveats": [ITEM_REVENUE_CAVEAT],
}  # fmt: skip


def run_row(conn: Connection, run_id: str) -> dict[str, Any]:
    return dict(
        conn.execute(text("SELECT * FROM meta.audit_runs WHERE run_id = :r"), {"r": run_id})
        .mappings()
        .one()
    )


def step_rows(conn: Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        text("SELECT * FROM meta.audit_steps WHERE run_id = :r ORDER BY seq"), {"r": run_id}
    ).mappings()
    return [dict(r) for r in rows]


def query_rows(conn: Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        text("SELECT * FROM meta.audit_queries WHERE run_id = :r ORDER BY query_id"),
        {"r": run_id},
    ).mappings()
    return [dict(r) for r in rows]


def nodes(conn: Connection, run_id: str) -> list[str]:
    return [s["node"] for s in step_rows(conn, run_id)]


def evidence_by_label(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["label"]: e for e in result["evidence"]}


def intent_calls(llm) -> int:
    return sum(1 for name, _ in llm.calls if name == "Intent")
