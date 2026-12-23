"""Functions analytical SQL may call (spec 9.3 step 5). Everything else is rejected.

sqlglot parses most known functions into dedicated expression classes; unknown ones become
`exp.Anonymous` and are matched by name. Names that a given sqlglot version does not define
are ignored, so the list fails closed.
"""

from sqlglot import exp

# fmt: off
_CLASS_NAMES = {
    # Aggregates
    "Sum", "Count", "Avg", "Min", "Max", "Stddev", "StddevPop", "StddevSamp", "Variance",
    "VariancePop", "PercentileCont", "PercentileDisc", "ArrayAgg", "GroupConcat", "CountIf",
    "LogicalAnd", "LogicalOr",
    # Date and time
    "TimestampTrunc", "DateTrunc", "Extract", "CurrentDate", "CurrentTimestamp", "CurrentTime",
    "DateFromParts", "TimeToStr", "StrToTime", "StrToDate", "Date", "DateAdd", "DateSub",
    "DateDiff", "TsOrDsToDate", "TimestampAdd", "TimestampSub", "TimestampDiff",
    # Math
    "Abs", "Round", "Ceil", "Floor", "Sqrt", "Pow", "Ln", "Log", "Exp", "Sign", "Mod",
    "SafeDivide", "IntDiv",
    # String
    "Lower", "Upper", "Length", "Substring", "Trim", "Concat", "ConcatWs", "Initcap", "Left",
    "Right", "Pad", "StrPosition", "Replace",
    # Conditional
    "Case", "If", "Coalesce", "Nullif", "Greatest", "Least",
    # Cast
    "Cast", "TryCast",
    # Window
    "RowNumber", "Rank", "DenseRank", "PercentRank", "CumeDist", "Ntile", "Lag", "Lead",
    "FirstValue", "LastValue", "NthValue",
    # Operators and structure that sqlglot models as functions
    "And", "Or", "Xor", "Exists", "Array",
}
# fmt: on

ALLOWED_CLASSES: tuple[type[exp.Func], ...] = tuple(
    cls for name in sorted(_CLASS_NAMES) if (cls := getattr(exp, name, None)) is not None
)

# Functions sqlglot keeps as Anonymous, by lower-case name.
ALLOWED_ANONYMOUS = frozenset(
    {
        "age",  # interval between dates
        "date_part",
        "to_char",
        "to_date",
        "make_date",
        "trunc",  # numeric truncation
        "div",
        "width_bucket",
        "string_agg",
        "bool_and",
        "bool_or",
        "every",
        "mode",
    }
)


def function_name(node: exp.Func) -> str:
    return node.name.lower() if isinstance(node, exp.Anonymous) else node.sql_name().lower()


def is_allowed(node: exp.Func) -> bool:
    if isinstance(node, exp.Anonymous):
        return node.name.lower() in ALLOWED_ANONYMOUS
    return type(node) in ALLOWED_CLASSES
