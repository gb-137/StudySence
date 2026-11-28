"""
utils/analytics.py  (Batch 2J)

Calculations for the Analytics page.

Plain Python only: no Streamlit and no database code in this file.
The page loads rows with the existing functions in database/queries.py
and hands them to the functions below.

Only data that really exists in the database is used:
    study_sessions     subject_id, started_at, duration_seconds
    study_plans        planned_date, status (planned, done, skipped)
    attendance_records subject_id, status (present, absent, cancelled)
    assignments        due_date, status (pending, in_progress, submitted),
                       priority (low, medium, high)
    subjects           name, color, target_attendance, weekly_goal_minutes,
                       is_archived

Not calculated, because the data does not exist: marks percentages
(there is no maximum-marks column) and on-time submission rates (there is
no submitted-date column).

The last section (Dashboard) also serves the dashboard on the home page:
today's classes, and keeping archived subjects out of "to do" figures.

Every function accepts empty lists and rows with missing values.
Days always mean days in the user's timezone.
"""

import re
from datetime import date, datetime, time, timedelta

from utils import helpers

RANGE_CHOICES = [7, 30, 90]
DEFAULT_COLOR = "#888888"
DEFAULT_TARGET = 75
UNKNOWN_SUBJECT = "(unknown subject)"
ATTENDANCE_STATUSES = ("present", "absent", "cancelled")
ASSIGNMENT_STATUSES = ("pending", "in_progress", "submitted")
PRIORITIES = ("low", "medium", "high")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def parse_day(value):
    """A date, a datetime or text like '2026-12-01' as a plain date, or None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def plural(number, word):
    """'1 assignment' or '3 assignments'."""
    return str(number) + " " + word + ("" if number == 1 else "s")


def percent_text(value):
    """'82.5%', or a dash when there is no value."""
    if value is None:
        return "–"
    return "{:.1f}%".format(value)


def percentage(present, absent):
    """Attendance %, or None if no class has been counted yet.
    Same rule as the Attendance page: present / (present + absent)."""
    held = present + absent
    if held == 0:
        return None
    return present * 100.0 / held


def date_range(days, today):
    """(first_day, last_day) for 'the last N days', counting today."""
    days = max(int(days), 1)
    return today - timedelta(days=days - 1), today


def list_days(first_day, last_day):
    """Every date from first_day to last_day, inclusive."""
    count = (last_day - first_day).days + 1
    return [first_day + timedelta(days=i) for i in range(max(count, 0))]


def unique_labels(names):
    """Make chart labels unique ('Maths', 'Maths (2)') so bars never merge."""
    seen = {}
    labels = []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        labels.append(name if seen[name] == 1 else name + " (" + str(seen[name]) + ")")
    return labels


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------

def _goal_minutes(value):
    """A weekly goal in minutes, or None when there is no usable goal."""
    if isinstance(value, bool):
        return None
    try:
        minutes = int(float(value))
    except (TypeError, ValueError):
        return None
    return minutes if minutes > 0 else None


def _target(value):
    """An attendance target from 0 to 100 (75 if missing)."""
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return DEFAULT_TARGET
    return min(max(number, 0), 100)


def subject_info(subjects):
    """
    {subject_id: {name, color, archived, target, goal_minutes}}.
    Archived subjects get '(archived)' in their name; their history still
    counts in the charts.
    """
    info = {}
    for subject in subjects:
        sid = str(subject.get("id"))
        name = subject.get("name") or "(no name)"
        archived = bool(subject.get("is_archived"))
        if archived:
            name += " (archived)"
        color = subject.get("color")
        if not (isinstance(color, str) and HEX_COLOR.match(color)):
            color = DEFAULT_COLOR
        info[sid] = {
            "name": name,
            "color": color,
            "archived": archived,
            "target": _target(subject.get("target_attendance")),
            "goal_minutes": _goal_minutes(subject.get("weekly_goal_minutes")),
        }
    return info


def subject_name(info, subject_id):
    return info.get(subject_id, {}).get("name", UNKNOWN_SUBJECT)


def subject_color(info, subject_id):
    return info.get(subject_id, {}).get("color", DEFAULT_COLOR)


# ---------------------------------------------------------------------------
# Study time
# ---------------------------------------------------------------------------

def session_seconds(row):
    """Seconds of a finished session. Running or invalid rows count as 0."""
    value = row.get("duration_seconds")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def session_day(row, tz_name):
    """The day (in the user's timezone) a session started, or None."""
    started = helpers.parse_db_datetime(row.get("started_at"))
    if started is None:
        return None
    return helpers.to_local(started, tz_name).date()


def _sessions_in_range(sessions, tz_name, first_day, last_day):
    """Yield (subject_id, day, seconds) for finished sessions in the range.
    A session counts fully on the day it started."""
    for row in sessions:
        seconds = session_seconds(row)
        if seconds <= 0:
            continue
        day = session_day(row, tz_name)
        if day is None or day < first_day or day > last_day:
            continue
        yield str(row.get("subject_id")), day, seconds


def study_per_day(sessions, tz_name, first_day, last_day):
    """{day: seconds} for EVERY day in the range (days without study = 0)."""
    totals = {day: 0 for day in list_days(first_day, last_day)}
    for _, day, seconds in _sessions_in_range(sessions, tz_name, first_day, last_day):
        totals[day] += seconds
    return totals


def study_per_subject(sessions, tz_name, first_day, last_day):
    """{subject_id: seconds} for subjects with study time in the range."""
    totals = {}
    for sid, _, seconds in _sessions_in_range(sessions, tz_name, first_day, last_day):
        totals[sid] = totals.get(sid, 0) + seconds
    return totals


def study_summary(per_day):
    """total seconds, average per day (all days counted), days studied."""
    days = len(per_day)
    total = sum(per_day.values())
    return {
        "total": total,
        "average": total // days if days else 0,
        "days_studied": sum(1 for seconds in per_day.values() if seconds > 0),
        "days": days,
    }


def goal_fraction(seconds, goal_minutes):
    """Progress from 0.0 to 1.0 towards a goal, or None if there is no goal."""
    goal = _goal_minutes(goal_minutes)
    if goal is None:
        return None
    return min(max(seconds, 0) / (goal * 60.0), 1.0)


# ---------------------------------------------------------------------------
# Study plans
# ---------------------------------------------------------------------------

def plan_summary(plans, first_day, today):
    """
    Counts for plans dated first_day to today, plus upcoming plans.
      done / skipped  plans with that status, dated in the period
      missed          still 'planned' although their date has passed
      upcoming        still 'planned', dated today or later
      rate            done / (done + skipped + missed), or None
    """
    done = skipped = missed = upcoming = 0
    for plan in plans:
        day = parse_day(plan.get("planned_date"))
        if day is None:
            continue
        status = plan.get("status")
        if status == "planned":
            if day >= today:
                upcoming += 1
            elif day >= first_day:
                missed += 1
        elif first_day <= day <= today:
            if status == "done":
                done += 1
            elif status == "skipped":
                skipped += 1
    counted = done + skipped + missed
    return {
        "done": done,
        "skipped": skipped,
        "missed": missed,
        "upcoming": upcoming,
        "rate": (done * 100.0 / counted) if counted else None,
    }


# ---------------------------------------------------------------------------
# Attendance
# ---------------------------------------------------------------------------

def attendance_summary(records):
    """{subject_id: {present, absent, cancelled, percent}} (all records)."""
    stats = {}
    for record in records:
        status = record.get("status")
        if status not in ATTENDANCE_STATUSES:
            continue
        item = stats.setdefault(
            str(record.get("subject_id")),
            {"present": 0, "absent": 0, "cancelled": 0},
        )
        item[status] += 1
    for item in stats.values():
        item["percent"] = percentage(item["present"], item["absent"])
    return stats


def attendance_overall(stats):
    """Attendance % over all subjects together, or None."""
    present = sum(item["present"] for item in stats.values())
    absent = sum(item["absent"] for item in stats.values())
    return percentage(present, absent)


def below_target(stats, info):
    """Names of active subjects whose attendance is under their target."""
    names = []
    for sid, item in stats.items():
        subject = info.get(sid)
        if subject is None or subject["archived"] or item["percent"] is None:
            continue
        if item["percent"] < subject["target"]:
            names.append(subject["name"])
    return sorted(names, key=str.lower)


# ---------------------------------------------------------------------------
# Assignments
# ---------------------------------------------------------------------------

def assignment_summary(assignments, today):
    """
    Counts by status, plus for assignments that are not submitted:
    overdue, due within 7 days (today and the next 6), and priority counts.
    """
    result = {
        "total": 0, "pending": 0, "in_progress": 0, "submitted": 0,
        "overdue": 0, "due_soon": 0,
        "open_by_priority": {"low": 0, "medium": 0, "high": 0},
    }
    last_day = today + timedelta(days=6)
    for assignment in assignments:
        status = assignment.get("status")
        if status not in ASSIGNMENT_STATUSES:
            continue
        result["total"] += 1
        result[status] += 1
        if status == "submitted":
            continue
        priority = assignment.get("priority")
        if priority in PRIORITIES:
            result["open_by_priority"][priority] += 1
        day = parse_day(assignment.get("due_date"))
        if day is None:
            continue
        if day < today:
            result["overdue"] += 1
        elif day <= last_day:
            result["due_soon"] += 1
    return result


def due_label(day, today):
    """'Due today', 'Due in 3 days', 'Overdue by 2 days' ..."""
    difference = (day - today).days
    if difference == 0:
        return "Due today"
    if difference == 1:
        return "Due tomorrow"
    if difference > 1:
        return "Due in " + str(difference) + " days"
    return "Overdue by " + plural(-difference, "day")


def next_assignments(assignments, today, limit=5):
    """
    The open (not submitted) assignments with a readable due date, the
    earliest first, as dictionaries: title, subject_id, day, label.
    """
    open_items = []
    for assignment in assignments:
        if assignment.get("status") not in ("pending", "in_progress"):
            continue
        day = parse_day(assignment.get("due_date"))
        if day is None:
            continue
        open_items.append((day, assignment))
    open_items.sort(key=lambda pair: pair[0])
    return [
        {
            "title": assignment.get("title") or "(no title)",
            "subject_id": str(assignment.get("subject_id")),
            "day": day,
            "label": due_label(day, today),
        }
        for day, assignment in open_items[:limit]
    ]


# ---------------------------------------------------------------------------
# Highlights (plain sentences; the page escapes them before showing)
# ---------------------------------------------------------------------------

def make_insights(week_seconds, weekly_goal_minutes, range_seconds, days,
                  low_attendance, overdue, missed_plans):
    """A short list of things worth noticing. Empty if nothing stands out."""
    lines = []
    goal = _goal_minutes(weekly_goal_minutes)
    if goal is not None:
        goal_seconds = goal * 60
        if week_seconds >= goal_seconds:
            lines.append("🎯 You have reached your weekly study goal.")
        else:
            lines.append(
                "🎯 " + helpers.format_duration(goal_seconds - week_seconds)
                + " left to reach your weekly study goal."
            )
    if range_seconds <= 0:
        lines.append("⏱️ No study time was logged in the last " + str(days) + " days.")
    if low_attendance:
        lines.append("⚠️ Attendance is below target in: " + ", ".join(low_attendance) + ".")
    if overdue:
        lines.append("⚠️ " + plural(overdue, "assignment") + " overdue.")
    if missed_plans:
        lines.append(
            "📌 " + plural(missed_plans, "study plan")
            + " passed without being marked done or skipped."
        )
    return lines


# ---------------------------------------------------------------------------
# Dashboard (home page)
# ---------------------------------------------------------------------------

def parse_clock(value):
    """A database time such as '09:00:00' as a time(9, 0), or None."""
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    try:
        parsed = time.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed.replace(second=0, microsecond=0, tzinfo=None)


def active_only(rows, info):
    """
    Keep only rows whose subject is active (not archived). Rows whose
    subject is not in `info` are dropped as well. Use this for "to do"
    figures; history totals keep archived subjects.
    """
    kept = []
    for row in rows:
        subject = info.get(str(row.get("subject_id")))
        if subject is not None and not subject["archived"]:
            kept.append(row)
    return kept


def attendance_on(records, day):
    """
    {subject_id: status} for one day. Attendance is one record per
    subject per date, so it covers every class of that subject that day.
    """
    result = {}
    for record in records:
        if parse_day(record.get("class_date")) != day:
            continue
        if record.get("status") in ATTENDANCE_STATUSES:
            result[str(record.get("subject_id"))] = record["status"]
    return result


def classes_on_day(entries, info, attendance_by_subject, weekday=None):
    """
    The day's timetable entries of ACTIVE subjects, earliest first, as
    dictionaries: subject_id, name, color, start, end, room, type,
    status, cancelled, marked.

    A class is 'cancelled' when that subject's attendance for the day is
    'cancelled'. 'marked' means present or absent. Entries of archived
    subjects are left out. If `weekday` (0 = Monday) is given, entries
    for other days are skipped too.
    """
    items = []
    for entry in entries:
        if weekday is not None and entry.get("day_of_week") != weekday:
            continue
        sid = str(entry.get("subject_id"))
        subject = info.get(sid)
        if subject is None or subject["archived"]:
            continue
        status = attendance_by_subject.get(sid)
        items.append({
            "subject_id": sid,
            "name": subject["name"],
            "color": subject["color"],
            "start": parse_clock(entry.get("start_time")),
            "end": parse_clock(entry.get("end_time")),
            "room": entry.get("room") or "",
            "type": entry.get("entry_type") or "class",
            "status": status,
            "cancelled": status == "cancelled",
            "marked": status in ("present", "absent"),
        })
    items.sort(
        key=lambda item: (
            item["start"] is None,
            item["start"] or time.min,
            item["name"].lower(),
        )
    )
    return items


def class_summary(classes):
    """
    scheduled  classes that are NOT cancelled (cancelled ones never count)
    cancelled  classes cancelled today
    subjects   subjects with at least one scheduled class
    marked     of those subjects, how many have present/absent marked
    """
    scheduled = [item for item in classes if not item["cancelled"]]
    subjects = {item["subject_id"] for item in scheduled}
    marked = {item["subject_id"] for item in scheduled if item["marked"]}
    return {
        "scheduled": len(scheduled),
        "cancelled": len(classes) - len(scheduled),
        "subjects": len(subjects),
        "marked": len(marked),
    }

