"""A tiny Olist-shaped dataset written as the 6 olist_v1 CSV files.

Base content (hand-checked):
  customers: cu1 -> U1 (SP), cu2 -> U1 (RJ), cu3 -> U2 (BA)      -> 2 unique customers
  orders   : or1 cu1 delivered 2018-01-10 | or2 cu2 delivered 2018-02-10
             or3 cu3 canceled 2018-02-12
             U1's most recent order is or2 (cu2), so U1's state is RJ.
  items    : or1 L1 pr1 100.00+10.00 | or1 L2 pr2 50.00+5.00 | or2 L1 pr1 80.00+8.00
             or3 L1 pr2 40.00+4.00
  payments : or1 credit_card x3 165.00 | or2 boleto 88.00 | or3 voucher 44.00   (all matched)
  products : pr1 beleza_saude (translated health_beauty) | pr2 brinquedos (toys)

Tests copy BASE, change rows, and write the files with `write_files`.
"""

import copy
import csv
from pathlib import Path

from app.ingestion import profile_olist

BASE: dict[str, list[dict[str, str]]] = {
    "customers": [
        {
            "customer_id": "cu1",
            "customer_unique_id": "U1",
            "customer_zip_code_prefix": "01000",
            "customer_city": "sao paulo",
            "customer_state": "SP",
        },
        {
            "customer_id": "cu2",
            "customer_unique_id": "U1",
            "customer_zip_code_prefix": "20000",
            "customer_city": "rio de janeiro",
            "customer_state": "RJ",
        },
        {
            "customer_id": "cu3",
            "customer_unique_id": "U2",
            "customer_zip_code_prefix": "40000",
            "customer_city": "salvador",
            "customer_state": "BA",
        },
    ],
    "orders": [
        {
            "order_id": "or1",
            "customer_id": "cu1",
            "order_status": "delivered",
            "order_purchase_timestamp": "2018-01-10 10:00:00",
            "order_approved_at": "2018-01-10 11:00:00",
            "order_delivered_carrier_date": "2018-01-11 09:00:00",
            "order_delivered_customer_date": "2018-01-15 15:00:00",
            "order_estimated_delivery_date": "2018-01-25 00:00:00",
        },
        {
            "order_id": "or2",
            "customer_id": "cu2",
            "order_status": "delivered",
            "order_purchase_timestamp": "2018-02-10 10:00:00",
            "order_approved_at": "2018-02-10 11:00:00",
            "order_delivered_carrier_date": "2018-02-11 09:00:00",
            "order_delivered_customer_date": "2018-02-14 15:00:00",
            "order_estimated_delivery_date": "2018-02-25 00:00:00",
        },
        {
            "order_id": "or3",
            "customer_id": "cu3",
            "order_status": "canceled",
            "order_purchase_timestamp": "2018-02-12 10:00:00",
            "order_approved_at": "",
            "order_delivered_carrier_date": "",
            "order_delivered_customer_date": "",
            "order_estimated_delivery_date": "2018-03-01 00:00:00",
        },
    ],
    "order_items": [
        {
            "order_id": "or1",
            "order_item_id": "1",
            "product_id": "pr1",
            "seller_id": "se1",
            "shipping_limit_date": "2018-01-12 10:00:00",
            "price": "100.00",
            "freight_value": "10.00",
        },
        {
            "order_id": "or1",
            "order_item_id": "2",
            "product_id": "pr2",
            "seller_id": "se1",
            "shipping_limit_date": "2018-01-12 10:00:00",
            "price": "50.00",
            "freight_value": "5.00",
        },
        {
            "order_id": "or2",
            "order_item_id": "1",
            "product_id": "pr1",
            "seller_id": "se2",
            "shipping_limit_date": "2018-02-12 10:00:00",
            "price": "80.00",
            "freight_value": "8.00",
        },
        {
            "order_id": "or3",
            "order_item_id": "1",
            "product_id": "pr2",
            "seller_id": "se1",
            "shipping_limit_date": "2018-02-14 10:00:00",
            "price": "40.00",
            "freight_value": "4.00",
        },
    ],
    "payments": [
        {
            "order_id": "or1",
            "payment_sequential": "1",
            "payment_type": "credit_card",
            "payment_installments": "3",
            "payment_value": "165.00",
        },
        {
            "order_id": "or2",
            "payment_sequential": "1",
            "payment_type": "boleto",
            "payment_installments": "1",
            "payment_value": "88.00",
        },
        {
            "order_id": "or3",
            "payment_sequential": "1",
            "payment_type": "voucher",
            "payment_installments": "1",
            "payment_value": "44.00",
        },
    ],
    "products": [
        {
            "product_id": "pr1",
            "product_category_name": "beleza_saude",
            "product_name_lenght": "40",
            "product_description_lenght": "300",
            "product_photos_qty": "1",
            "product_weight_g": "500",
            "product_length_cm": "20",
            "product_height_cm": "10",
            "product_width_cm": "15",
        },
        {
            "product_id": "pr2",
            "product_category_name": "brinquedos",
            "product_name_lenght": "35",
            "product_description_lenght": "200",
            "product_photos_qty": "2",
            "product_weight_g": "800",
            "product_length_cm": "30",
            "product_height_cm": "20",
            "product_width_cm": "25",
        },
    ],
    "category_translation": [
        {"product_category_name": "beleza_saude", "product_category_name_english": "health_beauty"},
        {"product_category_name": "brinquedos", "product_category_name_english": "toys"},
    ],
}


def base() -> dict[str, list[dict[str, str]]]:
    return copy.deepcopy(BASE)


def csv_bytes(logical_table: str, rows: list[dict[str, str]]) -> bytes:
    columns = profile_olist.BY_LOGICAL_TABLE[logical_table].columns
    lines = []
    from io import StringIO

    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row.get(c, "") for c in columns])
    lines.append(buffer.getvalue())
    return "".join(lines).encode("utf-8")


def write_files(directory: Path, data: dict[str, list[dict[str, str]]]) -> dict[str, Path]:
    """Write each logical table as its Olist-named CSV; returns {logical_table: path}."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for logical_table, rows in data.items():
        lf = profile_olist.BY_LOGICAL_TABLE[logical_table]
        path = directory / lf.example_filename
        path.write_bytes(csv_bytes(logical_table, rows))
        paths[logical_table] = path
    return paths
