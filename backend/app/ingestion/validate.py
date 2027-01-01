"""Stage 2 — validate: the §6.4 rules as set-based SQL over the staging tables.

Every rule records a meta.data_quality_issues row (only when it affects rows). Rows that
are dropped or quarantined get a `quarantine_reason`, and load_core skips them. The stage
is idempotent: it clears earlier marks and issues for the dataset first.

Order matters: duplicates → required casts → key conflicts → status → negative amounts →
orphans (parents first, so children of quarantined parents become orphans) → info rules.
"""

from dataclasses import dataclass

from sqlalchemy import Connection, text

from app.config import get_settings
from app.db import app_engine
from app.ingestion import load_sales, profile_olist, profile_sales
from app.ingestion.errors import DeterministicIngestionError
from app.ingestion.issues import record_issue
from app.ingestion.staging import source_profile

CANONICAL_STATUSES = (
    "created",
    "approved",
    "invoiced",
    "processing",
    "shipped",
    "delivered",
    "canceled",
    "unavailable",
)
INVALID_STATUSES = ("canceled", "unavailable")


@dataclass(frozen=True)
class Cast:
    column: str
    pg_type: str  # type name for pg_input_is_valid
    required: bool


# Cast checks per logical table. Text columns that must be present use pg_type "text".
CASTS: dict[str, tuple[Cast, ...]] = {
    "customers": (
        Cast("customer_id", "text", True),
        Cast("customer_unique_id", "text", True),
    ),
    "orders": (
        Cast("order_id", "text", True),
        Cast("customer_id", "text", True),
        Cast("order_status", "text", True),
        Cast("order_purchase_timestamp", "timestamp", True),
        Cast("order_approved_at", "timestamp", False),
        Cast("order_delivered_carrier_date", "timestamp", False),
        Cast("order_delivered_customer_date", "timestamp", False),
        Cast("order_estimated_delivery_date", "timestamp", False),
    ),
    "order_items": (
        Cast("order_id", "text", True),
        Cast("order_item_id", "integer", True),
        Cast("product_id", "text", True),
        Cast("price", "numeric(12,2)", True),
        Cast("freight_value", "numeric(12,2)", True),
    ),
    "payments": (
        Cast("order_id", "text", True),
        Cast("payment_sequential", "integer", True),
        Cast("payment_type", "text", True),
        Cast("payment_installments", "integer", True),
        Cast("payment_value", "numeric(12,2)", True),
    ),
    "products": (Cast("product_id", "text", True),),
    "category_translation": (
        Cast("product_category_name", "text", True),
        Cast("product_category_name_english", "text", True),
    ),
}

# Natural key of each staging table (for key-conflict detection).
KEYS: dict[str, tuple[str, ...]] = {
    "customers": ("customer_id",),
    "orders": ("order_id",),
    "order_items": ("order_id", "order_item_id"),
    "payments": ("order_id", "payment_sequential"),
    "products": ("product_id",),
    "category_translation": ("product_category_name",),
}


def _table(logical: str) -> str:
    return f"staging.{profile_olist.BY_LOGICAL_TABLE[logical].staging_table}"


VALID = "quarantine_reason IS NULL"


def _num(column: str) -> str:
    """A numeric cast that cannot raise: AND order in WHERE is not guaranteed in SQL."""
    return f"(CASE WHEN pg_input_is_valid({column}, 'numeric') THEN {column}::numeric END)"


