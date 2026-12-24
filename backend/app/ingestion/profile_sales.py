"""The `sales_v1` source profile: one CSV or Excel file of any layout (spec 6.5).

The file's own columns are mapped to the fields below. `suggest` proposes a mapping from the
header names and the values, the user confirms or changes it, and `read_lines` turns every
row into a `SalesLine`. The preview and the ingestion job share `read_lines`, so the totals a
user confirms are the totals that are loaded.
"""

import csv
import hashlib
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Literal

from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, Field

from app.ingestion.files import cell_text

PROFILE_NAME = "sales_v1"
CURRENCIES = ("INR", "USD", "EUR", "GBP", "BRL", "AED", "AUD", "CAD", "SGD")

HEADER_SCAN_ROWS = 30
SAMPLE_ROWS = 500
MAX_SEGMENTS = 500  # the most different categories, regions or states a breakdown can hold
MAX_AMOUNT = Decimal("9999999999.99")  # numeric(12,2)
MAX_QUANTITY = 2_147_483_647
TEXT_LIMIT = 120
EXAMPLES = 3


class SalesFileError(Exception):
    """The file cannot be read as a sales table; the message is shown to the user."""


# ------------------------------------------------------------------------------ fields

FieldName = Literal[
    "order_date", "line_total", "unit_price", "quantity", "order_id", "product", "category",
    "customer", "region", "state", "status", "discount", "refund", "shipping",
]  # fmt: skip

# Header names that suggest a field, best first. Compared in lower case, letters/digits only.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "order_date": (
        "order date", "invoice date", "sale date", "sales date", "bill date", "transaction date",
        "purchase date", "date", "order datetime", "date time", "datetime", "created at",
        "timestamp", "order time",
    ),
    "line_total": (
        "line total", "line amount", "total sales", "sales amount", "sale amount", "total amount",
        "total price", "item total", "sales", "revenue", "amount", "total", "net amount",
        "gross amount", "net sales", "gross sales", "turnover", "sale value", "sales value",
        "bill amount",
    ),
    "unit_price": (
        "unit price", "price each", "price per unit", "selling price", "sale price", "item price",
        "price", "rate", "mrp", "unit cost",
    ),
    "quantity": (
        "quantity", "qty", "quantity ordered", "order quantity", "qty sold", "units sold",
        "units", "quantity sold", "no of units", "pcs", "pieces",
    ),
    "order_id": (
        "order id", "order no", "order number", "invoice no", "invoice id", "invoice number",
        "invoice", "bill no", "bill number", "receipt no", "receipt number", "receipt id",
        "transaction id", "transaction no", "order ref", "order",
    ),
    "product": (
        "product name", "product", "item name", "item", "description", "item description",
        "product description", "product title", "sku", "stock code", "product id", "product code",
        "particulars", "medicine", "dish", "service",
    ),
    "category": (
        "category", "product category", "category name", "item category", "product line",
        "department", "product type", "item type", "sub category", "product group", "segment",
    ),
    "customer": (
        "customer id", "customer code", "customer name", "customer", "client name", "client",
        "client id", "buyer", "buyer name", "party name", "customer phone", "customer email",
        "phone", "mobile", "email",
    ),
    "region": (
        "region", "territory", "zone", "area", "branch", "store", "store name", "outlet", "shop",
        "store id", "location", "city", "country",
    ),
    "state": ("state", "province", "state name", "state province"),
    "status": ("status", "order status", "delivery status"),
    "discount": (
        "discount amount", "discount value", "total discount", "discount", "promo discount",
    ),
    "refund": (
        "refund amount", "refund", "refunded amount", "return amount", "returned amount",
        "amount refunded",
    ),
    "shipping": (
        "shipping amount", "shipping", "freight", "delivery charge", "delivery charges",
        "delivery fee", "shipping fee", "shipping charges", "freight value",
    ),
}  # fmt: skip
NUMERIC = ("line_total", "unit_price", "quantity", "discount", "refund", "shipping")
TEXT_SEGMENTS = ("category", "region", "state")
_KNOWN_HEADERS = {name for names in SYNONYMS.values() for name in names}


