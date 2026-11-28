"""
app.py  (Batch 2C)

Main entry point of StudySense.

- Logged out: shows a Log in tab and a Create account tab.
- Logged in: shows the dashboard (today's study time, classes, attendance
  and assignments, read through database/queries.py).

All login logic lives in utils/auth.py and all styling and navigation lives
in utils/ui.py. This file only decides which screen to show.

Run locally with:  streamlit run app.py
"""

import html

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import analytics, auth, helpers, ui

# Key used to carry a one-time success message across st.rerun().
FLASH_KEY = "app_flash"


# ---------------------------------------------------------------------------
# Logged-out screen
# ---------------------------------------------------------------------------

def show_login_screen(session_expired):
    """Login and registration forms for visitors who are not logged in."""
    ui.page_header(
        "🎓 StudySense",
        "Your study planner and analytics, on any device.",
    )

    # Tell the user if they were logged out because the session ended.
    notice = auth.get_notice()
    if session_expired:
        st.warning("Your session has expired. Please log in again.")
    elif notice:
        st.warning(notice)

    login_tab, register_tab = st.tabs(["Log in", "Create account"])

    with login_tab:
        with st.form("login_form"):
            login_email = st.text_input(
                "Email", placeholder="you@example.com", key="login_email"
            )
            login_password = st.text_input(
                "Password", type="password", key="login_password"
            )
            login_clicked = st.form_submit_button("Log in", type="primary")

        if login_clicked:
            ok, message = auth.login(login_email, login_password)
            if ok:
                st.session_state[FLASH_KEY] = message
                st.rerun()
            else:
                st.error(message)

    with register_tab:
        with st.form("register_form"):
            reg_email = st.text_input(
                "Email", placeholder="you@example.com", key="reg_email"
            )
            reg_password = st.text_input(
                "Password (at least "
                + str(auth.MIN_PASSWORD_LENGTH)
                + " characters)",
                type="password",
                key="reg_password",
            )
            reg_confirm = st.text_input(
                "Confirm password", type="password", key="reg_confirm"
            )
            reg_clicked = st.form_submit_button("Create account", type="primary")

        if reg_clicked:
            ok, message = auth.register(reg_email, reg_password, reg_confirm)
            if not ok:
                st.error(message)
            elif auth.is_logged_in():
                # Email confirmation is off: the user is already logged in.
                st.session_state[FLASH_KEY] = message
                st.rerun()
            else:
                # Email confirmation is on: ask the user to confirm, then log in.
                st.success(message)


# ---------------------------------------------------------------------------
# Logged-in screen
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


def load_settings():
    """(timezone name, weekly goal in minutes or None) from the settings."""
    ok, settings = attempt(queries.get_or_create_user_settings)
    if not ok or not settings:
        return helpers.DEFAULT_TIMEZONE, None
    tz_name = settings.get("timezone") or helpers.DEFAULT_TIMEZONE
    return tz_name, settings.get("weekly_goal_minutes")


def _dot(color):
    """A small coloured circle as HTML (the colour was checked already)."""
    return (
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
    )


# ----- the four cards: each returns (label, value, caption) -----

UNAVAILABLE = "Could not load"


def study_card(sessions, tz_name, today, weekly_goal):
    """Study time today and this week. Archived subjects' time counts."""
    label = "Study time today"
    if sessions is None:
        return label, "–", UNAVAILABLE
    week_first = helpers.start_of_week(today)
    today_seconds = analytics.study_per_day(sessions, tz_name, today, today)[today]
    week_seconds = sum(
        analytics.study_per_subject(sessions, tz_name, week_first, today).values()
    )
    caption = "This week: " + helpers.format_duration(week_seconds)
    fraction = analytics.goal_fraction(week_seconds, weekly_goal)
    if fraction is not None:
        caption += " (" + str(int(fraction * 100)) + "% of goal)"
    return label, helpers.format_duration(today_seconds), caption


def classes_card(summary):
    """Classes today. Cancelled classes are not counted as scheduled."""
    label = "Classes today"
    if summary is None:
        return label, "–", UNAVAILABLE
    if summary["scheduled"] == 0 and summary["cancelled"] == 0:
        return label, "0", "No classes scheduled"
    parts = []
    if summary["scheduled"]:
        parts.append(
            "Attendance marked for " + str(summary["marked"]) + " of "
            + analytics.plural(summary["subjects"], "subject")
        )
    if summary["cancelled"]:
        parts.append(str(summary["cancelled"]) + " cancelled")
    return label, str(summary["scheduled"]), " · ".join(parts)


