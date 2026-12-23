"""Validate analytical SQL with sqlglot (spec 9.3) and re-render it.

The 7 steps:
  1. parse (PostgreSQL dialect); exactly one statement; a parse error is a rejection;
  2. the root is a SELECT, a set operation of SELECTs, or a WITH whose body is a SELECT;
  3. walk every node: reject DML/DDL, Command, INTO, row locks and transaction statements;
  4. every table is an analytics view or a CTE defined in the same query;
  5. every function is on the allow-list;
  6. LIMIT <= max rows, added or lowered as needed;
  7. re-render from the validated AST. Only the re-rendered SQL is executed.

Named parameters (`:start`) are kept as bound parameters: the rendered SQL uses psycopg's
`%(name)s` placeholders, and every other `%` is escaped.
"""

import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.sqlguard import allowlist

ALLOWED_VIEWS = frozenset({"order_facts", "order_line_facts", "payment_facts"})
DEFAULT_MAX_ROWS = 1000

# fmt: off
_FORBIDDEN_NAMES = (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterTable",
    "TruncateTable", "Command", "Transaction", "Commit", "Rollback", "Set", "Copy", "Use",
    "Pragma", "Describe", "Grant", "Revoke", "Analyze", "Kill", "Comment", "Refresh",
    "LoadData", "Cache", "Uncache",
)
# fmt: on
FORBIDDEN_STATEMENTS: tuple[type[exp.Expression], ...] = tuple(
    cls for name in _FORBIDDEN_NAMES if (cls := getattr(exp, name, None)) is not None
)
_SET_OPERATION = getattr(exp, "SetOperation", None) or exp.Union
_SENTINEL = "__qmparam_{}__"
_SENTINEL_RE = re.compile(r"__qmparam_([a-z_][a-z0-9_]*)__")


@dataclass(frozen=True)
class ValidatedSQL:
    sql: str  # re-rendered, psycopg %(name)s placeholders, '%' escaped
    tables: tuple[str, ...]
    functions: tuple[str, ...]
    params: tuple[str, ...]
    limit: int
    limit_changed: bool = False


@dataclass(frozen=True)
class Rejection:
    code: str
    reason: str
    details: dict = field(default_factory=dict)


def _ident(node: exp.Expression | None) -> str:
    """PostgreSQL folds unquoted identifiers to lower case; quoted ones are exact."""
    if node is None:
        return ""
    if isinstance(node, exp.Identifier) and node.quoted:
        return node.name
    return node.name.lower()


def _select_like(node: exp.Expression) -> bool:
    if isinstance(node, exp.Select):
        return True
    if isinstance(node, _SET_OPERATION):
        return _select_like(node.this) and _select_like(node.expression)
    if isinstance(node, exp.Subquery):
        return _select_like(node.this)
    return False


def _apply_limit(root: exp.Expression, max_rows: int) -> tuple[int, bool] | Rejection:
    limit = root.args.get("limit")
    if limit is None:
        root.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
        return max_rows, True
    if not isinstance(limit, exp.Limit):
        return Rejection("invalid_limit", "use LIMIT n (FETCH is not supported)")
    value = limit.expression
    if isinstance(value, exp.Null) or (isinstance(value, exp.Var) and value.name.upper() == "ALL"):
        limit.set("expression", exp.Literal.number(max_rows))
        return max_rows, True
    if not (isinstance(value, exp.Literal) and not value.is_string and value.name.isdigit()):
        return Rejection("invalid_limit", "LIMIT must be a whole-number literal")
    n = int(value.name)
    if n > max_rows:
        limit.set("expression", exp.Literal.number(max_rows))
        return max_rows, True
    return n, False


def validate(
    sql: str, *, max_rows: int = DEFAULT_MAX_ROWS, allow_any_function: bool = False
) -> ValidatedSQL | Rejection:
    """Validate `sql`. `allow_any_function` exists only for tests of the database timeout."""
    # 1. Parse: exactly one statement.
    if not sql or not sql.strip():
        return Rejection("parse_error", "empty query")
    if "__qmparam_" in sql.lower():
        return Rejection("invalid_parameter", "reserved parameter marker in query text")
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as exc:
        return Rejection("parse_error", "the query could not be parsed", {"error": str(exc)[:300]})
    if len(statements) != 1:
        return Rejection(
            "multiple_statements", "exactly one statement is allowed", {"count": len(statements)}
        )
    root = statements[0]

    # 2. Root type.
    if isinstance(root, FORBIDDEN_STATEMENTS):
        return Rejection("forbidden_statement", f"{type(root).__name__} statements are not allowed")
    if not _select_like(root):
        return Rejection("not_select", "only SELECT queries are allowed")

    # 3. Forbidden nodes anywhere (e.g. DML inside a CTE, SELECT INTO, FOR UPDATE).
    for node in root.walk():
        if isinstance(node, FORBIDDEN_STATEMENTS):
            return Rejection(
                "forbidden_statement", f"{type(node).__name__} is not allowed inside a query"
            )
        if isinstance(node, exp.Into):
            return Rejection("select_into", "SELECT INTO is not allowed")
        if isinstance(node, exp.Lock):
            return Rejection("row_lock", "row locks (FOR UPDATE / FOR SHARE) are not allowed")

    # 4. Tables: analytics views or CTEs defined in this query.
    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    tables: set[str] = set()
    for table in root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return Rejection("forbidden_table", "table functions are not allowed")
        name, schema, catalog = _ident(table.this), _ident(table.args.get("db")), table.catalog
        if not schema and not catalog and name in cte_names:
            continue
        if schema == "analytics" and not catalog and name in ALLOWED_VIEWS:
            tables.add(f"analytics.{name}")
            continue
        shown = ".".join(p for p in (catalog, schema, name) if p)
        return Rejection(
            "forbidden_table",
            f"table {shown!r} is not allowed; use analytics.order_facts, "
            "analytics.order_line_facts or analytics.payment_facts",
            {"table": shown},
        )

    # 5. Functions.
    functions: set[str] = set()
    for node in root.find_all(exp.Func):
        fname = allowlist.function_name(node)
        if not allow_any_function and not allowlist.is_allowed(node):
            return Rejection(
                "forbidden_function", f"function {fname!r} is not allowed", {"function": fname}
            )
        functions.add(fname)

    # Parameters: only named ones (:name), rendered as sentinels and then %(name)s.
    params: set[str] = set()
    for node in list(root.find_all(exp.Placeholder, exp.Parameter)):
        name = node.name if isinstance(node, exp.Placeholder) else ""
        if not name or not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
            return Rejection("invalid_parameter", "only named parameters like :start are allowed")
        params.add(name)
        node.replace(exp.Var(this=_SENTINEL.format(name)))

    # 6. LIMIT.
    limited = _apply_limit(root, max_rows)
    if isinstance(limited, Rejection):
        return limited
    limit, changed = limited

    # 7. Re-render from the AST, without comments.
    rendered = root.sql(dialect="postgres", comments=False)
    rendered = _SENTINEL_RE.sub(r"%(\1)s", rendered.replace("%", "%%"))
    return ValidatedSQL(
        sql=rendered,
        tables=tuple(sorted(tables)),
        functions=tuple(sorted(functions)),
        params=tuple(sorted(params)),
        limit=limit,
        limit_changed=changed,
    )
