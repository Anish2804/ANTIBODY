"""Deadline calculators. ``deadline_v1`` is kept because recorded incidents replay against it."""

from __future__ import annotations

import math
from datetime import date, timedelta


def _add_months(start: date, months: int) -> date:
    index = start.year * 12 + start.month - 1 + months
    year, month = divmod(index, 12)
    following = date(year + (month == 11), (month + 1) % 12 + 1, 1)
    last_day = (following - timedelta(days=1)).day
    return date(year, month + 1, min(start.day, last_day))


def _add_business_days(start: date, days: int) -> date:
    current = start
    while days:
        current += timedelta(days=1)
        days -= current.weekday() < 5
    return current


def deadline_v2(start: date, value: int, unit: str) -> date:
    """Last day on which the action is allowed. Hours round up to whole days."""
    if value <= 0 or value > 3650:
        raise ValueError(f"value out of range: {value}")
    match unit:
        case "calendar_days":
            return start + timedelta(days=value)
        case "business_days":
            return _add_business_days(start, value)
        case "hours":
            return start + timedelta(days=math.ceil(value / 24))
        case "weeks":
            return start + timedelta(weeks=value)
        case "months":
            return _add_months(start, value)
        case _:
            raise ValueError(f"unknown unit {unit!r}")


def deadline_v1(start: date, value: int, unit: str) -> date:
    """Known defect: counts weekends as business days."""
    return deadline_v2(start, value, "calendar_days" if unit == "business_days" else unit)


TOOLS = {"deadline_v1": deadline_v1, "deadline_v2": deadline_v2}
