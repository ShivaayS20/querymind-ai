"""Coverage and period completeness (spec 6.4).

A month is complete only if:
  - its last day is on or before coverage_end; and
  - its valid order count is >= ratio x the median of the previous 3 months' counts.
The first 3 months have no 3 previous months, so they are compared with the median of the
3 months after them (months 4-6). With no reference months at all, only the first rule
applies.
"""

import calendar
from datetime import date
from statistics import median


def last_day(month: date) -> date:
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


def complete_months(
    monthly_valid_orders: list[tuple[date, int]], coverage_end: date, min_ratio: float
) -> list[date]:
    """`monthly_valid_orders` holds every month from the first to the last, in order,
    including months with zero orders."""
    counts = [count for _, count in monthly_valid_orders]
    result = []
    for i, (month, count) in enumerate(monthly_valid_orders):
        if last_day(month) > coverage_end:
            continue
        reference = counts[i - 3 : i] if i >= 3 else counts[3:6]
        if reference and count < min_ratio * median(reference):
            continue
        result.append(month)
    return result
