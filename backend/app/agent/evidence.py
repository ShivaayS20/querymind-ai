"""Evidence items (spec 9.5): every number shown to a user is an item created by code.

Display formatting is defined once, here:
  currency  R$ 1,234,567.89, or R$ 1.23M from one million up (other currencies use the code)
  ratio     a percentage with 1 decimal place (0.1234 -> 12.3%)
  count     thousands separators (1,234)
  rank      #1
  number    2 decimal places with thousands separators (1,234.57)
"""

from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

CURRENCY_SYMBOLS = {"BRL": "R$", "INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
MILLION = Decimal(1_000_000)


def finding(text: str, evidence_ids: list[str], kind: str) -> dict[str, Any]:
    """One sentence of an answer with the evidence items behind it."""
    return {"text": text, "evidence_ids": evidence_ids, "kind": kind}


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def format_display(value: Any, unit: str, currency: str = "BRL") -> str:
    if value is None:
        return "not available"
    number = Decimal(value)
    sign = "-" if number < 0 else ""
    number = abs(number)
    if unit == "currency":
        symbol = CURRENCY_SYMBOLS.get(currency, currency)
        if number >= MILLION:
            return f"{sign}{symbol} {_round(number / MILLION, 2)}M"
        return f"{sign}{symbol} {_round(number, 2):,}"
    if unit == "ratio":
        return f"{sign}{_round(number * 100, 1)}%"
    if unit == "rank":
        return f"#{number}"
    if unit == "number":
        return f"{sign}{_round(number, 2):,}"
    return f"{sign}{_round(number, 0):,}"


@dataclass
class Evidence:
    id: str
    label: str
    value: Any
    unit: str
    display: str
    period: dict
    filters: dict
    metric_key: str | None
    measure_used: str | None
    source_query_id: int | None
    status: str


@dataclass
class EvidenceBuilder:
    currency: str = "BRL"
    items: list[Evidence] = field(default_factory=list)

    def add(
        self,
        label: str,
        value: Any,
        unit: str,
        *,
        period: dict | None = None,
        filters: dict | None = None,
        metric_key: str | None = None,
        measure_used: str | None = None,
        source_query_id: int | None = None,
        status: str = "ok",
    ) -> str:
        evidence_id = f"E{len(self.items) + 1}"
        self.items.append(
            Evidence(
                id=evidence_id,
                label=label,
                value=value,
                unit=unit,
                display=format_display(value, unit, self.currency),
                period=period or {},
                filters=filters or {},
                metric_key=metric_key,
                measure_used=measure_used,
                source_query_id=source_query_id,
                status=status,
            )
        )
        return evidence_id

    def attach(self, obj: dict, key: str, label: str, unit: str, **kwargs: Any) -> None:
        """Create an item for obj[key] and record its id in obj["evidence_ids"][key]."""
        if obj.get(key) is None:
            return
        evidence_id = self.add(label, obj[key], unit, **kwargs)
        obj.setdefault("evidence_ids", {})[key] = evidence_id

    def as_list(self) -> list[dict]:
        return [asdict(item) for item in self.items]