class ImportOptions(BaseModel):
    """How to read the file. Stored with the dataset, so a retry reads it the same way."""

    model_config = ConfigDict(extra="forbid")

    sheet: str | None = Field(default=None, max_length=200)
    header_row: int = Field(default=1, ge=1, le=HEADER_SCAN_ROWS)
    date_order: Literal["dmy", "mdy"] = "dmy"
    decimal_comma: bool = False
    columns: dict[FieldName, str] = Field(default_factory=dict)


# ------------------------------------------------------------------------------ reading


def _csv_format(path: Path) -> tuple[str, str]:
    """(encoding, delimiter). Excel on Windows often saves CSV as cp1252 or with ';'."""
    encoding = "utf-8-sig"
    try:
        with path.open("r", encoding=encoding) as handle:
            while handle.read(1 << 20):
                pass
    except UnicodeDecodeError:
        encoding = "cp1252"
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        head = [line for _, line in zip(range(HEADER_SCAN_ROWS), handle, strict=False)]
    # The delimiter that splits the most of the first lines into several cells.
    counts = {d: sum(line.count(d) for line in head) for d in (",", ";", "\t", "|")}
    best = max(counts, key=lambda d: (sum(d in line for line in head), counts[d]))
    if counts[";"] and sum(";" in line for line in head) == len(head):
        best = ";"  # a decimal comma makes ',' look common too
    return encoding, best if counts[best] else ","


def _rows(path: Path, kind: str, sheet: str | None) -> Iterator[list[str | None]]:
    if kind == "csv":
        encoding, delimiter = _csv_format(path)
        with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
            for row in csv.reader(handle, delimiter=delimiter):
                yield [v.strip() or None for v in row]
        return
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet is not None and sheet not in workbook.sheetnames:
            raise SalesFileError(f'the workbook has no sheet named "{sheet}"')
        worksheet = workbook[sheet] if sheet is not None else workbook.worksheets[0]
        for row in worksheet.iter_rows(values_only=True):
            yield [(cell_text(v) or "").strip() or None for v in row]
    finally:
        workbook.close()


def _sheets(path: Path, kind: str) -> list[str]:
    if kind == "csv":
        return []
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        return [ws.title for ws in workbook.worksheets]
    finally:
        workbook.close()


def _normal(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)  # InvoiceDate -> Invoice Date
    return " ".join(re.sub(r"[^a-z0-9]+", " ", spaced.lower()).split())


def column_names(header: list[str | None]) -> list[str]:
    """A distinct name for every column; blank and repeated headers get a number."""
    names: list[str] = []
    for i, raw in enumerate(header, start=1):
        base = " ".join((raw or "").split()) or f"Column {i}"
        name, n = base, 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        names.append(name)
    return names


def _find_header(rows: list[list[str | None]]) -> int:
    """1-based header row: the row with the most known column names, else the first row with
    two or more filled cells (sheets often start with a title)."""

    def known(row: list[str | None]) -> int:
        return sum(1 for v in row if v and _normal(v) in _KNOWN_HEADERS)

    best = max(range(len(rows)), key=lambda i: (known(rows[i]), -i), default=0)
    if rows and known(rows[best]) >= 2:
        return best + 1
    for i, row in enumerate(rows, start=1):
        if sum(v is not None for v in row) >= 2:
            return i
    raise SalesFileError("no table with at least two columns was found in the file")


# ------------------------------------------------------------------------------ values