class Validator:
    def __init__(self, conn: Connection, dataset_id: int) -> None:
        self.conn = conn
        self.ds = dataset_id
        self.issues = 0

    # -- primitives ---------------------------------------------------------------------

    def scalar(self, sql: str, **params) -> int:
        return self.conn.execute(text(sql), {"ds": self.ds, **params}).scalar_one() or 0

    def quarantine(self, logical: str, reason: str, where: str, **params) -> int:
        result = self.conn.execute(
            text(
                f"UPDATE {_table(logical)} SET quarantine_reason = :reason "
                f"WHERE dataset_id = :ds AND {VALID} AND ({where})"
            ),
            {"ds": self.ds, "reason": reason, **params},
        )
        return result.rowcount

    def issue(
        self, logical: str, check: str, severity: str, affected: int, action: str,
        column: str | None = None, details: dict | None = None,
    ) -> None:  # fmt: skip
        if affected <= 0:
            return
        record_issue(
            self.conn, self.ds, logical, check, severity, affected, action, column,
            details=details,
        )  # fmt: skip
        self.issues += 1

    def reject(self, logical: str, check: str, column: str, where: str, **params) -> None:
        """Quarantine the rows that match `where` and record why."""
        n = self.quarantine(logical, check, where, **params)
        self.issue(logical, check, "warning", n, "quarantined", column)

    # -- rules --------------------------------------------------------------------------

    def reset(self) -> None:
        for lf in profile_olist.FILES:
            self.conn.execute(
                text(
                    f"UPDATE staging.{lf.staging_table} SET quarantine_reason = NULL "
                    "WHERE dataset_id = :ds AND quarantine_reason IS NOT NULL"
                ),
                {"ds": self.ds},
            )
        self.conn.execute(
            text("DELETE FROM meta.data_quality_issues WHERE dataset_id = :ds"), {"ds": self.ds}
        )

    def exact_duplicates(self) -> None:
        for lf in profile_olist.FILES:
            cols = ", ".join(lf.columns)
            affected = self.conn.execute(
                text(
                    f"UPDATE staging.{lf.staging_table} s SET quarantine_reason = 'duplicate' "
                    f"FROM (SELECT source_row, row_number() OVER "
                    f"  (PARTITION BY {cols} ORDER BY source_row) AS rn "
                    f"  FROM staging.{lf.staging_table} WHERE dataset_id = :ds) d "
                    "WHERE s.dataset_id = :ds AND s.source_row = d.source_row AND d.rn > 1"
                ),
                {"ds": self.ds},
            ).rowcount
            self.issue(lf.logical_table, "exact_duplicate", "info", affected, "dropped")

    def casts(self) -> None:
        max_rate = get_settings().max_cast_failure_rate
        for logical, casts in CASTS.items():
            table = _table(logical)
            total = self.scalar(
                f"SELECT count(*) FROM {table} WHERE dataset_id = :ds "
                "AND quarantine_reason IS DISTINCT FROM 'duplicate'"
            )
            failed_rows = 0
            for cast in casts:
                if cast.required:
                    bad = f"{cast.column} IS NULL"
                    if cast.pg_type != "text":
                        bad += f" OR NOT pg_input_is_valid({cast.column}, '{cast.pg_type}')"
                    n = self.quarantine(logical, f"cast_failure:{cast.column}", bad)
                    failed_rows += n
                    self.issue(logical, "cast_failure", "warning", n, "quarantined", cast.column)
                else:
                    n = self.scalar(
                        f"SELECT count(*) FROM {table} WHERE dataset_id = :ds AND {VALID} "
                        f"AND {cast.column} IS NOT NULL "
                        f"AND NOT pg_input_is_valid({cast.column}, '{cast.pg_type}')"
                    )
                    self.issue(
                        logical, "cast_failure_optional", "info", n, "defaulted", cast.column
                    )
            if total and failed_rows / total > max_rate:
                raise DeterministicIngestionError(
                    f"{logical}: required cast-failure rate {failed_rows / total:.2%} "
                    f"exceeds {max_rate:.0%} ({failed_rows} of {total} rows)"
                )

    def key_conflicts(self) -> None:
        for logical, key in KEYS.items():
            cols = ", ".join(key)
            self.reject(
                logical, "key_conflict", cols,
                f"({cols}) IN (SELECT {cols} FROM {_table(logical)} WHERE dataset_id = :ds "
                f"AND {VALID} GROUP BY {cols} HAVING count(*) > 1)",
            )  # fmt: skip

    def statuses(self) -> None:
        self.reject(
            "orders", "invalid_status", "order_status",
            "lower(trim(order_status)) <> ALL(:statuses)", statuses=list(CANONICAL_STATUSES),
        )  # fmt: skip

    def negative_amounts(self) -> None:
        for logical, columns in (
            ("order_items", ("price", "freight_value")),
            ("payments", ("payment_value", "payment_installments")),
        ):
            where = " OR ".join(f"{_num(column)} < 0" for column in columns)
            self.reject(logical, "negative_amount", ", ".join(columns), where)

    def orphans(self) -> None:
        for logical, check, column, parent in (
            ("orders", "orphan_order_customer", "customer_id", "customers"),
            ("order_items", "orphan_item_order", "order_id", "orders"),
            ("order_items", "orphan_item_product", "product_id", "products"),
            ("payments", "orphan_payment_order", "order_id", "orders"),
        ):
            self.reject(
                logical, check, column,
                f"NOT EXISTS (SELECT 1 FROM {_table(parent)} p WHERE p.dataset_id = :ds "
                f"AND p.{VALID} AND p.{column} = {_table(logical)}.{column})",
            )  # fmt: skip

    def informational(self) -> None:
        orders, products = _table("orders"), _table("products")
        translation = _table("category_translation")
        no_items = (
            f"NOT EXISTS (SELECT 1 FROM {_table('order_items')} i WHERE i.dataset_id = :ds "
            f"AND i.{VALID} AND i.order_id = {orders}.order_id)"
        )
        invalid = f"lower(trim(order_status)) IN {INVALID_STATUSES}"
        rules = [
            ("orders", "delivered_without_delivered_at", "info", "kept",
             "order_delivered_customer_date", None,
             "lower(trim(order_status)) = 'delivered' AND (order_delivered_customer_date IS NULL "
             "OR NOT pg_input_is_valid(order_delivered_customer_date, 'timestamp'))"),
            ("products", "missing_category", "warning", "defaulted", "product_category_name",
             {"default": "unknown"}, "product_category_name IS NULL"),
            ("products", "untranslated_category", "info", "kept", "product_category_name",
             {"kept": "Portuguese name"},
             f"product_category_name IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {translation} t "
             f"WHERE t.dataset_id = :ds AND t.{VALID} "
             f"AND t.product_category_name = {products}.product_category_name)"),
            ("customers", "unknown_state", "warning", "defaulted", "customer_state",
             {"default": None},
             "customer_state IS NOT NULL AND upper(trim(customer_state)) NOT IN "
             "(SELECT state_code FROM core.geo_regions)"),
            ("orders", "order_without_items", "info", "kept", None,
             {"orders": "cancelled or unavailable"}, f"{invalid} AND {no_items}"),
            ("orders", "order_without_items", "warning", "kept", None,
             {"orders": "valid"}, f"NOT {invalid} AND {no_items}"),
        ]  # fmt: skip
        for logical, check, severity, action, column, details, where in rules:
            n = self.scalar(
                f"SELECT count(*) FROM {_table(logical)} "
                f"WHERE dataset_id = :ds AND {VALID} AND {where}"
            )
            self.issue(logical, check, severity, n, action, column, details)

    def require_valid_orders(self) -> None:
        n = self.scalar(
            f"SELECT count(*) FROM {_table('orders')} WHERE dataset_id = :ds AND {VALID} "
            "AND lower(trim(order_status)) <> ALL(:invalid)",
            invalid=list(INVALID_STATUSES),
        )
        if n == 0:
            raise DeterministicIngestionError("no valid orders after validation")


def validate(dataset_id: int) -> int:
    """Run every rule in one transaction. Returns the number of issue rows written."""
    with app_engine().begin() as conn:
        profile, options = source_profile(conn, dataset_id)
        if profile == profile_sales.PROFILE_NAME:
            return load_sales.validate_lines(conn, dataset_id, options)
        v = Validator(conn, dataset_id)
        v.reset()
        v.exact_duplicates()
        v.casts()
        v.key_conflicts()
        v.statuses()
        v.negative_amounts()
        v.orphans()
        v.informational()
        v.require_valid_orders()
        return v.issues
