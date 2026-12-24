"""The answer verifier (spec 9.5): one fixture draft per rule."""

from decimal import Decimal

import pytest

from app.agent.evidence import format_display
from app.agent.verify import CAUSAL_DENY_LIST, extract_numbers, verify


def item(eid: str, value, unit: str, **extra) -> dict:
    return {"id": eid, "label": eid, "value": value, "unit": unit,
            "display": format_display(value, unit), "period": {}, "filters": {},
            "metric_key": "revenue", "measure_used": None, "source_query_id": 1,
            "status": "ok", **extra}  # fmt: skip


EVIDENCE = [
    item("E1", Decimal("848860.10"), "currency", measure_used="item revenue"),
    item("E2", Decimal("878044.27"), "currency", measure_used="item revenue"),
    item("E3", Decimal("-29184.17"), "currency", measure_used="item revenue"),
    item("E4", Decimal("-0.0332381"), "ratio"),
    item("E5", 6421, "count", metric_key="order_volume"),
    item("E6", Decimal("1234567.89"), "currency"),
    item("E7", None, "ratio", metric_key="refund_rate_value", status="not_available"),
    item("E8", Decimal("25668.66"), "currency"),
]


def draft(*findings, summary="Item revenue was R$ 848,860.10 in 2018-08.", caveats=()) -> dict:
    return {
        "summary": summary,
        "findings": [{"text": t, "evidence_ids": ids, "kind": "change"} for t, ids in findings]
        or [{"text": "Item revenue was R$ 848,860.10.", "evidence_ids": ["E1"], "kind": "change"}],
        "caveats": list(caveats),
    }


def test_a_valid_draft_passes() -> None:
    d = draft(
        ("Item revenue fell from R$ 878,044.27 in 2018-07 to R$ 848,860.10 in 2018-08, "
         "a change of -R$ 29,184.17 (-3.3%).", ["E1", "E2", "E3", "E4"]),
        ("Orders reached 6,421 in August 2018.", ["E5"]),
    )  # fmt: skip
    result = verify(d, EVIDENCE)
    assert result.passed, result.errors
    assert result.claims_total == 6 and result.claims_unsupported == 0  # 5 + 1 in the summary


def test_an_unsupported_number_fails() -> None:
    result = verify(draft(("Item revenue was R$ 850,000.00.", ["E1"])), EVIDENCE)
    assert not result.passed
    assert result.unsupported_numbers == [{"where": "finding 1", "number": "R$ 850,000.00"}]
    assert result.claims_unsupported == 1


def test_a_number_from_uncited_evidence_fails() -> None:
    # 6,421 is evidence E5, but this finding cites only E1.
    result = verify(draft(("Item revenue was R$ 848,860.10 on 6,421 orders.", ["E1"])),
                    EVIDENCE)  # fmt: skip
    assert not result.passed
    assert result.unsupported_numbers == [{"where": "finding 1", "number": "6,421"}]


def test_summary_numbers_must_come_from_cited_evidence() -> None:
    d = draft(("Item revenue was R$ 848,860.10.", ["E1"]),
              summary="Item revenue was R$ 878,044.27.")  # fmt: skip
    result = verify(d, EVIDENCE)
    assert {"where": "summary", "number": "R$ 878,044.27"} in result.unsupported_numbers


def test_missing_or_unknown_citations_fail() -> None:
    result = verify(draft(("Item revenue was R$ 848,860.10.", [])), EVIDENCE)
    assert "finding 1 cites no evidence" in result.errors
    result = verify(draft(("Item revenue was R$ 848,860.10.", ["E1", "E99"])), EVIDENCE)
    assert "finding 1 cites unknown evidence E99" in result.errors


def test_a_number_for_a_not_available_metric_fails() -> None:
    result = verify(draft(("The refund rate is 0.0% (not available).", ["E7"])), EVIDENCE)
    assert "finding 1 gives a number for a metric that is not available" in result.errors
    ok = verify(
        draft(("The refund rate is not available for this dataset.", ["E7"]),
              summary="The refund rate is not available."),
        EVIDENCE,
    )  # fmt: skip
    assert ok.passed, ok.errors


@pytest.mark.parametrize("phrase", CAUSAL_DENY_LIST)
def test_each_causal_verb_fails(phrase: str) -> None:
    text = f"Item revenue of R$ 848,860.10 {phrase} the region mix."
    result = verify(draft((text, ["E1"])), EVIDENCE)
    assert f'causal wording is not allowed: "{phrase}"' in result.errors


