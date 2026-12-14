"""Two small synthetic datasets written directly into core, with hand-calculated totals.

Dataset A — Olist-like capabilities (refunds, discounts, tax: unknown)
  customers: c1 (SP, SE), c2 (SP, SE), c3 (BA, NE)
  products : p1 toys, p2 books, p3 garden
  orders (all 2018):
    o1 c1 01-10 delivered  L1 p1 100.00 ship 10.00 | L2 p2 50.00 ship 5.00   item 150.00
    o2 c2 01-20 delivered  L1 p2 15.00 x2 ship 3.00                          item  30.00
    o3 c1 02-05 delivered  L1 p3 80.00 ship 8.00  | L2 p1 20.00 ship 2.00   item 100.00
    o4 c3 02-15 canceled   L1 p1 40.00 ship 4.00                             item  40.00 (invalid)
    o5 c3 02-25 delivered  L1 p3 60.00 ship 6.00  | L2 p2 25.50 ship 2.50   item  85.50
    o6 c2 03-03 shipped    L1 p1 70.00 ship 7.00                             item  70.00
  6 orders (1 cancelled), 9 lines, 3 categories, 2 states.
  First valid orders: o1 (c1), o2 (c2), o5 (c3; o4 is cancelled so it does not count).

Dataset B — capabilities present (refunds and discounts recorded)
  customers: d1 (MG, SE), d2 (RS, S)
  products : q1 electronics, q2 toys
  orders (all 2018):
    b1 d1 01-12 delivered    L1 q1 200.00 disc 20.00 ship 15.00   refund 50.00 -> net 130.00
    b2 d2 01-22 delivered    L1 q2 50.00 x2 disc NULL ship 5.00   no refund    -> net 100.00
    b3 d1 02-10 unavailable  L1 q2 30.00 ship 3.00                (invalid)    -> net  30.00
    b4 d2 02-14 delivered    L1 q1 150.00 disc 10.00 ship 12.00   refund 30.00 -> net 110.00
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, text

from app.api.security import hash_password

D = Decimal

CAPS_UNKNOWN = {"refunds": "unknown", "discounts": "unknown", "tax": "unknown"}
CAPS_PRESENT = {"refunds": "present", "discounts": "present", "tax": "unknown"}

OWNER_EMAIL = "synthetic-owner@example.test"
OTHER_EMAIL = "synthetic-other@example.test"
PASSWORD = "synthetic-password"


@dataclass(frozen=True)
class SyntheticIds:
    owner_user_id: int
    other_user_id: int
    a: int
    b: int


# --- dataset A -----------------------------------------------------------------------------
A_CUSTOMERS = [("c1", "SP"), ("c2", "SP"), ("c3", "BA")]
A_PRODUCTS = [("p1", "toys"), ("p2", "books"), ("p3", "garden")]
A_ORDERS = [
    ("o1", "c1", "2018-01-10 09:00", "delivered"),
    ("o2", "c2", "2018-01-20 09:00", "delivered"),
    ("o3", "c1", "2018-02-05 09:00", "delivered"),
    ("o4", "c3", "2018-02-15 09:00", "canceled"),
    ("o5", "c3", "2018-02-25 09:00", "delivered"),
    ("o6", "c2", "2018-03-03 09:00", "shipped"),
]
# (order, line, product, qty, unit_price, discount, shipping)
A_ITEMS = [
    ("o1", 1, "p1", 1, "100.00", None, "10.00"),
    ("o1", 2, "p2", 1, "50.00", None, "5.00"),
    ("o2", 1, "p2", 2, "15.00", None, "3.00"),
    ("o3", 1, "p3", 1, "80.00", None, "8.00"),
    ("o3", 2, "p1", 1, "20.00", None, "2.00"),
    ("o4", 1, "p1", 1, "40.00", None, "4.00"),
    ("o5", 1, "p3", 1, "60.00", None, "6.00"),
    ("o5", 2, "p2", 1, "25.50", None, "2.50"),
    ("o6", 1, "p1", 1, "70.00", None, "7.00"),
]
# (order, seq, type, installments, amount)
A_PAYMENTS = [
    ("o1", 1, "credit_card", 3, "165.00"),
    ("o2", 1, "boleto", 1, "33.00"),
    ("o3", 1, "credit_card", 1, "100.00"),
    ("o3", 2, "voucher", 1, "10.00"),
    ("o4", 1, "credit_card", 1, "44.00"),
    ("o5", 1, "credit_card", 2, "94.00"),
    ("o6", 1, "debit_card", 1, "77.00"),
]

# --- dataset B -----------------------------------------------------------------------------
B_CUSTOMERS = [("d1", "MG"), ("d2", "RS")]
B_PRODUCTS = [("q1", "electronics"), ("q2", "toys")]
B_ORDERS = [
    ("b1", "d1", "2018-01-12 09:00", "delivered"),
    ("b2", "d2", "2018-01-22 09:00", "delivered"),
    ("b3", "d1", "2018-02-10 09:00", "unavailable"),
    ("b4", "d2", "2018-02-14 09:00", "delivered"),
]
B_ITEMS = [
    ("b1", 1, "q1", 1, "200.00", "20.00", "15.00"),
    ("b2", 1, "q2", 2, "50.00", None, "5.00"),
    ("b3", 1, "q2", 1, "30.00", None, "3.00"),
    ("b4", 1, "q1", 1, "150.00", "10.00", "12.00"),
]
B_PAYMENTS = [
    ("b1", 1, "credit_card", 4, "195.00"),
    ("b2", 1, "boleto", 1, "105.00"),
    ("b3", 1, "credit_card", 1, "33.00"),
    ("b4", 1, "credit_card", 2, "152.00"),
]
# (refund_id, order, line, refunded_at, amount)
B_REFUNDS = [
    ("r1", "b1", None, "2018-02-01 10:00", "50.00"),
    ("r2", "b4", 1, "2018-03-01 10:00", "30.00"),
]

# --- hand-calculated expectations ----------------------------------------------------------
EXPECTED_A = {
    "item_revenue_by_order": {
        "o1": D("150.00"),
        "o2": D("30.00"),
        "o3": D("100.00"),
        "o4": D("40.00"),
        "o5": D("85.50"),
        "o6": D("70.00"),
    },
    "first_orders": {"o1", "o2", "o5"},
    "invalid_orders": {"o4"},
    # Over valid orders, 2018-01-01 .. 2018-03-31
    "item_revenue": D("435.50"),
    "shipping_revenue": D("43.50"),
    "order_volume": 5,
    "aov": D("87.10"),
    "revenue_by_month": {
        "2018-01-01": D("180.00"),
        "2018-02-01": D("185.50"),
        "2018-03-01": D("70.00"),
    },
    "revenue_by_region": {"SE": D("350.00"), "NE": D("85.50")},
    "revenue_by_state": {"SP": D("350.00"), "BA": D("85.50")},
    "revenue_by_category": {"toys": D("190.00"), "books": D("105.50"), "garden": D("140.00")},
    "new_vs_returning": {"new": D("265.50"), "returning": D("170.00")},
    "cancellation_rate": D(1) / D(6),
    "cancelled_order_value": D("40.00"),
    "repeat_customer_share": D(2) / D(3),
    # cohort -> {n: retained} with cohort sizes: 2018-01 has 2 customers, 2018-02 has 1.
    "cohort_sizes": {"2018-01-01": 2, "2018-02-01": 1},
    "cohort_retained": {("2018-01-01", 1): 1, ("2018-01-01", 2): 1},
    "complete_months": ["2018-01-01", "2018-02-01"],
}

EXPECTED_B = {
    "net_revenue_by_order": {
        "b1": D("130.00"),
        "b2": D("100.00"),
        "b3": D("30.00"),
        "b4": D("110.00"),
    },
    "item_revenue": D("450.00"),  # valid orders b1, b2, b4
    "net_revenue": D("340.00"),
    "refunds": D("80.00"),
    "refund_rate_value": D("80.00") / D("450.00"),
    "refund_rate_orders": D(2) / D(3),
    "revenue_by_category": {"electronics": D("240.00"), "toys": D("100.00")},
    "complete_months": ["2018-01-01", "2018-02-01"],
}


def _bind(conn: Connection, dataset_id: int) -> None:
    conn.execute(text(f"SET LOCAL app.dataset_id = {int(dataset_id)}"))


def _user(conn: Connection, email: str) -> int:
    return conn.execute(
        text(
            "INSERT INTO meta.users (email, password_hash) VALUES (:e, :h) "
            "ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash "
            "RETURNING user_id"
        ),
        {"e": email, "h": hash_password(PASSWORD)},
    ).scalar_one()


def _dataset(conn: Connection, owner: int, name: str, caps: dict, months: list[str]) -> int:
    import json

    return conn.execute(
        text(
            "INSERT INTO meta.datasets (owner_user_id, name, status, capabilities, "
            "coverage_start, coverage_end, complete_months, ready_at) "
            "VALUES (:o, :n, 'ready', CAST(:caps AS jsonb), DATE '2018-01-10', "
            "DATE '2018-03-03', CAST(:months AS date[]), now()) RETURNING dataset_id"
        ),
        {"o": owner, "n": name, "caps": json.dumps(caps), "months": months},
    ).scalar_one()


def _load(conn, ds, customers, products, orders, items, payments, refunds=()) -> None:
    _bind(conn, ds)
    for cid, state in customers:
        conn.execute(
            text(
                "INSERT INTO core.customers (dataset_id, customer_id, state) "
                "VALUES (:ds, :c, :s)"
            ),
            {"ds": ds, "c": cid, "s": state},
        )
    for pid, cat in products:
        conn.execute(
            text(
                "INSERT INTO core.products (dataset_id, product_id, category) "
                "VALUES (:ds, :p, :c)"
            ),
            {"ds": ds, "p": pid, "c": cat},
        )
    for oid, cid, at, status in orders:
        conn.execute(
            text(
                "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, "
                "ordered_at) VALUES (:ds, :o, :c, :s, CAST(:at AS timestamp))"
            ),
            {"ds": ds, "o": oid, "c": cid, "s": status, "at": at},
        )
    for oid, line, pid, qty, price, disc, ship in items:
        conn.execute(
            text(
                "INSERT INTO core.order_items (dataset_id, order_id, line_number, "
                "product_id, quantity, unit_price, discount_amount, shipping_amount) "
                "VALUES (:ds, :o, :l, :p, :q, :price, :disc, :ship)"
            ),
            {
                "ds": ds,
                "o": oid,
                "l": line,
                "p": pid,
                "q": qty,
                "price": D(price),
                "disc": D(disc) if disc else None,
                "ship": D(ship),
            },
        )
    for oid, seq, ptype, inst, amount in payments:
        conn.execute(
            text(
                "INSERT INTO core.payments (dataset_id, order_id, payment_seq, "
                "payment_type, installments, amount) VALUES (:ds, :o, :s, :t, :i, :a)"
            ),
            {"ds": ds, "o": oid, "s": seq, "t": ptype, "i": inst, "a": D(amount)},
        )
    for rid, oid, line, at, amount in refunds:
        conn.execute(
            text(
                "INSERT INTO core.refunds (dataset_id, refund_id, order_id, line_number, "
                "refunded_at, amount) VALUES (:ds, :r, :o, :l, CAST(:at AS timestamp), :a)"
            ),
            {"ds": ds, "r": rid, "o": oid, "l": line, "at": at, "a": D(amount)},
        )


def build_synthetic(conn: Connection) -> SyntheticIds:
    """Insert both datasets (as app_rw, RLS-bound per dataset). The caller commits."""
    owner = _user(conn, OWNER_EMAIL)
    other = _user(conn, OTHER_EMAIL)
    a = _dataset(conn, owner, "synthetic-A", CAPS_UNKNOWN, EXPECTED_A["complete_months"])
    b = _dataset(conn, owner, "synthetic-B", CAPS_PRESENT, EXPECTED_B["complete_months"])
    _load(conn, a, A_CUSTOMERS, A_PRODUCTS, A_ORDERS, A_ITEMS, A_PAYMENTS)
    _load(conn, b, B_CUSTOMERS, B_PRODUCTS, B_ORDERS, B_ITEMS, B_PAYMENTS, B_REFUNDS)
    return SyntheticIds(owner_user_id=owner, other_user_id=other, a=a, b=b)
