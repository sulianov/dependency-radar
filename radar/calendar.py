"""Business-day arithmetic. Every duration the radar reports is in business days."""
from __future__ import annotations

from datetime import date, timedelta

DAY = timedelta(days=1)


def is_bday(d: date) -> bool:
    return d.weekday() < 5


def roll_forward(d: date) -> date:
    """d if it is a business day, else the next one."""
    while not is_bday(d):
        d += DAY
    return d


def add_bdays(d: date, n: int) -> date:
    """n business days after business day d (n >= 0)."""
    d = roll_forward(d)
    while n > 0:
        d += DAY
        if is_bday(d):
            n -= 1
    return d


def next_bday(d: date) -> date:
    return add_bdays(d + DAY, 0)


def span(start: date, end: date) -> int:
    """Business days from start to end, inclusive (a story's duration)."""
    return sum(1 for n in range((end - start).days + 1) if is_bday(start + DAY * n))


def full_between(a: date, b: date) -> int:
    """Business days strictly after a and strictly before b. Quiet time:
    updated Friday, checked Monday morning = 0."""
    return sum(1 for n in range(1, (b - a).days) if is_bday(a + DAY * n))


def until(today: date, need: date) -> int:
    """Business days left before `need`, counting today; negative once it has passed.
    Mon Feb 1 -> Mon Feb 15 = 10."""
    if need >= today:
        return sum(1 for n in range((need - today).days) if is_bday(today + DAY * n))
    return -sum(1 for n in range((today - need).days) if is_bday(need + DAY * n))


def slack(end: date, target: date) -> int:
    """Business days between a forecast end and a target; negative when end is later."""
    if target >= end:
        return sum(1 for n in range(1, (target - end).days + 1) if is_bday(end + DAY * n))
    return -sum(1 for n in range(1, (end - target).days + 1) if is_bday(target + DAY * n))


def fmt(d: date | None) -> str:
    return f"{d:%b} {d.day}" if d else "no date"