_CURRENCY_TOKENS = re.compile(
    r"(?i)(?:\b(?:rs|inr|usd|eur|gbp|brl|aed|aud|cad|sgd)\b\.?|r\$|[₹$€£]|/-)"
)
_DOT_NUMBER = re.compile(r"-?(?:\d[\d,]*(?:\.\d+)?|\.\d+)")
_COMMA_NUMBER = re.compile(r"-?(?:\d[\d.]*(?:,\d+)?|,\d+)")
_CURRENCY_SIGNS = (("₹", "INR"), ("r$", "BRL"), ("€", "EUR"), ("£", "GBP"), ("$", "USD"))


def parse_number(text: str, decimal_comma: bool = False) -> Decimal | None:
    """A plain number from "₹ 1,23,456.50", "Rs. 500/-", "(120.00)" or "1.234,56"."""
    value = _CURRENCY_TOKENS.sub("", text).replace("\u00a0", "").replace(" ", "")
    value = value.replace("−", "-")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    if value.endswith("-") and value[:-1]:
        value = "-" + value[:-1]
    pattern = _COMMA_NUMBER if decimal_comma else _DOT_NUMBER
    if not pattern.fullmatch(value):
        return None
    value = value.replace(".", "").replace(",", ".") if decimal_comma else value.replace(",", "")
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


_DMY = ("%d/%m/%Y", "%d/%m/%y")
_MDY = ("%m/%d/%Y", "%m/%d/%y")
_NAMED = ("%d/%b/%Y", "%d/%B/%Y", "%d/%b/%y", "%b/%d/%Y", "%B/%d/%Y", "%Y/%m/%d", "%Y%m%d")
_TIME = re.compile(r"[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*([AaPp][Mm])?.*$")
_NUMERIC_DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](?:\d{4}|\d{2})\b")


@lru_cache(maxsize=100_000)
def parse_date(text: str, date_order: str = "dmy") -> datetime | None:
    """A date with an optional time. All-number dates follow `date_order`; years come first
    only as YYYY-MM-DD. A time zone is dropped: dates stay as written in the file."""
    value = text.strip()
    if re.fullmatch(r"\d{5}(?:\.\d+)?", value):  # Excel's day number, in an unformatted cell
        value = (datetime(1899, 12, 30) + timedelta(days=float(value))).isoformat(sep=" ")
    hour = minute = second = 0
    if match := _TIME.search(value):
        hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
        if match[4]:
            hour = hour % 12 + (12 if match[4].lower() == "pm" else 0)
        value = value[: match.start()]
    value = re.sub(r"(?i)^(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+", "", value)
    value = re.sub(r"[\s,.\-]+", "/", value.strip()).strip("/")
    for fmt in (*(_DMY if date_order == "dmy" else _MDY), *_NAMED):
        try:
            day = datetime.strptime(value, fmt)
            result = day.replace(hour=hour, minute=minute, second=second)
        except ValueError:
            continue
        # Typing mistakes such as 2204 would stretch the whole timeline.
        if result.year >= 1990 and result.date() <= date.today() + timedelta(days=366):
            return result
    return None


def _date_order(values: list[str]) -> tuple[Literal["dmy", "mdy"], bool]:
    """(order, ambiguous) for all-number dates; ambiguous when no day is above 12."""
    parts = [m.groups() for v in values if (m := _NUMERIC_DATE.match(v))]
    day_first = sum(int(a) > 12 for a, _ in parts)
    month_first = sum(int(b) > 12 for _, b in parts)
    ambiguous = bool(parts) and not day_first and not month_first
    return ("mdy" if month_first > day_first else "dmy"), ambiguous


# ------------------------------------------------------------------------------ suggestions


@dataclass
class Table:
    """The start of the file: enough to suggest a mapping."""

    sheets: list[str]
    sheet: str | None
    header_row: int
    columns: list[str]
    samples: list[list[str]]  # non-empty values per column, up to SAMPLE_ROWS rows


