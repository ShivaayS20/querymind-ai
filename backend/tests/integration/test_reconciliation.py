"""Payment reconciliation: every class, the 0.05 / 0.06 boundary and dataset thresholds."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.config import get_settings
from app.ingestion.reconciliation import dataset_flag
from tests.fixtures import olist_files
from tests.fixtures.ingest import issue, prepare_dataset, run_pipeline
from tests.fixtures.synthetic import SyntheticIds


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def reconcile_with(upload_dir, synthetic: SyntheticIds, engines):
    def _run(mutate) -> dict[str, tuple]:
        data = olist_files.base()
        mutate(data)
        ds, job = prepare_dataset(upload_dir, synthetic.owner_user_id, data)
        run_pipeline(engines["app"], ds, job)
        from tests.fixtures.ingest import issues

        return {
            r.details["class"]
            + ("" if r.severity != "warning" or r.details["class"] != "no_items" else "_valid"): (
                r.affected_rows,
                r.severity,
                r.amount,
            )
            for r in issues(engines["app"], ds)
            if r.check_name == "reconciliation"
        }, ds

    return _run


def set_payment(order_id: str, **changes):
    def mutate(d):
        for p in d["payments"]:
            if p["order_id"] == order_id:
                p.update(changes)

    return mutate


def test_all_matched(reconcile_with) -> None:
    classes, _ = reconcile_with(lambda d: None)
    assert classes == {"matched": (3, "info", Decimal("0.00"))}


def test_diff_of_005_is_matched(reconcile_with) -> None:
    classes, _ = reconcile_with(set_payment("or2", payment_value="88.05"))
    assert classes == {"matched": (3, "info", Decimal("0.05"))}


def test_diff_of_006_is_mismatch(reconcile_with) -> None:
    classes, _ = reconcile_with(set_payment("or2", payment_value="88.06"))
    assert classes["mismatch"] == (1, "warning", Decimal("0.06"))
    assert classes["matched"][0] == 2


def test_overpaid_with_credit_card_installments(reconcile_with) -> None:
    # or1 is paid by credit card in 3 installments.
    classes, _ = reconcile_with(set_payment("or1", payment_value="170.00"))
    assert classes["overpaid_installments"] == (1, "info", Decimal("5.00"))


def test_overpaid_without_installments_is_mismatch(reconcile_with) -> None:
    classes, _ = reconcile_with(
        set_payment("or1", payment_value="170.00", payment_installments="1")
    )
    assert classes["mismatch"][0] == 1 and "overpaid_installments" not in classes


def test_underpaid_with_installments_is_mismatch(reconcile_with) -> None:
    classes, _ = reconcile_with(set_payment("or1", payment_value="160.00"))
    assert classes["mismatch"] == (1, "warning", Decimal("5.00"))


def test_no_payments(reconcile_with) -> None:
    def mutate(d):
        d["payments"] = [p for p in d["payments"] if p["order_id"] != "or2"]

    classes, _ = reconcile_with(mutate)
    assert classes["no_payments"][:2] == (1, "warning")


@pytest.mark.parametrize("change", [{"payment_type": "not_defined"}, {"payment_value": "0.00"}])
def test_invalid_payment(reconcile_with, change) -> None:
    classes, _ = reconcile_with(set_payment("or3", **change))
    assert classes["invalid_payment"][:2] == (1, "warning")


def test_no_items_cancelled_is_info_and_valid_is_warning(reconcile_with) -> None:
    def mutate(d):
        d["order_items"] = [i for i in d["order_items"] if i["order_id"] not in ("or2", "or3")]

    classes, _ = reconcile_with(mutate)
    assert classes["no_items"][:2] == (1, "info")  # or3, cancelled
    assert classes["no_items_valid"][:2] == (1, "warning")  # or2, delivered


def test_dataset_level_row_is_recorded(reconcile_with, engines) -> None:
    _, ds = reconcile_with(set_payment("or2", payment_value="100.00"))
    row = issue(engines["app"], ds, "reconciliation_dataset")
    # 1 mismatching valid order out of 2 valid orders: 50% > 1%.
    assert row.severity == "warning" and row.details["warning"] is True
    assert row.details["mismatch_order_rate"] == 0.5


@pytest.mark.parametrize(
    ("mismatch_orders", "mismatch_amount", "expected"),
    [
        (1, Decimal("0"), False),  # exactly 1% of orders: not above the threshold
        (2, Decimal("0"), True),  # 2% of orders
        (0, Decimal("50"), False),  # exactly 0.5% of the amount
        (0, Decimal("50.01"), True),  # just above 0.5%
    ],
)
def test_dataset_thresholds(mismatch_orders, mismatch_amount, expected) -> None:
    flag = dataset_flag(100, mismatch_orders, Decimal("10000"), mismatch_amount, 0.01, 0.005)
    assert flag.warning is expected
