"""
pages/7_Analytics.py  (Batch 2J)

Analytics page: study time, study plans, attendance and assignments at a
glance, with a few highlights.

Database access goes only through the existing functions in
database/queries.py:
    get_or_create_user_settings, list_subjects, list_sessions, list_plans,
    list_attendance, list_assignments

Nothing is written to the database. No user_id is ever sent: Row Level
Security means each user only sees their own rows.

All calculations are in utils/analytics.py. "Today" and every day are in
the user's timezone (Asia/Kolkata unless the settings say otherwise).

Archived subjects: study time, study plans and attendance keep their
history (archived subjects are included). The Assignments section is a
"to do" list, so it counts active subjects only, the same rule as the
Dashboard (utils.analytics.active_only).

Not shown, because the data does not exist: marks percentages (there is no
maximum-marks column) and on-time submission rates (there is no
submitted-date column).
"""

import html

import plotly.graph_objects as go
import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import analytics, auth, helpers, ui

ACCENT = "#4F46E5"
GOOD = "#16A34A"
BAD = "#DC2626"
CHART_CONFIG = {"displayModeBar": False}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def attempt(func, *args, **kwargs):
    """
    Run a database function safely.
    Returns (True, result) or (False, error_message).
    If the login has gone, the user is logged out and the page restarts.
    """
    try:
        return True, func(*args, **kwargs)
    except NotLoggedInError:
        auth.logout()
        st.rerun()
    except (DatabaseError, ValueError) as error:
        return False, str(error)


def load_list(func, what, **kwargs):
    """Rows from the database as a list. On a problem, show it and use []."""
    ok, result = attempt(func, **kwargs)
    if not ok:
        st.error("Could not load " + what + ": " + result)
        return []
    return result if isinstance(result, list) else []


def load_settings():
    """(timezone name, weekly goal in minutes or None) from the settings."""
    ok, settings = attempt(queries.get_or_create_user_settings)
    if not ok or not settings:
        return helpers.DEFAULT_TIMEZONE, None
    tz_name = settings.get("timezone") or helpers.DEFAULT_TIMEZONE
    return tz_name, settings.get("weekly_goal_minutes")


def show_lines(lines, small=False):
    """Show plain text lines. Text is escaped because it can hold user data."""
    css = "ss-card-caption" if small else ""
    for line in lines:
        st.markdown(
            '<div class="' + css + '" style="margin:0.2rem 0;">'
            + html.escape(line) + "</div>",
            unsafe_allow_html=True,
        )


def style_figure(fig, height):
    """Compact, phone-friendly look: no toolbar, no zoom, no legend."""
    fig.update_layout(
        height=height,
        margin=dict(l=4, r=8, t=8, b=4),
        showlegend=False,
        bargap=0.3,
    )
    fig.update_xaxes(fixedrange=True)
    fig.update_yaxes(fixedrange=True)


def show_chart(fig):
    """Draw a chart across the full width of the screen."""
    st.plotly_chart(fig, use_container_width=True, config=CHART_CONFIG)


def bar_height(count):
    """Height in pixels for a horizontal bar chart with `count` bars."""
    return min(max(70 + 38 * count, 180), 520)


# ---------------------------------------------------------------------------
# Highlights
# ---------------------------------------------------------------------------

def render_highlights(lines):
    ui.section_title("Highlights")
    if lines:
        show_lines(lines)
    else:
        st.caption("Nothing needs attention right now.")


# ---------------------------------------------------------------------------
# Study time
# ---------------------------------------------------------------------------

def render_goal_bar(label, seconds, goal_minutes):
    """One line of text and a progress bar towards a weekly goal."""
    fraction = analytics.goal_fraction(seconds, goal_minutes)
    if fraction is None:
        return
    goal_text = helpers.format_duration(int(float(goal_minutes)) * 60)
    show_lines([label + ": " + helpers.format_duration(seconds) + " of " + goal_text])
    st.progress(fraction)


def render_daily_chart(per_day, days):
    """Bars with the minutes studied on each day."""
    day_list = list(per_day.keys())
    minutes = [round(per_day[day] / 60.0, 1) for day in day_list]
    texts = [helpers.format_duration(per_day[day]) for day in day_list]
    fig = go.Figure(
        go.Bar(
            x=day_list,
            y=minutes,
            customdata=texts,
            marker_color=ACCENT,
            hovertemplate="%{x|%a %d %b}<br>%{customdata}<extra></extra>",
        )
    )
    style_figure(fig, 260)
    fig.update_xaxes(tickformat="%d %b", nticks=7)
    st.caption("Minutes studied per day")
    show_chart(fig)


