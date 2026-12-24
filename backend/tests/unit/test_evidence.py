"""Evidence display formatting is defined once (spec 9.5, Day 6)."""

from decimal import Decimal

import pytest

from app.agent.evidence import EvidenceBuilder, format_display


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (Decimal("1234567.89"), "currency", "R$ 1.23M"),
        (Decimal("1000000"), "currency", "R$ 1.00M"),
        (Decimal("999999.99"), "currency", "R$ 999,999.99"),
        (Decimal("1234.5"), "currency", "R$ 1,234.50"),
        (Decimal("-261678.35"), "currency", "-R$ 261,678.35"),
        (Decimal("0.1234"), "ratio", "12.3%"),
        (Decimal("-0.26067"), "ratio", "-26.1%"),
        (Decimal(1) / Decimal(3), "ratio", "33.3%"),
        (1234, "count", "1,234"),
        (-1803, "count", "-1,803"),
        (1, "rank", "#1"),
        (None, "currency", "not available"),
    ],
)
def test_format_display(value, unit, expected) -> None:
    assert format_display(value, unit) == expected


def test_other_currency_uses_code() -> None:
    assert format_display(Decimal("12.5"), "currency", "AED") == "AED 12.50"
    assert format_display(Decimal("12.5"), "currency", "INR") == "₹ 12.50"


def test_builder_ids_and_attach() -> None:
    ev = EvidenceBuilder()
    obj = {"revenue": Decimal("10"), "aov": None}
    ev.attach(obj, "revenue", "Revenue", "currency", period={"month": "2018-01"})
    ev.attach(obj, "aov", "AOV", "currency")  # None: no item
    second = ev.add("Refund impact", None, "currency", status="not_available")
    assert obj["evidence_ids"] == {"revenue": "E1"}
    assert second == "E2"
    items = ev.as_list()
    assert items[0]["display"] == "R$ 10.00" and items[0]["period"] == {"month": "2018-01"}
    assert set(items[0]) == {
        "id", "label", "value", "unit", "display", "period", "filters", "metric_key",
        "measure_used", "source_query_id", "status",
    }  # fmt: skip
    assert items[1]["status"] == "not_available" and items[1]["display"] == "not available"
