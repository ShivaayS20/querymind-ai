"""Payment reconciliation (spec 6.4). A quality check only: it never changes revenue.

Per order: expected = Σ(unit_price × quantity) + Σ shipping − known discounts + known tax;
paid = Σ payments (all types); diff = paid − expected.
Classes, in order of precedence:
  no_items               the order has no items         (info if cancelled, else warning)
  no_payments            items but no payments          (warning)
  invalid_payment        unknown type or amount <= 0    (warning)
  matched                |diff| <= tolerance            (info)
  overpaid_installments  diff > tolerance and a credit-card payment with > 1 installment
                         — possibly interest; the source does not confirm it (info)
  mismatch               any other |diff| > tolerance   (warning)
"""

import json
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, text

KNOWN_PAYMENT_TYPES = ("credit_card", "boleto", "voucher", "debit_card")

SEVERITY = {
    "no_payments": "warning",
    "invalid_payment": "warning",
    "matched": "info",
    "overpaid_installments": "info",
    "mismatch": "warning",
}

CLASSIFY_SQL = """
WITH items AS (
    SELECT order_id,
           SUM(unit_price * quantity) + SUM(shipping_amount)
             - COALESCE(SUM(discount_amount), 0) + COALESCE(SUM(tax_amount), 0) AS expected
    FROM core.order_items GROUP BY order_id
),
pays AS (
    SELECT order_id,
           SUM(amount) AS paid,
           bool_or(payment_type <> ALL(:known) OR amount <= 0) AS has_invalid,
           bool_or(payment_type = 'credit_card' AND installments > 1) AS has_installments
    FROM core.payments GROUP BY order_id
),
classified AS (
    SELECT o.order_id, o.is_valid, i.expected, p.paid - i.expected AS diff,
           CASE
               WHEN i.order_id IS NULL THEN 'no_items'
               WHEN p.order_id IS NULL THEN 'no_payments'
               WHEN p.has_invalid THEN 'invalid_payment'
               WHEN abs(p.paid - i.expected) <= :tol THEN 'matched'
               WHEN p.paid - i.expected > :tol AND p.has_installments THEN 'overpaid_installments'
               ELSE 'mismatch'
           END AS recon_class
    FROM core.orders o
    LEFT JOIN items i USING (order_id)
    LEFT JOIN pays p USING (order_id)
)
SELECT recon_class, is_valid, count(*) AS orders,
       COALESCE(SUM(diff), 0) AS sum_diff,
       COALESCE(SUM(abs(diff)), 0) AS sum_abs_diff,
       COALESCE(SUM(expected), 0) AS expected
FROM classified GROUP BY recon_class, is_valid
"""


@dataclass(frozen=True)
class DatasetFlag:
    warning: bool
    mismatch_order_rate: float
    mismatch_amount_rate: float


def dataset_flag(
    valid_orders: int,
    mismatch_valid_orders: int,
    expected_total: Decimal,
    mismatch_abs_amount: Decimal,
    max_order_rate: float,
    max_amount_rate: float,
) -> DatasetFlag:
    order_rate = mismatch_valid_orders / valid_orders if valid_orders else 0.0
    amount_rate = float(mismatch_abs_amount / expected_total) if expected_total else 0.0
    return DatasetFlag(
        warning=order_rate > max_order_rate or amount_rate > max_amount_rate,
        mismatch_order_rate=order_rate,
        mismatch_amount_rate=amount_rate,
    )


def reconcile(
    conn: Connection,
    dataset_id: int,
    tolerance: float,
    max_order_rate: float,
    max_amount_rate: float,
) -> dict:
    """Classify every order (RLS-bound to the dataset) and write the summary issues."""
    rows = conn.execute(
        text(CLASSIFY_SQL), {"known": list(KNOWN_PAYMENT_TYPES), "tol": Decimal(str(tolerance))}
    ).all()

    summary: dict[str, dict] = {}
    valid_orders = 0
    expected_total = Decimal(0)
    for r in rows:
        if r.is_valid:
            valid_orders += r.orders
            expected_total += r.expected
        if r.recon_class == "no_items":
            # Split by validity: info when cancelled, warning when valid.
            key = f"no_items_{'valid' if r.is_valid else 'cancelled'}"
            severity = "warning" if r.is_valid else "info"
        else:
            key, severity = r.recon_class, SEVERITY[r.recon_class]
        entry = summary.setdefault(
            key,
            {
                "class": r.recon_class,
                "severity": severity,
                "orders": 0,
                "valid_orders": 0,
                "sum_diff": Decimal(0),
                "sum_abs_diff": Decimal(0),
                "valid_sum_abs_diff": Decimal(0),
            },
        )
        entry["orders"] += r.orders
        entry["sum_diff"] += r.sum_diff
        entry["sum_abs_diff"] += r.sum_abs_diff
        if r.is_valid:
            entry["valid_orders"] += r.orders
            entry["valid_sum_abs_diff"] += r.sum_abs_diff

    mismatch = summary.get("mismatch", {})
    flag = dataset_flag(
        valid_orders,
        mismatch.get("valid_orders", 0),
        expected_total,
        mismatch.get("valid_sum_abs_diff", Decimal(0)),
        max_order_rate,
        max_amount_rate,
    )

    for entry in summary.values():
        conn.execute(
            text(
                "INSERT INTO meta.data_quality_issues (dataset_id, check_name, severity, "
                "affected_rows, amount, action_taken, details) "
                "VALUES (:ds, 'reconciliation', :sev, :n, :amount, 'kept', CAST(:d AS jsonb))"
            ),
            {
                "ds": dataset_id,
                "sev": entry["severity"],
                "n": entry["orders"],
                "amount": round(entry["sum_abs_diff"], 2),
                "d": json.dumps(
                    {
                        "class": entry["class"],
                        "valid_orders": entry["valid_orders"],
                        "sum_diff": str(round(entry["sum_diff"], 2)),
                    }
                ),
            },
        )
    conn.execute(
        text(
            "INSERT INTO meta.data_quality_issues (dataset_id, check_name, severity, "
            "affected_rows, amount, action_taken, details) "
            "VALUES (:ds, 'reconciliation_dataset', :sev, :n, :amount, 'kept', CAST(:d AS jsonb))"
        ),
        {
            "ds": dataset_id,
            "sev": "warning" if flag.warning else "info",
            "n": mismatch.get("valid_orders", 0),
            "amount": round(mismatch.get("valid_sum_abs_diff", Decimal(0)), 2),
            "d": json.dumps(
                {
                    "warning": flag.warning,
                    "valid_orders": valid_orders,
                    "expected_total": str(round(expected_total, 2)),
                    "mismatch_order_rate": flag.mismatch_order_rate,
                    "mismatch_amount_rate": flag.mismatch_amount_rate,
                    "max_order_rate": max_order_rate,
                    "max_amount_rate": max_amount_rate,
                    "tolerance": tolerance,
                }
            ),
        },
    )
    return {"classes": summary, "flag": flag}
