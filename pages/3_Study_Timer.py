"""
pages/3_Study_Timer.py  (Batch 2F)

Study timer page:
  - start and stop a timer (only one can run at a time)
  - add a finished study session by hand
  - show today's and this week's study time
  - show session history (latest 20, with a button to show more)

Database access goes only through the existing functions in
database/queries.py:
    get_or_create_user_settings, list_subjects, get_running_session,
    start_session, stop_session, add_manual_session, list_sessions

How the timer survives refreshes and devices
--------------------------------------------
Pressing Start saves a row in the database. The start time is set by the
database clock. The page never keeps the timer in memory: every time it
loads, it asks the database "is a session running?" and works out the
elapsed time from the saved start time. So a refresh, a closed tab, or
another device all show the same running timer.

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own sessions.
"""

import html
import re
from datetime import datetime, time, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "st_flash"               # (kind, message) shown once after an action
START_NONCE_KEY = "st_start_nonce"   # changes after each start, to empty the form
MANUAL_NONCE_KEY = "st_manual_nonce" # changes after each manual add
HISTORY_LIMIT_KEY = "st_history_limit" # how many past sessions are shown

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_NOTES_LENGTH = 500
MAX_MANUAL_SECONDS = 12 * 60 * 60    # a manual session may be 12 hours at most
HISTORY_START = 20                   # sessions shown at first
HISTORY_STEP = 20                    # extra sessions per 'Show more' tap
DEFAULT_START = time(9, 0)
DEFAULT_END = time(10, 0)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _flash(kind, message):
    """Remember a message to show after the next rerun."""
    st.session_state[FLASH_KEY] = (kind, message)


def _show_flash():
    """Show and remove the remembered message, if any."""
    flash = st.session_state.pop(FLASH_KEY, None)
    if not flash:
        return
    kind, message = flash
    if kind == "success":
        st.success(message)
    else:
        st.error(message)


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


def load_timezone():
    """
    The user's timezone from their settings. If settings cannot be read,
    the default (Asia/Kolkata) is used so the page still works.
    """
    ok, settings = attempt(queries.get_or_create_user_settings)
    if ok and settings and settings.get("timezone"):
        return settings["timezone"]
    return helpers.DEFAULT_TIMEZONE


def subject_lookups(subjects):
    """
    From the subject rows, build:
      names  {id: name}   (archived subjects get an '(archived)' note)
      colors {id: colour}
      active_ids [ids of subjects that are not archived]
    """
    names = {}
    colors = {}
    active_ids = []
    for subject in subjects:
        sid = str(subject["id"])
        name = subject.get("name") or "(no name)"
        if subject.get("is_archived"):
            name += " (archived)"
        else:
            active_ids.append(sid)
        names[sid] = name
        color = subject.get("color")
        if isinstance(color, str) and HEX_COLOR.match(color):
            colors[sid] = color
    return names, colors, active_ids


def make_aware(day, clock, tz_name):
    """Combine a date and a clock time into a datetime in the user's timezone."""
    return datetime.combine(day, clock, tzinfo=helpers.get_zone(tz_name))


def check_notes(notes):
    """Return an error message if the notes are too long, else None."""
    if len(notes) > MAX_NOTES_LENGTH:
        return "Notes must be at most " + str(MAX_NOTES_LENGTH) + " characters."
    return None


def check_manual_session(subject_id, started_at, ended_at, now):
    """Return an error message if the manual session is not acceptable."""
    if not subject_id:
        return "Please choose a subject."
    if ended_at <= started_at:
        return "The end time must be later than the start time."
    if ended_at > now:
        return "A session cannot end in the future."
    if helpers.seconds_between(started_at, ended_at) > MAX_MANUAL_SECONDS:
        return "A session can be at most 12 hours long."
    return None


def minutes_text(seconds):
    """Short text for a duration in seconds, e.g. '1h 5m'."""
    return helpers.format_duration(seconds)


def _color_dot(color):
    """A small coloured circle as HTML (grey if there is no usable colour)."""
    return (
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + (color or "#888888") + ';">'
        "</span>"
    )


# ---------------------------------------------------------------------------
# Running timer
# ---------------------------------------------------------------------------

