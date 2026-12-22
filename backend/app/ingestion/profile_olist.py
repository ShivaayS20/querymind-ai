"""The `olist_v1` source profile: the 6 logical files, their headers and staging tables.

Files are identified by their header signature (the required columns), never by filename.
`columns` is every source column kept in staging (as text); `required` is the subset the
file must contain to be recognised and loaded.
"""

from dataclasses import dataclass

PROFILE_NAME = "olist_v1"


@dataclass(frozen=True)
class LogicalFile:
    logical_table: str
    staging_table: str
    columns: tuple[str, ...]
    required: frozenset[str]
    example_filename: str


FILES: tuple[LogicalFile, ...] = (
    LogicalFile(
        logical_table="customers",
        staging_table="olist_customers",
        columns=(
            "customer_id",
            "customer_unique_id",
            "customer_zip_code_prefix",
            "customer_city",
            "customer_state",
        ),
        required=frozenset(
            {
                "customer_id",
                "customer_unique_id",
                "customer_zip_code_prefix",
                "customer_city",
                "customer_state",
            }
        ),
        example_filename="olist_customers_dataset.csv",
    ),
    LogicalFile(
        logical_table="orders",
        staging_table="olist_orders",
        columns=(
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ),
        required=frozenset(
            {
                "order_id",
                "customer_id",
                "order_status",
                "order_purchase_timestamp",
                "order_approved_at",
                "order_delivered_carrier_date",
                "order_delivered_customer_date",
                "order_estimated_delivery_date",
            }
        ),
        example_filename="olist_orders_dataset.csv",
    ),
    LogicalFile(
        logical_table="order_items",
        staging_table="olist_order_items",
        columns=(
            "order_id",
            "order_item_id",
            "product_id",
            "seller_id",
            "shipping_limit_date",
            "price",
            "freight_value",
        ),
        required=frozenset(
            {"order_id", "order_item_id", "product_id", "seller_id", "price", "freight_value"}
        ),
        example_filename="olist_order_items_dataset.csv",
    ),
    LogicalFile(
        logical_table="payments",
        staging_table="olist_payments",
        columns=(
            "order_id",
            "payment_sequential",
            "payment_type",
            "payment_installments",
            "payment_value",
        ),
        required=frozenset(
            {
                "order_id",
                "payment_sequential",
                "payment_type",
                "payment_installments",
                "payment_value",
            }
        ),
        example_filename="olist_order_payments_dataset.csv",
    ),
    LogicalFile(
        logical_table="products",
        staging_table="olist_products",
        columns=(
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ),
        required=frozenset({"product_id", "product_category_name"}),
        example_filename="olist_products_dataset.csv",
    ),
    LogicalFile(
        logical_table="category_translation",
        staging_table="olist_category_translation",
        columns=("product_category_name", "product_category_name_english"),
        required=frozenset({"product_category_name", "product_category_name_english"}),
        example_filename="product_category_name_translation.csv",
    ),
)

BY_LOGICAL_TABLE = {f.logical_table: f for f in FILES}

# Olist files that olist_v1 does not use: recognised so the user gets a clear message.
NOT_USED: dict[str, frozenset[str]] = {
    "sellers": frozenset({"seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"}),
    "reviews": frozenset({"review_id", "order_id", "review_score", "review_creation_date"}),
    "geolocation": frozenset({"geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng"}),
}


@dataclass(frozen=True)
class Identification:
    logical_file: LogicalFile | None = None
    not_used: str | None = None
    best_guess: LogicalFile | None = None
    missing_columns: tuple[str, ...] = ()


def identify(header: list[str]) -> Identification:
    """Match a header to a logical file by its required columns."""
    columns = {c.strip() for c in header}
    complete = [f for f in FILES if f.required <= columns]
    if complete:
        # The most specific signature wins if a header satisfies several.
        return Identification(logical_file=max(complete, key=lambda f: len(f.required)))
    for name, signature in NOT_USED.items():
        if signature <= columns:
            return Identification(not_used=name)
    # Partial match: report what is missing for the closest logical file (≥ half present).
    scored = [(len(f.required & columns) / len(f.required), f) for f in FILES]
    score, best = max(scored, key=lambda pair: pair[0])
    if score >= 0.5:
        return Identification(
            best_guess=best, missing_columns=tuple(sorted(best.required - columns))
        )
    return Identification()
