"""
Date, time and duration helpers for StudySense.

Plain Python only: no Streamlit and no database code in this file.

Key idea: the database stores moments in time as UTC. We show them in
the user's timezone (Asia/Kolkata by default). "Today" and "this week"
therefore always mean today and this week IN THAT TIMEZONE.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil import parser as date_parser

DEFAULT_TIMEZONE = "Asia/Kolkata"

WEEKDAY_NAMES = [
    "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday",
]


# ---------------------------------------------------------------------
# Timezones
# ---------------------------------------------------------------------
def get_zone(tz_name=None):
    """
    Return a ZoneInfo object for a timezone name.
    A missing or invalid name falls back to Asia/Kolkata.
    """
    try:
        return ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def now_in_zone(tz_name=None):
    """Return the current date and time, as a timezone-aware datetime."""
    return datetime.now(get_zone(tz_name))


def today_in_zone(tz_name=None):
    """Return today's date in the given timezone."""
    return now_in_zone(tz_name).date()


# ---------------------------------------------------------------------
# Start of day / week
# ---------------------------------------------------------------------
def start_of_day(day, tz_name=None):
    """Return midnight at the start of `day` (a date), with timezone."""
    return datetime.combine(day, time.min, tzinfo=get_zone(tz_name))


def start_of_week(day):
    """Return the Monday of the week that contains `day` (a date)."""
    return day - timedelta(days=day.weekday())


def today_start(tz_name=None):
    """Return midnight today as a timezone-aware datetime."""
    return start_of_day(today_in_zone(tz_name), tz_name)


def week_start(tz_name=None):
    """Return midnight on this week's Monday as a timezone-aware datetime."""
    return start_of_day(start_of_week(today_in_zone(tz_name)), tz_name)


# ---------------------------------------------------------------------
# Converting between UTC and local time
# ---------------------------------------------------------------------
def to_utc(value):
    """Convert a timezone-aware datetime to UTC."""
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("A timezone-aware datetime is required.")
    return value.astimezone(timezone.utc)


def parse_db_datetime(text):
    """
    Turn a date-time string from the database into an aware datetime.
    Returns None if the text is empty or cannot be read.
    """
    if not text:
        return None
    try:
        value = date_parser.isoparse(str(text))
    except (ValueError, TypeError, OverflowError):
        return None
    if value.tzinfo is None:
        # The database always sends a timezone, but be safe.
        value = value.replace(tzinfo=timezone.utc)
    return value


def to_local(value, tz_name=None):
    """Convert an aware datetime to the user's timezone."""
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("A timezone-aware datetime is required.")
    return value.astimezone(get_zone(tz_name))


# ---------------------------------------------------------------------
# Durations
# ---------------------------------------------------------------------
def seconds_between(start, end):
    """
    Whole seconds from `start` to `end` (both aware datetimes).
    Never negative: if end is earlier than start, the answer is 0.
    """
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        raise ValueError("Both values must be datetimes.")
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Both datetimes must include a timezone.")
    seconds = int((end - start).total_seconds())
    return max(seconds, 0)


def format_duration(seconds):
    """
    Turn seconds into short text such as "2h 5m", "45m" or "<1m".
    Missing, invalid or negative values safely become "0m".
    """
    if seconds is None or isinstance(seconds, bool):
        return "0m"
    try:
        seconds = int(seconds)
    except (ValueError, TypeError, OverflowError):
        return "0m"
    if seconds <= 0:
        return "0m"
    if seconds < 60:
        return "<1m"

    total_minutes = seconds // 60
    hours, minutes = divmod(total_minutes, 60)
    if hours == 0:
        return f"{minutes}m"
    if minutes == 0:
        return f"{hours}h"
    return f"{hours}h {minutes}m"


def format_clock(seconds):
    """Turn seconds into a running-clock style text such as 01:05:09."""
    try:
        seconds = max(int(seconds), 0)
    except (ValueError, TypeError, OverflowError):
        seconds = 0
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def sum_durations(rows):
    """
    Add up the duration_seconds of finished session rows (dictionaries).
    Running sessions (no duration yet) are skipped.
    """
    total = 0
    for row in rows:
        value = row.get("duration_seconds")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            total += value
    return total


# ---------------------------------------------------------------------
# Showing dates and times
# ---------------------------------------------------------------------
def weekday_name(number):
    """Return the weekday name for 0 = Monday ... 6 = Sunday."""
    if isinstance(number, int) and 0 <= number <= 6:
        return WEEKDAY_NAMES[number]
    return "Unknown"


def format_date(day):
    """Return text such as 'Friday, 27 November 2026'."""
    return f"{day.strftime('%A')}, {day.day} {day.strftime('%B %Y')}"


def format_time(value):
    """Return a time (or datetime) as 12-hour text such as '9:30 AM'."""
    hour = value.hour
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{value.minute:02d} {suffix}"