def attendance_card(records, info):
    """Overall attendance (all dates, archived history included)."""
    label = "Attendance"
    if records is None:
        return label, "–", UNAVAILABLE
    stats = analytics.attendance_summary(records)
    overall = analytics.attendance_overall(stats)
    if overall is None:
        return label, "–", "No classes counted yet"
    below = analytics.below_target(stats, info) if info is not None else []
    if below:
        caption = analytics.plural(len(below), "subject") + " below target"
    else:
        caption = "All active subjects on target"
    return label, analytics.percent_text(overall), caption


def assignments_card(summary):
    """Assignments due in the next 7 days (active subjects only)."""
    label = "Assignments due"
    if summary is None:
        return label, "–", UNAVAILABLE
    if summary["overdue"]:
        caption = str(summary["overdue"]) + " overdue"
    else:
        caption = "None overdue"
    return label, str(summary["due_soon"]), caption


# ----- extra sections -----

def render_running_timer(running, info, tz_name):
    """A line about the timer that is running right now."""
    started = helpers.parse_db_datetime(running.get("started_at"))
    if started is None:
        return
    sid = str(running.get("subject_id"))
    name = html.escape(
        info[sid]["name"] if info and sid in info else "(unknown subject)"
    )
    elapsed = helpers.seconds_between(started, helpers.now_in_zone(tz_name))
    local_start = helpers.to_local(started, tz_name)
    st.markdown(
        '<div class="ss-card">'
        '<div class="ss-card-label">⏱️ Timer running</div>'
        '<div style="font-weight:600;">' + name + "</div>"
        '<div class="ss-card-caption">Started at '
        + html.escape(helpers.format_time(local_start)) + " · "
        + html.escape(helpers.format_duration(elapsed)) + " so far</div></div>",
        unsafe_allow_html=True,
    )
    st.page_link("pages/3_Study_Timer.py", label="Open Study Timer", icon="⏱️")


STATUS_BADGES = {
    "present": "✅ Present",
    "absent": "❌ Absent",
    "cancelled": "🚫 Cancelled",
}


def render_class_list(classes):
    """Today's classes in time order (cancelled ones are marked; extra and
    moved classes are included and labelled)."""
    ui.section_title("Today's classes")
    if not classes:
        ui.empty_state("No classes today.", icon="🎉")
        return
    for item in classes:
        if item["start"] is not None and item["end"] is not None:
            when = helpers.format_time(item["start"]) + " – " + helpers.format_time(item["end"])
        else:
            when = "Time not set"
        lines = [when]
        if item.get("additional") and item.get("record") is not None:
            # An extra, moved or unscheduled class: say which kind it is.
            lines.append(
                queries.describe_attendance_record(item["record"])["class_label"]
            )
        if item["room"]:
            lines.append("Room: " + str(item["room"]))
        if item["status"] in STATUS_BADGES:
            lines.append(STATUS_BADGES[item["status"]])
        details = "".join(
            '<div class="ss-card-caption">' + html.escape(line) + "</div>"
            for line in lines
        )
        st.markdown(
            '<div class="ss-card">'
            '<div style="display:flex;align-items:center;gap:0.6rem;">'
            + _dot(item["color"])
            + '<span style="font-weight:600;">' + html.escape(item["name"])
            + "</span></div>" + details + "</div>",
            unsafe_allow_html=True,
        )


def render_next_assignments(upcoming, info):
    """The next few open assignments of active subjects."""
    ui.section_title("Next assignments")
    if not upcoming:
        ui.empty_state("No open assignments.", icon="🎉")
        return
    for item in upcoming:
        subject = info.get(item["subject_id"], {})
        st.markdown(
            '<div class="ss-card">'
            '<div style="display:flex;align-items:center;gap:0.6rem;">'
            + _dot(subject.get("color", analytics.DEFAULT_COLOR))
            + '<span style="font-weight:600;">' + html.escape(item["title"])
            + "</span></div>"
            '<div class="ss-card-caption">'
            + html.escape(subject.get("name", analytics.UNKNOWN_SUBJECT))
            + " · " + html.escape(item["label"]) + "</div></div>",
            unsafe_allow_html=True,
        )


