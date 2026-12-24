"""The answer verifier (spec 9.5), in code. A draft is rejected on any failure:

1. Citations: every cited evidence ID exists, and every finding cites at least one.
2. Numbers: every number in the text matches a value of the evidence it cites, after
   period/date strings and evidence IDs are removed. A match is equality at the precision
   shown in the text; ±0.5% relative is also accepted for currency shown in K or M.
   The summary and caveats cite nothing themselves, so their numbers are matched against
   all evidence the findings cite. Any unmatched number is an unsupported claim.
3. No number is given for a `not_available` metric.
4. No causal verb from the deny-list.
5. The measure label of cited evidence, and a partial-period caveat when one applies, are
   present.
Also: the summary has at most 3 sentences.
"""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

# The spec's list, plus "driven by": the live model used it to claim causes.
CAUSAL_DENY_LIST = (
    "caused", "due to", "because of", "led to", "resulted in", "drove", "driven by",
)  # fmt: skip
MAX_SUMMARY_SENTENCES = 3
KM_TOLERANCE = Decimal("0.005")
SCALE = {"K": Decimal(1_000), "M": Decimal(1_000_000)}
PARTIAL_WORDS = ("incomplete", "partial")

_MONTHS = (
    "january|february|march|april|may|june|july|august|september|october|november|december"
    "|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
)
# Removed before numbers are extracted: evidence IDs, ISO dates and months, written dates,
# quarters and years.
_STRIP = [
    re.compile(r"\bE\d+\b"),
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{4}-\d{2}\b"),
    re.compile(rf"\b(?:{_MONTHS})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b", re.I),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})\.?,?\s+\d{{4}}\b", re.I),
    re.compile(r"\bQ[1-4]\s*\d{4}\b", re.I),
    re.compile(r"\b(?:19|20)\d{2}\b"),
]
_NUMBER = re.compile(
    r"(?P<sign>[-−])?\s?(?P<cur>R\$\s?)?(?P<sign2>[-−])?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<suffix>[KkMm])(?![A-Za-z]))?(?P<pct>\s?%)?"
)


@dataclass(frozen=True)
class Claim:
    text: str
    value: Decimal  # absolute value as written
    decimals: int
    percent: bool
    suffix: str | None  # K or M


@dataclass
class Verification:
    passed: bool = True
    unsupported_numbers: list[dict[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    claims_total: int = 0
    claims_unsupported: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "unsupported_numbers": self.unsupported_numbers,
            "errors": self.errors,
            "claims_total": self.claims_total,
            "claims_unsupported": self.claims_unsupported,
        }


def strip_non_claims(text: str) -> str:
    for pattern in _STRIP:
        text = pattern.sub(" ", text)
    return text


# Evidence filters that hold a name taken from the data.
NAME_FILTERS = frozenset(
    {"segment", "category", "region", "state", "product_id", "product", "product_name"}
)


def names_with_digits(evidence: list[dict[str, Any]]) -> list[str]:
    """Segment names such as "Rice 5 kg": their digits are part of a name, not a figure.
    A name must contain a letter, so a bare number can never be excused this way."""
    names = {
        v
        for item in evidence
        for k, v in (item.get("filters") or {}).items()
        if k in NAME_FILTERS
        and isinstance(v, str)
        and re.search(r"\d", v)
        and re.search(r"[^\W\d_]", v)
    }
    return sorted(names, key=len, reverse=True)


def extract_numbers(text: str, names: list[str] | None = None) -> list[Claim]:
    claims = []
    for name in names or []:
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text, flags=re.I)
    for m in _NUMBER.finditer(strip_non_claims(text)):
        raw = m.group("num")
        digits = raw.replace(",", "")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        suffix = (m.group("suffix") or "").upper() or None
        claims.append(
            Claim(
                text=m.group(0).strip(),
                value=Decimal(digits),
                decimals=decimals,
                percent=m.group("pct") is not None,
                suffix=suffix,
            )
        )
    return claims


