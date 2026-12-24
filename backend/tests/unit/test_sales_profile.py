"""Reading sales files of any layout: numbers, dates, column suggestions and row rules."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.ingestion import profile_sales as ps


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1200", "1200"), ("1,234.50", "1234.50"), ("₹ 1,23,456.50", "123456.50"),
        ("Rs. 500/-", "500"), ("$12.99", "12.99"), ("R$ 10.00", "10.00"), ("(120.00)", "-120.00"),
        ("-5", "-5"), ("INR 40", "40"), (".5", "0.5"), ("50-", "-50"),
    ],
)  # fmt: skip
def test_parse_number(text: str, expected: str) -> None:
    assert ps.parse_number(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "abc", "12%", "1.2.3", "12 kg", "N/A", "-", "1e5"])
def test_text_is_not_a_number(text: str) -> None:
    assert ps.parse_number(text) is None


def test_decimal_comma() -> None:
    assert ps.parse_number("1.234,56", True) == Decimal("1234.56")
    assert ps.parse_number("€ 12,5", True) == Decimal("12.5")


@pytest.mark.parametrize(
    ("text", "order", "expected"),
    [
        ("05/01/2024", "dmy", datetime(2024, 1, 5)), ("05/01/2024", "mdy", datetime(2024, 5, 1)),
        ("5-1-24", "dmy", datetime(2024, 1, 5)), ("2024-01-05", "mdy", datetime(2024, 1, 5)),
        ("2024-01-05T10:30:00Z", "dmy", datetime(2024, 1, 5, 10, 30)),
        ("05-Jan-2024", "dmy", datetime(2024, 1, 5)), ("Jan 5, 2024", "dmy", datetime(2024, 1, 5)),
        ("1/5/2024 2:05 PM", "mdy", datetime(2024, 1, 5, 14, 5)),
        ("Friday, 5 January 2024", "dmy", datetime(2024, 1, 5)),
        ("45296", "dmy", datetime(2024, 1, 5)), ("20240105", "dmy", datetime(2024, 1, 5)),
    ],
)  # fmt: skip
def test_parse_date(text: str, order: str, expected: datetime) -> None:
    assert ps.parse_date(text, order) == expected


@pytest.mark.parametrize("text", ["31/02/2024", "Total", "05/01/2204", "12", "13/13/2024"])
def test_not_a_date(text: str) -> None:
    assert ps.parse_date(text, "dmy") is None


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def test_suggests_a_grocery_shop_file(tmp_path: Path) -> None:
    path = write(
        tmp_path / "shop.csv",
        "Bill No,Bill Date,Item Name,Qty,Rate,Amount,Customer Name,Branch\n"
        "1,25/01/2024,Rice 5 kg,2,300,600,Ravi,Andheri\n"
        "2,26/01/2024,Tea,1,120,120,Meena,Bandra\n",
    )
    options, notes = ps.suggest(ps.open_table(path, "csv"))
    assert options.columns == {
        "order_id": "Bill No", "order_date": "Bill Date", "product": "Item Name",
        "category": "Item Name", "quantity": "Qty", "unit_price": "Rate", "line_total": "Amount",
        "customer": "Customer Name", "region": "Branch",
    }  # fmt: skip
    assert options.date_order == "dmy"
    assert any("no category column" in n for n in notes)


def test_suggests_superstore_columns_and_ignores_a_discount_rate(tmp_path: Path) -> None:
    path = write(
        tmp_path / "superstore.csv",
        "Row ID,Order ID,Order Date,Ship Date,Customer ID,Region,State,Category,Sub-Category,"
        "Product Name,Sales,Quantity,Discount,Profit\n"
        "1,CA-1,11/8/2016,11/11/2016,CG-1,South,Kentucky,Furniture,Chairs,Chair,261.96,2,0,41.9\n"
        "2,CA-2,6/16/2016,6/18/2016,CG-2,West,California,Office,Labels,Label,14.62,2,0.2,6.87\n",
    )
    options, notes = ps.suggest(ps.open_table(path, "csv"))
    assert options.columns["order_date"] == "Order Date"
    assert options.columns["line_total"] == "Sales"
    assert (options.columns["region"], options.columns["state"]) == ("Region", "State")
    assert "discount" not in options.columns
    assert options.date_order == "mdy"
    assert any("looks like a rate" in n for n in notes)


def test_excel_with_title_rows_picks_the_sales_sheet(tmp_path: Path) -> None:
    book = Workbook()
    book.active.title = "Notes"
    book.active.append(["Prepared by the owner"])
    sheet = book.create_sheet("Sales 2024")
    for row in (["My Shop"], [], ["Date", "Product", "Amount"],
                [datetime(2024, 1, 5), "Tea", 120.5],
                [datetime(2024, 1, 6), "Rice", 300]):  # fmt: skip
        sheet.append(row)
    path = tmp_path / "shop.xlsx"
    book.save(path)
    table = ps.open_table(path, "xlsx")
    assert (table.sheet, table.header_row) == ("Sales 2024", 3)
    options, _ = ps.suggest(table)
    result = ps.check(ps.read_lines(path, "xlsx", options, "s"), 0.05)
    assert (result["orders"], result["sales"]) == (2, Decimal("420.50"))
    assert result["blocking"] is None


def test_windows_encoding_semicolons_and_decimal_comma(tmp_path: Path) -> None:
    path = write(
        tmp_path / "eu.csv",
        "Date;Product;Amount\n13/01/2024;Café;12,50\n14/01/2024;Thé;1.200,00\n",
        "cp1252",
    )  # fmt: skip
    options, _ = ps.suggest(ps.open_table(path, "csv"))
    assert options.decimal_comma
    lines = list(ps.read_lines(path, "csv", options, "s"))
    assert [(x.product, x.line_amount) for x in lines] == [
        ("Café", Decimal("12.50")), ("Thé", Decimal("1200.00")),
    ]  # fmt: skip


def test_indian_grouping_is_not_a_decimal_comma(tmp_path: Path) -> None:
    path = write(tmp_path / "in.csv", 'Date,Amount\n13/01/2024,"1,23,456"\n14/01/2024,"2,34,567"\n')
    options, _ = ps.suggest(ps.open_table(path, "csv"))
    assert not options.decimal_comma
    assert ps.check(ps.read_lines(path, "csv", options, "s"), 0.05)["sales"] == Decimal("358023")


MESSY = (
    "Bill,Date,Item,Category,Qty,Price,Amount,Customer,Store,Status\n"
    "1,01/01/2024,Tea,Grocery,2,50,100,Ravi,12,Paid\n"
    "1,01/01/2024,Tea,Grocery,2,50,100,Ravi,12,Paid\n"  # exact duplicate of the row above
    "2,02/01/2024,Tea, grocery ,1,50,50,RAVI ,12,Paid\n"  # same category and customer
    "3,03/01/2024,Rice,Grocery,1.5,60,90,Meena,12,Paid\n"  # sold by weight
    "4,04/01/2024,Rice,,1,60,60,,12,Cancelled\n"  # no category, no customer, cancelled
    "5,05/01/2024,Rice,Grocery,-1,60,-60,Meena,12,Paid\n"  # a return
    ",,Grand Total,,,,340,,,\n"
)


def options_for(path: Path, **columns: str) -> ps.ImportOptions:
    options, _ = ps.suggest(ps.open_table(path, "csv"))
    return options.model_copy(update={"columns": {**options.columns, **columns}})


def test_messy_rows(tmp_path: Path) -> None:
    path = write(tmp_path / "messy.csv", MESSY)
    options = options_for(path, order_id="Bill")
    lines = list(ps.read_lines(path, "csv", options, "s"))
    assert [x.problem for x in lines] == [
        None, "exact_duplicate", None, None, None, "return_row", "summary_row",
    ]  # fmt: skip
    assert lines[2].category == "Grocery"
    assert lines[2].customer_key == lines[0].customer_key
    assert lines[0].region == "Store 12"
    assert "fractional_quantity" in lines[3].notes
    assert lines[3].line_amount == Decimal("90.00")
    assert lines[4].cancelled
    result = ps.check(iter(lines), 0.05)
    assert (result["sales"], result["orders"]) == (Decimal("240.00"), 3)
    assert (result["cancelled_sales"], result["cancelled_orders"]) == (Decimal("60.00"), 1)


def test_customer_names_are_not_kept(tmp_path: Path) -> None:
    path = write(tmp_path / "messy.csv", MESSY)
    for line in ps.read_lines(path, "csv", options_for(path), "s"):
        assert "ravi" not in str(line.customer_key).lower()


def test_equal_rows_without_a_bill_number_are_both_sales(tmp_path: Path) -> None:
    path = write(tmp_path / "tea.csv", "Date,Item,Amount\n13/01/2024,Tea,10\n13/01/2024,Tea,10\n")
    result = ps.check(ps.read_lines(path, "csv", options_for(path), "s"), 0.05)
    assert (result["orders"], result["sales"]) == (2, Decimal("20.00"))


def test_price_times_quantity_without_a_total(tmp_path: Path) -> None:
    path = write(tmp_path / "p.csv", "Date,Qty,Unit Price\n13/01/2024,3,9.99\n14/01/2024,1.5,10\n")
    result = ps.check(ps.read_lines(path, "csv", options_for(path), "s"), 0.05)
    assert result["sales"] == Decimal("44.97")


def test_wrong_columns_are_blocked(tmp_path: Path) -> None:
    path = write(tmp_path / "x.csv", "Date,Item,Amount\n13/01/2024,Tea,10\n14/01/2024,Rice,20\n")
    result = ps.check(ps.read_lines(path, "csv", options_for(path, line_total="Item"), "s"), 0.05)
    assert "No row has" in result["blocking"]
    with pytest.raises(ps.SalesFileError, match="not in the file"):
        list(ps.read_lines(path, "csv", options_for(path, line_total="Missing"), "s"))


def test_repeated_bill_totals_are_warned_about(tmp_path: Path) -> None:
    rows = "".join(
        f"{b},{b + 12}/01/2024,item {i},{b * 100}\n" for b in range(1, 7) for i in (1, 2)
    )
    path = write(tmp_path / "t.csv", "Bill No,Date,Item,Amount\n" + rows)
    result = ps.check(ps.read_lines(path, "csv", options_for(path), "s"), 0.05)
    assert any("counted more than once" in w for w in result["warnings"])