def render_running(session, names, colors, tz_name):
    """Show the running timer with Refresh and Stop buttons."""
    started = helpers.parse_db_datetime(session.get("started_at"))
    if started is None:
        st.error(
            "A timer is running, but its start time could not be read. "
            "Please try again later."
        )
        return

    sid = str(session.get("subject_id"))
    name = html.escape(names.get(sid, "(unknown subject)"))
    now = helpers.now_in_zone(tz_name)
    elapsed = helpers.seconds_between(started, now)
    local_start = helpers.to_local(started, tz_name)

    st.markdown(
        '<div class="ss-card">'
        '<div class="ss-card-label">⏱️ Timer running</div>'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        + _color_dot(colors.get(sid))
        + '<span style="font-weight:600;font-size:1.05rem;">'
        + name
        + "</span></div>"
        '<div class="ss-card-value" style="font-size:2.4rem;">'
        + helpers.format_clock(elapsed)
        + "</div>"
        '<div class="ss-card-caption">Started at '
        + html.escape(helpers.format_time(local_start))
        + "</div></div>",
        unsafe_allow_html=True,
    )
    if session.get("notes"):
        st.caption("Notes: " + str(session["notes"]))

    st.caption(
        "The clock updates when the page reloads. Tap Refresh to see the "
        "latest time. The timer keeps running even if you close this page."
    )

    refresh_col, stop_col = st.columns(2)
    with refresh_col:
        # Any button press reruns the page, which updates the clock.
        st.button("🔄 Refresh", key="st_refresh")
    with stop_col:
        if st.button("⏹️ Stop timer", key="st_stop", type="primary"):
            ended = helpers.now_in_zone(tz_name)
            if ended < started:
                # The start time comes from the database clock and the end
                # time from this server's clock. If they differ slightly,
                # never let the end be earlier than the start.
                ended = started
            duration = helpers.seconds_between(started, ended)
            ok, result = attempt(
                queries.stop_session, session["id"], ended, duration
            )
            if ok:
                _flash(
                    "success",
                    "Timer stopped. You studied " + minutes_text(duration) + ".",
                )
            else:
                _flash("error", result)
            st.rerun()


# ---------------------------------------------------------------------------
# Start form (shown only when nothing is running)
# ---------------------------------------------------------------------------

def render_start_form(active_ids, names):
    """Choose a subject and start the timer."""
    ui.section_title("Start studying")

    if not active_ids:
        st.info("Add a subject first, then you can start a timer.")
        st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
        return

    nonce = str(st.session_state.get(START_NONCE_KEY, 0))
    with st.form("st_start_form"):
        subject_id = st.selectbox(
            "Subject *",
            active_ids,
            format_func=lambda sid: names.get(sid, "(unknown subject)"),
            key="st_start_subject_" + nonce,
        )
        notes = st.text_input(
            "Notes (optional)",
            placeholder="e.g. Chapter 3 problems",
            key="st_start_notes_" + nonce,
        )
        submitted = st.form_submit_button("▶️ Start timer", type="primary")

    if not submitted:
        return

    notes = notes.strip()
    problem = check_notes(notes)
    if problem:
        st.error(problem)
        return

    ok, result = attempt(queries.start_session, subject_id, notes or None)
    if ok:
        st.session_state[START_NONCE_KEY] = int(nonce) + 1
        _flash("success", "Timer started.")
    else:
        # Most likely a timer is already running (for example, started on
        # your other device). Reload so the page shows it.
        _flash("error", result)
    st.rerun()


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------

def render_totals(tz_name):
    """Study time for today and for this week (finished sessions only)."""
    week_begin = helpers.week_start(tz_name)
    today_begin = helpers.today_start(tz_name)

    ok, rows = attempt(queries.list_sessions, started_from=week_begin)
    if not ok:
        st.error(rows)
        return

    today_rows = []
    for row in rows:
        started = helpers.parse_db_datetime(row.get("started_at"))
        if started is not None and started >= today_begin:
            today_rows.append(row)

    ui.metric_row(
        [
            ("Today", helpers.format_duration(helpers.sum_durations(today_rows))),
            ("This week", helpers.format_duration(helpers.sum_durations(rows))),
        ]
    )
    st.caption("Totals count finished sessions only. The week starts on Monday.")


# ---------------------------------------------------------------------------
# Manual session
# ---------------------------------------------------------------------------