def render_subject_chart(by_subject, info):
    """Horizontal bars: study time for each subject in the period."""
    rows = sorted(by_subject.items(), key=lambda pair: pair[1], reverse=True)
    names = [analytics.subject_name(info, sid) for sid, _ in rows]
    labels = analytics.unique_labels(names)
    colors = [analytics.subject_color(info, sid) for sid, _ in rows]
    texts = [helpers.format_duration(seconds) for _, seconds in rows]
    fig = go.Figure(
        go.Bar(
            x=[round(seconds / 60.0, 1) for _, seconds in rows],
            y=labels,
            orientation="h",
            marker_color=colors,
            text=texts,
            textposition="auto",
            hovertemplate="%{y}<br>%{text}<extra></extra>",
        )
    )
    style_figure(fig, bar_height(len(rows)))
    fig.update_yaxes(autorange="reversed", automargin=True)
    st.caption("Time per subject")
    show_chart(fig)


def render_study(per_day, by_subject_range, by_subject_week, info,
                 weekly_goal, days):
    ui.section_title("Study time")
    summary = analytics.study_summary(per_day)
    week_total = sum(by_subject_week.values())

    ui.metric_row(
        [
            ("Total", helpers.format_duration(summary["total"]),
             "Last " + str(days) + " days"),
            ("Daily average", helpers.format_duration(summary["average"]),
             "Over all " + str(days) + " days"),
            ("Days studied", str(summary["days_studied"]) + " of " + str(days),
             "Days with a finished session"),
        ]
    )

    # Weekly goals use this week (Monday until today), whatever the period.
    render_goal_bar("This week", week_total, weekly_goal)
    for sid, subject in info.items():
        if subject["archived"] or subject["goal_minutes"] is None:
            continue
        render_goal_bar(
            subject["name"], by_subject_week.get(sid, 0), subject["goal_minutes"]
        )

    if summary["total"] <= 0:
        ui.empty_state(
            "No finished study sessions in this period. Use the Study Timer "
            "to log your studying.",
            icon="⏱️",
        )
        return
    render_daily_chart(per_day, days)
    render_subject_chart(by_subject_range, info)


# ---------------------------------------------------------------------------
# Study plans
# ---------------------------------------------------------------------------

def render_plans(plans_summary, days):
    ui.section_title("Study plans")
    shown = (
        plans_summary["done"] + plans_summary["skipped"]
        + plans_summary["missed"] + plans_summary["upcoming"]
    )
    if shown == 0:
        ui.empty_state("No study plans in this period.", icon="🎯")
        return
    ui.metric_row(
        [
            ("Done", str(plans_summary["done"]), "Last " + str(days) + " days"),
            ("Skipped", str(plans_summary["skipped"]), "Marked as skipped"),
            ("Not marked", str(plans_summary["missed"]),
             "Date passed, still planned"),
        ]
    )
    ui.metric_row(
        [
            ("Completion rate", analytics.percent_text(plans_summary["rate"]),
             "Done out of done, skipped and not marked"),
            ("Upcoming", str(plans_summary["upcoming"]),
             "Planned for today or later"),
        ]
    )


# ---------------------------------------------------------------------------
# Attendance
# ---------------------------------------------------------------------------

def render_attendance_chart(stats, info):
    """Bars with each subject's attendance %, and a marker for its target."""
    rows = []
    for sid, item in stats.items():
        if item["percent"] is None:
            continue
        target = info.get(sid, {}).get("target", analytics.DEFAULT_TARGET)
        rows.append((analytics.subject_name(info, sid), item["percent"], target))
    if not rows:
        return
    rows.sort(key=lambda row: row[0].lower())
    labels = analytics.unique_labels([row[0] for row in rows])
    percents = [round(row[1], 1) for row in rows]
    targets = [row[2] for row in rows]
    colors = [GOOD if row[1] >= row[2] else BAD for row in rows]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=percents,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=["{:.0f}%".format(value) for value in percents],
            textposition="auto",
            hovertemplate="%{y}<br>%{x:.1f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=targets,
            y=labels,
            mode="markers",
            marker=dict(symbol="diamond", size=10, color="#111827"),
            hovertemplate="Target %{x}%<extra></extra>",
        )
    )
    style_figure(fig, bar_height(len(rows)))
    fig.update_xaxes(range=[0, 105])
    fig.update_yaxes(autorange="reversed", automargin=True)
    st.caption("Attendance %. The dark diamond is each subject's target.")
    show_chart(fig)


def plural_records(number):
    return analytics.plural(number, "held record")