def open_table(path: Path, kind: str, sheet: str | None = None) -> Table:
    sheets = _sheets(path, kind)
    if kind == "xlsx" and sheet is None:
        sheet = _best_sheet(path, kind, sheets)
    rows = _rows(path, kind, sheet)
    head = [row for _, row in zip(range(HEADER_SCAN_ROWS + SAMPLE_ROWS), rows, strict=False)]
    rows.close()
    header_row = _find_header(head[:HEADER_SCAN_ROWS])
    body = head[header_row:]
    width = max((len(r) for r in head[header_row - 1 :]), default=0)
    header = head[header_row - 1] + [None] * width
    columns = column_names(header[:width])
    samples = [[r[i] for r in body if i < len(r) and r[i] is not None] for i in range(width)]
    # Excel sheets often carry empty columns on the right.
    keep = [i for i in range(width) if samples[i] or header[i] is not None]
    return Table(sheets, sheet, header_row, [columns[i] for i in keep], [samples[i] for i in keep])


def _best_sheet(path: Path, kind: str, sheets: list[str]) -> str:
    """The sheet whose first rows hold the most known column names; the first one if equal."""

    def score(name: str) -> int:
        rows = _rows(path, kind, name)
        head = [row for _, row in zip(range(HEADER_SCAN_ROWS), rows, strict=False)]
        rows.close()
        return max((sum(1 for v in r if v and _normal(v) in _KNOWN_HEADERS) for r in head),
                   default=0)  # fmt: skip

    return max(sheets, key=lambda name: (score(name), -sheets.index(name)))


def _share(values: list[str], ok) -> float:
    return sum(1 for v in values if ok(v)) / len(values) if values else 0.0


def suggest(table: Table) -> tuple[ImportOptions, list[str]]:
    """A proposed mapping, and notes that explain the choices a user should look at."""
    notes: list[str] = []
    amounts = [v for s in table.samples for v in s if re.search(r"\d", v)]
    # "12,50" but not "1,23,456" (Indian grouping).
    comma = sum(bool(re.fullmatch(r"\D*[\d.]*\d,\d{1,2}\D*", v)) for v in amounts)
    dot = sum(bool(re.search(r"\d\.\d{1,2}$", v)) for v in amounts)
    decimal_comma = comma > dot

    def fits(name: str, values: list[str]) -> bool:
        if name == "order_date":
            dmy = _share(values, lambda v: parse_date(v, "dmy"))
            return max(dmy, _share(values, lambda v: parse_date(v, "mdy"))) >= 0.8
        if name in NUMERIC:
            return _share(values, lambda v: parse_number(v, decimal_comma) is not None) >= 0.8
        return bool(values)

    columns: dict[str, str] = {}
    normal = [_normal(c) for c in table.columns]
    # Exact names first, in the order of SYNONYMS, so "Order Date" beats "Ship Date".
    for name, synonyms in SYNONYMS.items():
        for synonym in synonyms:
            match = next(
                (c for c, n, s in zip(table.columns, normal, table.samples, strict=True)
                 if n == synonym and c not in columns.values() and fits(name, s)),
                None,
            )  # fmt: skip
            if match:
                columns[name] = match
                break
    sample_of = dict(zip(table.columns, table.samples, strict=True))
    if "order_date" not in columns:
        other = next((c for c in table.columns
                      if c not in columns.values() and fits("order_date", sample_of[c])
                      and not all(v.isdigit() for v in sample_of[c])), None)  # fmt: skip
        if other:
            columns["order_date"] = other
    if "discount" in columns:
        values = sample_of[columns["discount"]]
        numbers = [parse_number(v, decimal_comma) for v in values]
        if any("%" in v for v in values) or all(n is None or abs(n) <= 1 for n in numbers):
            notes.append(f'"{columns.pop("discount")}" looks like a rate, not an amount, so it '
                         "is not used.")  # fmt: skip
        elif "line_total" in columns:
            notes.append(f'"{columns.pop("discount")}" is not used, because the sales amount may '
                         "already include it. Select it only if the amount is before "
                         "discount.")  # fmt: skip
    if "region" not in columns and "state" in columns:
        columns["region"] = columns.pop("state")
    if "category" not in columns and "product" in columns:
        columns["category"] = columns["product"]
        notes.append(f'There is no category column, so sales are grouped by '
                     f'"{columns["product"]}".')  # fmt: skip
    if "order_id" not in columns:
        notes.append("There is no order or bill number, so every row counts as one order.")

    date_order: Literal["dmy", "mdy"] = "dmy"
    if "order_date" in columns:
        date_order, ambiguous = _date_order(sample_of[columns["order_date"]])
        if ambiguous:
            notes.append("The dates can be read as day/month or month/day. Check the date order.")
    options = ImportOptions(
        sheet=table.sheet, header_row=table.header_row, date_order=date_order,
        decimal_comma=decimal_comma, columns=columns,
    )  # fmt: skip
    return options, notes


