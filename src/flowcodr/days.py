"""How days and moments are called. English on every system, whatever its language is."""

from __future__ import annotations

from datetime import date, datetime, timedelta

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = (
    *("January", "February", "March", "April", "May", "June"),
    *("July", "August", "September", "October", "November", "December"),
)


def day_begins(day: date) -> float:
    return datetime(day.year, day.month, day.day).timestamp()


def day_name(day: date, today: date) -> str:
    """Today, yesterday, or the day of the week."""
    if day >= today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return DAYS[day.weekday()]


def day_date(day: date, today: date) -> str:
    """The date beside the name of the day, with everything the name leaves open."""
    text = f"{day.day} {MONTHS[day.month - 1]}"
    if day.year != today.year:
        text += f" {day.year}"
    return f"{DAYS[day.weekday()]}, {text}" if (today - day).days < 2 else text


def full_date(day: date) -> str:
    return f"{DAYS[day.weekday()]}, {day.day} {MONTHS[day.month - 1]} {day.year}"


def ago(moment: float, now: float | None = None) -> str:
    """How long ago, and the date for everything older than a week."""
    present = datetime.now() if now is None else datetime.fromtimestamp(now)
    then = datetime.fromtimestamp(moment)
    seconds = (present - then).total_seconds()
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if then.date() == present.date() or seconds < 6 * 3600:
        return f"{int(seconds // 3600)} h ago"
    days = (present.date() - then.date()).days
    if days < 8:
        return "yesterday" if days == 1 else f"{days} days ago"
    return f"{then:%Y-%m-%d}"


def exact(moment: float) -> str:
    return f"{datetime.fromtimestamp(moment):%Y-%m-%d %H:%M}"