def render_attendance(stats, info):
    ui.section_title("Attendance")
    if not stats:
        ui.empty_state("No attendance marked yet.", icon="✅")
        return
    low = analytics.below_target(stats, info)
    records = sum(
        item["present"] + item["absent"] + item["cancelled"]
        for item in stats.values()
    )
    ui.metric_row(
        [
            ("Overall", analytics.percent_text(analytics.attendance_overall(stats)),
             "All subjects together"),
            ("Below target", str(len(low)), "Active subjects"),
            ("Records", str(records), "Every record, all time"),
        ]
    )
    # Attendance 2.0: each record is one class. Cancelled classes are not
    # held; extra classes are held classes like any other.
    totals = analytics.attendance_breakdown(stats)
    ui.metric_row(
        [
            ("Held classes", str(totals["held"]), "Present and absent"),
            ("Extra classes", str(totals["extra_held"]), "Held, counted above"),
            ("Cancelled classes", str(totals["cancelled"]), "Not counted as held"),
        ]
    )
    if totals["untimed_held"]:
        show_lines(
            [
                plural_records(totals["untimed_held"])
                + " without class times (older records). Each counts as one class."
            ],
            small=True,
        )
    render_attendance_chart(stats, info)
    waiting = [
        analytics.subject_name(info, sid)
        for sid, item in stats.items() if item["percent"] is None
    ]
    if waiting:
        show_lines(
            ["No counted classes yet (only cancelled): " + ", ".join(sorted(waiting)) + "."],
            small=True,
        )


# ---------------------------------------------------------------------------
# Assignments
# ---------------------------------------------------------------------------

def render_assignments(summary, upcoming, info):
    ui.section_title("Assignments")
    if summary["total"] == 0:
        ui.empty_state("No assignments for your active subjects.", icon="📝")
        return
    st.caption("Active subjects only. Archived subjects are not counted.")
    ui.metric_row(
        [
            ("Overdue", str(summary["overdue"]), "Not submitted, past due"),
            ("Due in 7 days", str(summary["due_soon"]), "Today and the next 6 days"),
            ("Submitted", str(summary["submitted"]), "Completed"),
        ]
    )
    ui.metric_row(
        [
            ("Pending", str(summary["pending"]), "Not started"),
            ("In progress", str(summary["in_progress"]), "Being worked on"),
        ]
    )
    by_priority = summary["open_by_priority"]
    show_lines(
        [
            "Open by priority: High " + str(by_priority["high"])
            + " · Medium " + str(by_priority["medium"])
            + " · Low " + str(by_priority["low"])
        ],
        small=True,
    )
    if upcoming:
        st.caption("Next to hand in")
        show_lines(
            [
                item["title"] + " · " + analytics.subject_name(info, item["subject_id"])
                + " · " + item["label"]
                for item in upcoming
            ]
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Analytics", icon="📊")

    ui.page_header(
        "Analytics",
        "How your study time, plans, attendance and assignments are going.",
    )

    tz_name, weekly_goal = load_settings()
    today = helpers.today_in_zone(tz_name)

    days = st.radio(
        "Period",
        analytics.RANGE_CHOICES,
        index=1,
        horizontal=True,
        format_func=lambda number: "Last " + str(number) + " days",
        key="ana_period",
    )
    first_day, last_day = analytics.date_range(days, today)
    week_first = helpers.start_of_week(today)

    # All subjects, archived too, so old data still shows a subject name.
    subjects = load_list(queries.list_subjects, "subjects", include_archived=True)
    if not subjects:
        ui.empty_state(
            "Add a subject first. Analytics appear once you have subjects "
            "and some activity.",
            icon="📚",
        )
        st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
        return
    info = analytics.subject_info(subjects)

    # Sessions from the earlier of "period start" and "this Monday".
    fetch_from = helpers.start_of_day(min(first_day, week_first), tz_name)
    sessions = load_list(
        queries.list_sessions, "study sessions", started_from=fetch_from
    )
    plans = load_list(queries.list_plans, "study plans", date_from=first_day)
    records = load_list(queries.list_attendance, "attendance records")
    assignments = load_list(queries.list_assignments, "assignments")

    per_day = analytics.study_per_day(sessions, tz_name, first_day, last_day)
    by_subject_range = analytics.study_per_subject(
        sessions, tz_name, first_day, last_day
    )
    by_subject_week = analytics.study_per_subject(
        sessions, tz_name, week_first, today
    )
    plans_summary = analytics.plan_summary(plans, first_day, today)
    stats = analytics.attendance_summary(records)
    # Assignments are "to do" items: only active subjects' work counts
    # (the Dashboard uses the same rule). Study and attendance keep history.
    active_assignments = analytics.active_only(assignments, info)
    assignment_stats = analytics.assignment_summary(active_assignments, today)

    highlights = analytics.make_insights(
        week_seconds=sum(by_subject_week.values()),
        weekly_goal_minutes=weekly_goal,
        range_seconds=sum(per_day.values()),
        days=days,
        low_attendance=analytics.below_target(stats, info),
        overdue=assignment_stats["overdue"],
        missed_plans=plans_summary["missed"],
    )

    render_highlights(highlights)
    render_study(
        per_day, by_subject_range, by_subject_week, info, weekly_goal, days
    )
    render_plans(plans_summary, days)
    render_attendance(stats, info)
    render_assignments(
        assignment_stats,
        analytics.next_assignments(active_assignments, today),
        info,
    )


main()