def guess_currency(table: Table) -> str | None:
    text = " ".join([*table.columns, *(v for s in table.samples for v in s[:20])]).lower()
    for sign, code in _CURRENCY_SIGNS:
        if sign in text:
            return code
    for code in CURRENCIES:
        if re.search(rf"\b{code.lower()}\b", text):
            return code
    return "INR" if re.search(r"\brs\b", text) else None


def mapping_problems(options: ImportOptions, columns: list[str]) -> list[str]:
    """What is wrong with a mapping, in words for the user; empty when it can be used."""
    problems = [
        f'column "{column}" is not in the file'
        for column in dict.fromkeys(options.columns.values())
        if column not in columns
    ]
    if "order_date" not in options.columns:
        problems.append("choose the column with the sale date")
    if "line_total" not in options.columns and "unit_price" not in options.columns:
        problems.append("choose the column with the sales amount or the unit price")
    return problems


# ------------------------------------------------------------------------------ rows


@dataclass(slots=True)
class SalesLine:
    source_row: int
    order_ref: str | None = None
    ordered_at: datetime | None = None
    customer_key: str | None = None
    product: str | None = None
    category: str | None = None
    region: str | None = None
    state: str | None = None
    quantity: int | None = None
    unit_price: Decimal | None = None
    line_amount: Decimal | None = None
    discount: Decimal | None = None
    refund: Decimal | None = None
    shipping: Decimal | None = None
    cancelled: bool = False
    notes: list[str] = field(default_factory=list)
    problem: str | None = None  # why the row is not loaded
    problem_value: str | None = None  # the text that caused it (preview only)


_CANCELLED = re.compile(r"\b(?:cancel\w*|void\w*|returned|refunded|rejected|failed)\b", re.I)
_TOTAL_ROW = re.compile(r"^(?:grand |sub ?|net )?totals?\b", re.I)


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def customer_code(dataset_salt: str, value: str) -> str:
    """Customers are stored as a code, never as the name, phone number or e-mail address."""
    text = " ".join(value.split()).casefold()
    return hashlib.sha256(f"{dataset_salt}:{text}".encode()).hexdigest()[:20]