def _quantize(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def matches(claim: Claim, item: dict[str, Any]) -> bool:
    """Does the claim state this evidence item's value, at the precision written?"""
    if item.get("value") is None:
        return False
    try:
        value = abs(Decimal(str(item["value"])))
    except (InvalidOperation, ValueError):
        return False
    if claim.percent:
        if item.get("unit") != "ratio":
            return False
        value = value * 100
    elif claim.suffix:
        scaled = value / SCALE[claim.suffix]
        if _quantize(scaled, claim.decimals) == claim.value:
            return True
        return (
            item.get("unit") == "currency"
            and value != 0
            and (abs(claim.value * SCALE[claim.suffix] - value) / value <= KM_TOLERANCE)
        )
    return _quantize(value, claim.decimals) == claim.value


def _texts(draft: dict[str, Any]) -> str:
    parts = [draft.get("summary") or ""]
    parts += [f.get("text") or "" for f in draft.get("findings") or []]
    parts += list(draft.get("caveats") or [])
    return "\n".join(parts)


def verify(
    draft: dict[str, Any], evidence: list[dict[str, Any]], *, partial: bool = False
) -> Verification:
    """Check `draft` against `evidence`. `partial`: a partial-period caveat is required."""
    result = Verification()
    by_id = {e["id"]: e for e in evidence}
    findings = draft.get("findings") or []
    cited_all: dict[str, dict[str, Any]] = {}
    names = names_with_digits(evidence)

    # 1. Citations.
    for i, finding in enumerate(findings, start=1):
        cited = finding.get("evidence_ids") or []
        if not cited:
            result.errors.append(f"finding {i} cites no evidence")
        for evidence_id in cited:
            if evidence_id in by_id:
                cited_all[evidence_id] = by_id[evidence_id]
            else:
                result.errors.append(f"finding {i} cites unknown evidence {evidence_id}")

    # 2. Numbers.
    def check_numbers(where: str, text: str, items: list[dict[str, Any]]) -> None:
        for claim in extract_numbers(text, names):
            result.claims_total += 1
            if not any(matches(claim, item) for item in items):
                result.claims_unsupported += 1
                result.unsupported_numbers.append({"where": where, "number": claim.text})

    for i, finding in enumerate(findings, start=1):
        items = [by_id[e] for e in finding.get("evidence_ids") or [] if e in by_id]
        check_numbers(f"finding {i}", finding.get("text") or "", items)
        # 3. No number for a not_available metric.
        if any(item.get("status") == "not_available" for item in items) and extract_numbers(
            finding.get("text") or "", names
        ):
            result.errors.append(f"finding {i} gives a number for a metric that is not available")
    check_numbers("summary", draft.get("summary") or "", list(cited_all.values()))
    for i, caveat in enumerate(draft.get("caveats") or [], start=1):
        check_numbers(f"caveat {i}", caveat, list(cited_all.values()))
    if result.unsupported_numbers:
        result.errors.append(
            "unsupported numbers: "
            + ", ".join(f"{u['number']} ({u['where']})" for u in result.unsupported_numbers)
        )

    # 4. Causal verbs.
    text = _texts(draft).lower()
    for phrase in CAUSAL_DENY_LIST:
        if re.search(rf"\b{re.escape(phrase)}\b", text):
            result.errors.append(f'causal wording is not allowed: "{phrase}"')

    # 5. Measure label and partial-period caveat.
    labels = {item["measure_used"] for item in cited_all.values() if item.get("measure_used")}
    for label in sorted(labels):
        if label.lower() not in text:
            result.errors.append(f'the measure label "{label}" is missing')
    if partial or any(item.get("status") == "partial_period" for item in cited_all.values()):
        caveats = " ".join(draft.get("caveats") or []).lower()
        if not any(word in caveats for word in PARTIAL_WORDS):
            result.errors.append("the partial-period caveat is missing")

    sentences = [s for s in re.split(r"(?<=[.!?])\s+", (draft.get("summary") or "").strip()) if s]
    if len(sentences) > MAX_SUMMARY_SENTENCES:
        result.errors.append(f"the summary has {len(sentences)} sentences (at most 3)")

    result.passed = not result.errors
    return result
