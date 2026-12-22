"""One focused fixture per §6.4 validation rule: the action taken and the issue row."""

from pathlib import Path

import pytest

from app.config import get_settings
from app.ingestion.errors import DeterministicIngestionError
from app.ingestion.staging import load_staging
from app.ingestion.validate import validate
from tests.fixtures import olist_files
from tests.fixtures.ingest import issue, issues, prepare_dataset, quarantined
from tests.fixtures.synthetic import SyntheticIds


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def run_validate(upload_dir, synthetic: SyntheticIds, engines):
    """Stage + validate a modified copy of the base fixture; returns the dataset_id."""

    def _run(mutate) -> int:
        data = olist_files.base()
        mutate(data)
        dataset_id, _ = prepare_dataset(upload_dir, synthetic.owner_user_id, data)
        load_staging(dataset_id)
        validate(dataset_id)
        return dataset_id

    return _run


def test_clean_base_fixture_has_no_quarantine(run_validate, engines) -> None:
    ds = run_validate(lambda d: None)
    assert [
        r.check_name for r in issues(engines["app"], ds) if r.action_taken == "quarantined"
    ] == []


def test_exact_duplicate_rows_are_dropped(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["payments"].append(dict(d["payments"][0])))
    row = issue(engines["app"], ds, "exact_duplicate")
    assert (row.affected_rows, row.action_taken, row.details["table"]) == (1, "dropped", "payments")
    assert list(quarantined(engines["app"], ds, "olist_payments").values()) == ["duplicate"]


def test_key_conflict_rows_are_quarantined(run_validate, engines) -> None:
    def mutate(d):
        d["products"].append({**d["products"][0], "product_category_name": "brinquedos"})

    ds = run_validate(mutate)
    row = issue(engines["app"], ds, "key_conflict", table="products")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 2, "quarantined")
    # Both versions of pr1 are out, so its order items become orphans.
    assert issue(engines["app"], ds, "orphan_item_product").affected_rows == 2


def test_required_cast_failure_quarantines_below_threshold(
    run_validate, engines, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_cast_failure_rate", 0.5)
    ds = run_validate(lambda d: d["order_items"][1].update(price="12,50"))
    row = issue(engines["app"], ds, "cast_failure", column_name="price")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "quarantined")
    assert list(quarantined(engines["app"], ds, "olist_order_items").values()) == [
        "cast_failure:price"
    ]


def test_required_cast_failure_above_threshold_fails_the_job(run_validate) -> None:
    # 1 of 4 item rows = 25% > 1%.
    with pytest.raises(DeterministicIngestionError, match="cast-failure rate"):
        run_validate(lambda d: d["order_items"][1].update(price="abc"))


def test_missing_required_value_counts_as_cast_failure(run_validate, engines, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "max_cast_failure_rate", 0.5)
    ds = run_validate(lambda d: d["orders"][1].update(order_purchase_timestamp=""))
    row = issue(engines["app"], ds, "cast_failure", column_name="order_purchase_timestamp")
    assert row.affected_rows == 1


def test_optional_cast_failure_is_defaulted(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["orders"][0].update(order_approved_at="not a date"))
    row = issue(engines["app"], ds, "cast_failure_optional", column_name="order_approved_at")
    assert (row.severity, row.affected_rows, row.action_taken) == ("info", 1, "defaulted")
    assert quarantined(engines["app"], ds, "olist_orders") == {}


def test_invalid_status_is_quarantined(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["orders"][1].update(order_status="lost"))
    row = issue(engines["app"], ds, "invalid_status")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "quarantined")
    # Its item and payment become orphans.
    assert issue(engines["app"], ds, "orphan_item_order").affected_rows == 1
    assert issue(engines["app"], ds, "orphan_payment_order").affected_rows == 1


def test_status_is_case_and_space_insensitive(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["orders"][0].update(order_status=" Delivered "))
    assert [r for r in issues(engines["app"], ds) if r.check_name == "invalid_status"] == []


def test_negative_money_is_quarantined(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["order_items"][2].update(freight_value="-1.00"))
    row = issue(engines["app"], ds, "negative_amount", table="order_items")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "quarantined")


def test_negative_payment_is_quarantined(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["payments"][1].update(payment_value="-88.00"))
    assert issue(engines["app"], ds, "negative_amount", table="payments").affected_rows == 1


@pytest.mark.parametrize(
    ("mutate", "check"),
    [
        (
            lambda d: d["order_items"].append({**d["order_items"][0], "order_id": "or9"}),
            "orphan_item_order",
        ),
        (
            lambda d: d["order_items"].append(
                {**d["order_items"][0], "order_item_id": "3", "product_id": "pr9"}
            ),
            "orphan_item_product",
        ),
        (
            lambda d: d["orders"].append(
                {**d["orders"][0], "order_id": "or9", "customer_id": "cu9"}
            ),
            "orphan_order_customer",
        ),
    ],
)
def test_orphans_are_quarantined(run_validate, engines, mutate, check) -> None:
    ds = run_validate(mutate)
    row = issue(engines["app"], ds, check)
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "quarantined")


def test_delivered_without_delivered_at_is_kept(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["orders"][0].update(order_delivered_customer_date=""))
    row = issue(engines["app"], ds, "delivered_without_delivered_at")
    assert (row.severity, row.affected_rows, row.action_taken) == ("info", 1, "kept")
    assert quarantined(engines["app"], ds, "olist_orders") == {}


def test_missing_category_is_defaulted(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["products"][1].update(product_category_name=""))
    row = issue(engines["app"], ds, "missing_category")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "defaulted")


def test_untranslated_category_is_kept(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["category_translation"].pop(1))
    row = issue(engines["app"], ds, "untranslated_category")
    assert (row.severity, row.affected_rows, row.action_taken) == ("info", 1, "kept")


def test_unknown_state_is_defaulted(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["customers"][2].update(customer_state="XX"))
    row = issue(engines["app"], ds, "unknown_state")
    assert (row.severity, row.affected_rows, row.action_taken) == ("warning", 1, "defaulted")


def test_orders_without_items(run_validate, engines) -> None:
    def mutate(d):
        d["order_items"] = [i for i in d["order_items"] if i["order_id"] != "or3"]
        d["orders"].append({**d["orders"][0], "order_id": "or4"})

    ds = run_validate(mutate)
    cancelled = issue(engines["app"], ds, "order_without_items", severity="info")
    valid = issue(engines["app"], ds, "order_without_items", severity="warning")
    assert (cancelled.affected_rows, cancelled.action_taken) == (1, "kept")
    assert (valid.affected_rows, valid.action_taken) == (1, "kept")


def test_zero_valid_orders_fails_the_job(run_validate) -> None:
    def mutate(d):
        for order in d["orders"]:
            order["order_status"] = "canceled"

    with pytest.raises(DeterministicIngestionError, match="no valid orders"):
        run_validate(mutate)


def test_validate_is_idempotent(run_validate, engines) -> None:
    ds = run_validate(lambda d: d["payments"].append(dict(d["payments"][0])))
    first = [tuple(r) for r in issues(engines["app"], ds)]
    validate(ds)
    assert [tuple(r) for r in issues(engines["app"], ds)] == first