class _LineReader:
    def __init__(self, options: ImportOptions, columns: list[str], salt: str) -> None:
        self.options = options
        self.salt = salt
        self.position = {f: columns.index(c) for f, c in options.columns.items()}
        self.spelling: dict[tuple[str, str], str] = {}
        self.seen: set[bytes] = set()

    def _get(self, row: list[str | None], name: str) -> str | None:
        i = self.position.get(name)
        return row[i] if i is not None and i < len(row) else None

    def _label(self, name: str, value: str | None) -> str | None:
        """Tidy text; the first spelling wins, so "grocery" and "Grocery " are one group."""
        if value is None:
            return None
        text = " ".join(value.split())[:TEXT_LIMIT]
        if not re.search(r"[^\W\d_]", text):
            # A bare number such as store 12 would read like a figure in an answer.
            text = f"{self.options.columns[name]} {text}"[:TEXT_LIMIT]
        return self.spelling.setdefault((name, text.casefold()), text)

    def read(self, source_row: int, row: list[str | None]) -> SalesLine:
        line = SalesLine(source_row)
        opt = self.options

        def fail(problem: str, value: str | None = None) -> SalesLine:
            line.problem, line.problem_value = problem, value
            return line

        raw_date = self._get(row, "order_date")
        line.ordered_at = parse_date(raw_date, opt.date_order) if raw_date else None
        if line.ordered_at is None:
            if any(v and _TOTAL_ROW.match(v) for v in row):
                return fail("summary_row")
            return fail("missing_date" if raw_date is None else "invalid_date", raw_date)

        numbers: dict[str, Decimal | None] = {}
        for name in NUMERIC:
            raw = self._get(row, name)
            numbers[name] = parse_number(raw, opt.decimal_comma) if raw else None
        quantity, price, total = (numbers[n] for n in ("quantity", "unit_price", "line_total"))
        uses_total = "line_total" in self.position
        amount_field = "line_total" if uses_total else "unit_price"
        if numbers[amount_field] is None:
            raw = self._get(row, amount_field)
            return fail("missing_amount" if raw is None else "invalid_amount", raw)
        if "quantity" in self.position and quantity is None:
            if not uses_total:
                return fail("invalid_quantity", self._get(row, "quantity"))
            line.notes.append("quantity_assumed")
        if quantity is None:
            quantity = Decimal(1)
        if quantity < 0 or numbers[amount_field] < 0:
            return fail("return_row", self._get(row, amount_field))
        amount = _money(total if uses_total else price * quantity)
        if quantity == 0:
            if amount == 0:
                return fail("invalid_quantity", self._get(row, "quantity"))
            quantity = Decimal(1)
            line.notes.append("quantity_assumed")
        if amount > MAX_AMOUNT or quantity > MAX_QUANTITY:
            return fail("invalid_amount", self._get(row, amount_field))
        if quantity != quantity.to_integral_value():
            line.notes.append("fractional_quantity")
            quantity = Decimal(1)
        line.quantity = int(quantity)
        line.line_amount = amount
        unit = price if price is not None and price >= 0 else amount / quantity
        line.unit_price = min(_money(unit), MAX_AMOUNT)

        for name in ("discount", "refund", "shipping"):
            if name not in self.position:
                continue
            value, raw = numbers[name], self._get(row, name)
            if (raw is not None and value is None) or (value and abs(value) > MAX_AMOUNT):
                line.notes.append(f"unreadable_{name}")
                value = None
            setattr(line, name, _money(abs(value)) if value is not None else Decimal(0))

        line.order_ref = self._get(row, "order_id")
        if "order_id" in self.position and line.order_ref is None:
            line.notes.append("missing_order_id")
        customer = self._get(row, "customer")
        if customer is not None:
            line.customer_key = customer_code(self.salt, customer)
        elif "customer" in self.position:
            line.notes.append("missing_customer")
        line.product = self._label("product", self._get(row, "product"))
        for name in TEXT_SEGMENTS:
            if name in self.position:
                value = self._label(name, self._get(row, name))
                setattr(line, name, value)
                if value is None:
                    line.notes.append(f"missing_{name}")
        line.cancelled = bool(_CANCELLED.search(self._get(row, "status") or ""))

        # Two equal rows are a repeated export only when they carry the same bill number.
        # Without one they can be two real sales, so both are kept.
        if line.order_ref is not None:
            digest = hashlib.md5("\x1f".join(v or "" for v in row).encode()).digest()
            if digest in self.seen:
                return fail("exact_duplicate")
            self.seen.add(digest)
        return line