def render_manual_form(active_ids, names, tz_name):
    """Form for adding a finished study session by hand."""
    nonce = str(st.session_state.get(MANUAL_NONCE_KEY, 0))
    with st.expander("➕ Add a past session by hand"):
        if not active_ids:
            st.info("Add a subject first, then you can record a session.")
            return

        today = helpers.today_in_zone(tz_name)
        with st.form("st_manual_form"):
            subject_id = st.selectbox(
                "Subject *",
                active_ids,
                format_func=lambda sid: names.get(sid, "(unknown subject)"),
                key="st_manual_subject_" + nonce,
            )
            day = st.date_input(
                "Date *", value=today, max_value=today,
                key="st_manual_date_" + nonce,
            )
            start = st.time_input(
                "Start time *", value=DEFAULT_START, step=timedelta(minutes=5),
                key="st_manual_start_" + nonce,
            )
            end = st.time_input(
                "End time *", value=DEFAULT_END, step=timedelta(minutes=5),
                key="st_manual_end_" + nonce,
            )
            notes = st.text_input(
                "Notes (optional)", key="st_manual_notes_" + nonce
            )
            submitted = st.form_submit_button("Save session", type="primary")

        st.caption(
            "A session must start and end on the same day, and can be at "
            "most 12 hours long."
        )

        if not submitted:
            return

        notes = notes.strip()
        problem = check_notes(notes)
        if problem:
            st.error(problem)
            return

        started_at = make_aware(day, start, tz_name)
        ended_at = make_aware(day, end, tz_name)
        problem = check_manual_session(
            subject_id, started_at, ended_at, helpers.now_in_zone(tz_name)
        )
        if problem:
            st.error(problem)
            return

        duration = helpers.seconds_between(started_at, ended_at)
        ok, result = attempt(
            queries.add_manual_session,
            subject_id, started_at, ended_at, duration, notes or None,
        )
        if ok:
            st.session_state[MANUAL_NONCE_KEY] = int(nonce) + 1
            _flash(
                "success",
                "Session saved: " + minutes_text(duration) + ".",
            )
            st.rerun()
        else:
            st.error(result)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def render_history_item(row, names, colors, tz_name):
    """Show one finished session as a small card."""
    sid = str(row.get("subject_id"))
    name = html.escape(names.get(sid, "(unknown subject)"))

    started = helpers.parse_db_datetime(row.get("started_at"))
    ended = helpers.parse_db_datetime(row.get("ended_at"))
    if started is not None and ended is not None:
        local_start = helpers.to_local(started, tz_name)
        local_end = helpers.to_local(ended, tz_name)
        when = (
            str(local_start.day) + " " + local_start.strftime("%b %Y")
            + " · " + helpers.format_time(local_start)
            + " – " + helpers.format_time(local_end)
        )
    else:
        when = "Time not available"

    source = "Manual entry" if row.get("source") == "manual" else "Timer"
    lines = [
        html.escape(when),
        html.escape(source),
    ]
    if row.get("notes"):
        lines.append("Notes: " + html.escape(str(row["notes"])))

    details = ""
    for line in lines:
        details += '<div class="ss-card-caption">' + line + "</div>"

    duration_text = helpers.format_duration(row.get("duration_seconds"))

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        + _color_dot(colors.get(sid))
        + '<span style="font-weight:600;font-size:1.05rem;flex:1;">'
        + name
        + '</span><span style="font-weight:700;">'
        + html.escape(duration_text)
        + "</span></div>"
        + details
        + "</div>",
        unsafe_allow_html=True,
    )


def history_limit():
    """How many finished sessions to show now (never below the start size)."""
    value = st.session_state.get(HISTORY_LIMIT_KEY, HISTORY_START)
    if not isinstance(value, int) or isinstance(value, bool):
        return HISTORY_START
    return max(value, HISTORY_START)


def render_history(names, colors, tz_name):
    """Finished sessions, newest first. 'Show more' reveals older ones."""
    ui.section_title("Recent sessions")

    limit = history_limit()

    # Two extra rows: a running session (not finished, at most one) may
    # be among them, and one more finished row tells us older sessions
    # exist, so the 'Show more' button is only offered when needed.
    ok, rows = attempt(queries.list_sessions, limit=limit + 2)
    if not ok:
        st.error(rows)
        return

    all_finished = [row for row in rows if row.get("ended_at")]
    finished = all_finished[:limit]
    has_more = len(all_finished) > limit
    if not finished:
        ui.empty_state(
            "No finished sessions yet. Start the timer or add a past "
            "session above.",
            icon="⏱️",
        )
        return

    for row in finished:
        render_history_item(row, names, colors, tz_name)

    st.caption("Showing your latest " + str(len(finished)) + " sessions.")

    more_col, less_col = st.columns(2)
    with more_col:
        if has_more and st.button(
            "Show " + str(HISTORY_STEP) + " more", key="st_history_more"
        ):
            st.session_state[HISTORY_LIMIT_KEY] = limit + HISTORY_STEP
            st.rerun()
    with less_col:
        if limit > HISTORY_START and st.button(
            "Show fewer", key="st_history_fewer"
        ):
            st.session_state.pop(HISTORY_LIMIT_KEY, None)
            st.rerun() 


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Study Timer", icon="⏱️")

    ui.page_header(
        "Study timer",
        "Track how long you study. Your timer is saved, so it keeps "
        "running on every device.",
    )
    _show_flash()

    tz_name = load_timezone()

    # All subjects (including archived) so old sessions still show a name.
    ok, subjects = attempt(queries.list_subjects, include_archived=True)
    if not ok:
        st.error(subjects)
        st.stop()
    names, colors, active_ids = subject_lookups(subjects)

    ok, running = attempt(queries.get_running_session)
    if not ok:
        st.error(running)
        st.stop()

    if running:
        render_running(running, names, colors, tz_name)
    else:
        render_start_form(active_ids, names)

    ui.section_title("Your study time")
    render_totals(tz_name)

    render_manual_form(active_ids, names, tz_name)
    render_history(names, colors, tz_name)


main()