def render_getting_started():
    """Shown to a brand-new user with no subjects yet."""
    ui.section_title("Getting started")
    ui.empty_state(
        "Add your subjects first. Then add your timetable, start the study "
        "timer, and your day will show up here.",
        icon="📚",
    )
    st.page_link("pages/1_Subjects.py", label="Add subjects", icon="📚")
    st.page_link("pages/2_Timetable.py", label="Set up your timetable", icon="🗓️")
    st.page_link("pages/3_Study_Timer.py", label="Start the study timer", icon="⏱️")


# ----- the dashboard -----

def show_dashboard():
    """Welcome heading and today's figures, all read through queries.py."""
    # Re-verifies the session now and then. If it has expired, this shows a
    # message with a login link and stops the page here.
    auth.require_login()

    ui.page_header("Welcome back 👋", "Signed in as " + auth.get_user_email())

    flash = st.session_state.pop(FLASH_KEY, None)
    if flash:
        st.success(flash)

    tz_name, weekly_goal = load_settings()
    today = helpers.today_in_zone(tz_name)

    problems = []

    def fetch(func, what, **kwargs):
        """The rows, or None (and a note for the user) if loading failed."""
        ok, result = attempt(func, **kwargs)
        if not ok:
            problems.append("Could not load " + what + ": " + result)
            return None
        return result if isinstance(result, list) else []

    # Archived subjects are loaded too: their history counts in totals,
    # and the names are needed for old records. A new user has none, so
    # nothing else is loaded for them.
    subjects = fetch(queries.list_subjects, "subjects", include_archived=True)
    if subjects is not None and not subjects:
        render_getting_started()
        return
    info = analytics.subject_info(subjects) if subjects is not None else None

    sessions = fetch(
        queries.list_sessions, "study sessions",
        started_from=helpers.start_of_day(helpers.start_of_week(today), tz_name),
    )
    entries = fetch(
        queries.list_timetable_entries, "the timetable",
        day_of_week=today.weekday(),
    )
    records = fetch(queries.list_attendance, "attendance records")
    assignments = fetch(queries.list_assignments, "assignments")
    ok, running = attempt(queries.get_running_session)
    if not ok:
        problems.append("Could not check the timer: " + running)
        running = None

    for problem in problems:
        st.error(problem)

    # Today's classes: active subjects only; cancelled ones do not count.
    classes = None
    class_info = None
    if entries is not None and info is not None:
        # Attendance 2.0: every class gets its own status from today's
        # records (extra and moved classes are added to the list).
        classes = analytics.classes_on_day(
            entries, info, {}, weekday=today.weekday(),
            day_records=analytics.attendance_records_on(records or [], today),
        )
        class_info = analytics.class_summary(classes)

    # Assignments: only active subjects' work is "to do".
    active_assignments = None
    assignment_info = None
    if assignments is not None and info is not None:
        active_assignments = analytics.active_only(assignments, info)
        assignment_info = analytics.assignment_summary(active_assignments, today)

    if running:
        render_running_timer(running, info, tz_name)

    ui.section_title("Today at a glance")
    ui.metric_row([
        study_card(sessions, tz_name, today, weekly_goal),
        classes_card(class_info),
    ])
    ui.metric_row([
        attendance_card(records, info),
        assignments_card(assignment_info),
    ])
    if records is None and entries is not None:
        st.caption(
            "Attendance could not be loaded, so cancelled classes may be "
            "counted as scheduled."
        )

    if classes is not None:
        render_class_list(classes)
    if active_assignments is not None:
        render_next_assignments(
            analytics.next_assignments(active_assignments, today, limit=3), info
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Public page: it must be usable without login, so protected=False.
    ui.page_setup("StudySense", icon="🎓", protected=False)

    # If this tab logged in earlier but Supabase no longer has a session,
    # clean up and remember to show an "expired" message.
    session_expired = False
    if st.session_state.get(auth.FLAG_KEY) and not auth.is_logged_in():
        auth.logout()
        session_expired = True

    if auth.is_logged_in():
        show_dashboard()
    else:
        show_login_screen(session_expired)


main()