def read_lines(path: Path, kind: str, options: ImportOptions, salt: str) -> Iterator[SalesLine]:
    """Every non-blank data row, parsed. Raises SalesFileError if the mapping does not fit."""
    rows = _rows(path, kind, options.sheet)
    try:
        header: list[str | None] = []
        for _ in range(options.header_row):
            header = next(rows, None) or []
        body = iter(rows)
        columns = column_names(header + [None] * 200)  # rows may be wider than the header
        if problems := mapping_problems(options, columns):
            raise SalesFileError("; ".join(problems))
        reader = _LineReader(options, columns, salt)
        for source_row, row in enumerate(body, start=options.header_row + 1):
            if any(v is not None for v in row):
                yield reader.read(source_row, row)
    finally:
        rows.close()


# ------------------------------------------------------------------------------ check

BAD_ROWS = ("missing_date", "invalid_date", "missing_amount", "invalid_amount", "invalid_quantity")


def blocking_problem(
    total: int, problems: dict[str, int], usable: int, segments: dict[str, int], max_rate: float
) -> str | None:
    """Why this file must not be loaded with this mapping, or None."""
    checked = total - problems.get("summary_row", 0)
    bad = sum(problems.get(p, 0) for p in BAD_ROWS)
    if usable == 0:
        return "No row has both a readable date and a readable amount."
    if bad > max(1, max_rate * checked):
        return (
            f"{bad:,} of {checked:,} rows have no readable date, amount or quantity "
            f"(the limit is {max_rate:.0%}). Check the selected columns and the date order."
        )
    for name, n in segments.items():
        if n > MAX_SEGMENTS:
            return (
                f"The {name} column has {n:,} different values (the limit is {MAX_SEGMENTS}). "
                f"Choose a broader column, or none."
            )
    return None


def check(lines: Iterator[SalesLine], max_rate: float) -> dict:
    """What loading these lines would give, for the user to compare with their own figures."""
    total = 0
    problems: Counter[str] = Counter()
    notes: Counter[str] = Counter()
    examples: dict[str, list[dict]] = {}
    orders: set[tuple] = set()
    cancelled: set[tuple] = set()
    amount = cancelled_amount = Decimal(0)
    first = last = None
    segments: dict[str, set[str]] = {name: set() for name in TEXT_SEGMENTS}
    per_order: dict[tuple, list[Decimal]] = {}
    for line in lines:
        total += 1
        if line.problem:
            problems[line.problem] += 1
            shown = examples.setdefault(line.problem, [])
            if len(shown) < EXAMPLES:
                shown.append({"row": line.source_row, "value": (line.problem_value or "")[:80]})
            continue
        notes.update(line.notes)
        day = line.ordered_at.date()
        first, last = min(first or day, day), max(last or day, day)
        key = (line.order_ref, day) if line.order_ref is not None else (None, line.source_row)
        for name in TEXT_SEGMENTS:
            if (value := getattr(line, name)) is not None:
                segments[name].add(value)
        if line.cancelled:
            cancelled.add(key)
            cancelled_amount += line.line_amount
            continue
        orders.add(key)
        amount += line.line_amount
        if line.order_ref is not None:
            per_order.setdefault(key, []).append(line.line_amount)
    usable = total - sum(problems.values())
    warnings = []
    multi = [a for a in per_order.values() if len(a) > 1]
    if len(multi) >= 5 and sum(len(set(a)) == 1 for a in multi) >= 0.9 * len(multi):
        warnings.append(
            "Almost every bill with several rows has the same amount on each row. If that is the "
            "total of the whole bill, sales are counted more than once: use the unit price and "
            "quantity instead."
        )
    return {
        "rows": total,
        "usable_rows": usable,
        "orders": len(orders),
        "cancelled_orders": len(cancelled - orders),
        "sales": amount,
        "cancelled_sales": cancelled_amount,
        "first_date": first,
        "last_date": last,
        "problems": [
            {"problem": p, "rows": n, "examples": examples[p]} for p, n in problems.most_common()
        ],
        "notes": [{"note": k, "rows": n} for k, n in notes.most_common()],
        "warnings": warnings,
        "blocking": blocking_problem(
            total, problems, len(orders), {k: len(v) for k, v in segments.items()}, max_rate
        ),
    }