def test_a_missing_measure_label_fails() -> None:
    d = draft(("Revenue was R$ 848,860.10.", ["E1"]), summary="Revenue was R$ 848,860.10.")
    assert 'the measure label "item revenue" is missing' in verify(d, EVIDENCE).errors


def test_a_missing_partial_period_caveat_fails() -> None:
    partial = [{**EVIDENCE[0], "status": "partial_period"}]
    d = draft(("Item revenue was R$ 848,860.10.", ["E1"]))
    assert "the partial-period caveat is missing" in verify(d, partial).errors
    with_caveat = draft(("Item revenue was R$ 848,860.10.", ["E1"]),
                        caveats=["The period includes incomplete months: 2018-09"])  # fmt: skip
    assert verify(with_caveat, partial).passed
    # Required by the run (a defaulted partial period) even if no cited item is partial.
    assert "the partial-period caveat is missing" in verify(d, EVIDENCE, partial=True).errors


def test_number_formats_match() -> None:
    d = draft(
        ("Item revenue was R$ 848.9K, R$ 0.85M and R$ 848,860.10; growth -3.3% "
         "(-3.32%), change −R$ 29.2K.", ["E1", "E3", "E4"]),
        ("A total of R$ 1.23M, about R$ 1.2M, or R$ 1,234,567.89; R$ 25,668.66 and 25.7K.",
         ["E6", "E8"]),
    )  # fmt: skip
    result = verify(d, EVIDENCE)
    assert result.passed, (result.errors, result.unsupported_numbers)


def test_km_tolerance_is_half_a_percent() -> None:
    # 848,860.10 -> R$ 852K is 0.37% off (accepted); R$ 855K is 0.72% off (rejected).
    assert verify(draft(("Item revenue was R$ 852K.", ["E1"])), EVIDENCE).passed
    assert not verify(draft(("Item revenue was R$ 855K.", ["E1"])), EVIDENCE).passed


def test_percent_must_match_a_ratio_and_its_precision() -> None:
    assert not verify(draft(("Growth was -3.4%.", ["E4"]), summary="item revenue"),
                      EVIDENCE).passed  # fmt: skip
    # A percentage cannot be matched against a currency value.
    assert not verify(draft(("Item revenue was 848,860.10%.", ["E1"])), EVIDENCE).passed


def test_dates_periods_and_ids_are_not_claims() -> None:
    text = "In 2018-08 (2018-08-01 to 2018-08-31), August 31, 2018, Q3 2018 and 2017, see E12."
    assert extract_numbers(text) == []


def test_summary_sentence_limit() -> None:
    d = draft(summary="Item revenue was R$ 848,860.10. One. Two. Three.")
    assert "the summary has 4 sentences (at most 3)" in verify(d, EVIDENCE).errors


def test_digits_in_a_segment_name_are_not_a_claim() -> None:
    item = {"id": "E1", "label": "Rice 5 kg (category)", "value": 900, "unit": "currency",
            "display": "₹ 900.00", "filters": {"dimension": "category", "segment": "Rice 5 kg"},
            "status": "ok", "measure_used": None}  # fmt: skip

    def check(text: str) -> bool:
        draft = {"summary": text, "caveats": [],
                 "findings": [{"text": text, "evidence_ids": ["E1"],
                               "kind": "context"}]}  # fmt: skip
        return verify(draft, [item]).passed

    assert check("Rice 5 kg sold ₹ 900.00.")
    assert not check("Rice 5 kg sold ₹ 950.00.")
    assert not check("Rice sold 5 bags for ₹ 900.00.")


def test_a_bare_number_or_made_up_label_never_excuses_a_figure() -> None:
    for filters in ({"segment": "700"}, {"note": "about 700 total"}):
        item = {"id": "E1", "label": "x", "value": 900, "unit": "count", "display": "900",
                "filters": filters, "status": "ok", "measure_used": None}  # fmt: skip
        text = "There were about 700 total, or 700."
        draft = {"summary": text, "caveats": [],
                 "findings": [{"text": text, "evidence_ids": ["E1"],
                               "kind": "context"}]}  # fmt: skip
        assert not verify(draft, [item]).passed
