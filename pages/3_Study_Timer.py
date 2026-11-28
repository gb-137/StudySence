"""
pages/3_Study_Timer.py

Study timer page:
  - Start and stop a timer (only one can run at a time)
  - Add a finished study session by hand
  - Show today's and this week's study time
  - Show session history
  - Edit and delete completed sessions
  - Safely handle running timers longer than 12 hours

Database access goes through database/queries.py.
"""

import html
import re
from datetime import datetime, time, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui


# ---------------------------------------------------------------------------
# Constants and session-state keys
# ---------------------------------------------------------------------------

FLASH_KEY = "st_flash"
START_NONCE_KEY = "st_start_nonce"
MANUAL_NONCE_KEY = "st_manual_nonce"
EDIT_NONCE_KEY = "st_edit_nonce"
HISTORY_LIMIT_KEY = "st_history_limit"

EDIT_SESSION_KEY = "st_edit_session_id"
DELETE_SESSION_KEY = "st_delete_session_id"
STOP_PANEL_KEY = "st_stop_panel_id"
DISCARD_CONFIRM_KEY = "st_discard_confirm"

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

MAX_NOTES_LENGTH = 500
MAX_MANUAL_SECONDS = 12 * 60 * 60
MAX_SESSION_SECONDS = 12 * 60 * 60

HISTORY_START = 20
HISTORY_STEP = 20

DEFAULT_START = time(9, 0)
DEFAULT_END = time(10, 0)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _flash(kind, message):
    st.session_state[FLASH_KEY] = (kind, message)


def _show_flash():
    flash = st.session_state.pop(FLASH_KEY, None)
    if not flash:
        return

    kind, message = flash
    if kind == "success":
        st.success(message)
    else:
        st.error(message)


def attempt(func, *args, **kwargs):
    """Run a database function safely."""
    try:
        return True, func(*args, **kwargs)
    except NotLoggedInError:
        auth.logout()
        st.rerun()
    except (DatabaseError, ValueError) as error:
        return False, str(error)


def load_timezone():
    ok, settings = attempt(queries.get_or_create_user_settings)
    if ok and settings and settings.get("timezone"):
        return settings["timezone"]
    return helpers.DEFAULT_TIMEZONE


def subject_lookups(subjects):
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
    return datetime.combine(day, clock, tzinfo=helpers.get_zone(tz_name))


def check_notes(notes):
    if len(notes) > MAX_NOTES_LENGTH:
        return "Notes must be at most 500 characters."
    return None


def check_manual_session(subject_id, started_at, ended_at, now):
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
    return helpers.format_duration(seconds)


def _color_dot(color):
    return (
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:"
        + (color or "#888888")
        + ';"></span>'
    )


def _local_date_time(value, tz_name):
    """Convert a database timestamp into the user's local date and time."""
    parsed = helpers.parse_db_datetime(value)
    if parsed is None:
        return None, None

    local = helpers.to_local(parsed, tz_name)
    return local.date(), local.time().replace(tzinfo=None, second=0, microsecond=0)


# ---------------------------------------------------------------------------
# Running timer
# ---------------------------------------------------------------------------

def _stop_running_timer(session, started, tz_name):
    """Stop a timer using the current local time."""
    ended = helpers.now_in_zone(tz_name)

    if ended < started:
        ended = started

    duration = helpers.seconds_between(started, ended)

    if duration > MAX_SESSION_SECONDS:
        st.session_state[STOP_PANEL_KEY] = str(session["id"])
        st.rerun()
        return

    ok, result = attempt(
        queries.stop_session,
        session["id"],
        ended,
        duration,
    )

    if ok:
        st.session_state.pop(STOP_PANEL_KEY, None)
        _flash(
            "success",
            "Timer stopped. You studied " + minutes_text(duration) + ".",
        )
    else:
        _flash("error", result)

    st.rerun()


def render_long_timer_controls(session, started, tz_name):
    """Show explicit controls for stopping or discarding an over-limit timer."""
    session_id = str(session["id"])

    if st.session_state.get(STOP_PANEL_KEY) != session_id:
        return

    st.warning(
        "This timer has exceeded 12 hours. Nothing has been stopped or "
        "changed. Choose what you want to do below."
    )

    now = helpers.now_in_zone(tz_name)
    default_day = now.date()
    default_clock = now.time().replace(tzinfo=None, second=0, microsecond=0)

    st.markdown("**Stop using the actual end time**")

    with st.form("st_long_timer_stop_form"):
        end_day = st.date_input(
            "Actual end date",
            value=default_day,
            key="st_long_end_date",
        )
        end_clock = st.time_input(
            "Actual end time",
            value=default_clock,
            step=timedelta(minutes=5),
            key="st_long_end_time",
        )

        ended = make_aware(end_day, end_clock, tz_name)
        duration = helpers.seconds_between(started, ended)

        if duration > MAX_SESSION_SECONDS:
            st.warning(
                "This records a session longer than 12 hours "
                "(" + minutes_text(duration) + ")."
            )
            confirm_long = st.checkbox(
                "I confirm that this longer duration is accurate.",
                key="st_long_confirm",
            )
        else:
            confirm_long = True
            st.caption("This duration is within the 12-hour limit.")

        submitted = st.form_submit_button(
            "Confirm stop",
            type="primary",
        )

    if submitted:
        if ended <= started:
            st.error("The end time must be later than the start time.")
        elif ended > now:
            st.error("The end time cannot be in the future.")
        elif duration > MAX_SESSION_SECONDS and not confirm_long:
            st.error("Please confirm the longer duration first.")
        else:
            ok, result = attempt(
                queries.stop_session,
                session_id,
                ended,
                duration,
            )
            if ok:
                st.session_state.pop(STOP_PANEL_KEY, None)
                st.session_state.pop(DISCARD_CONFIRM_KEY, None)
                _flash(
                    "success",
                    "Timer stopped. Recorded " + minutes_text(duration) + ".",
                )
                st.rerun()
            else:
                st.error(result)

    st.divider()
    st.markdown("**Discard this running timer instead**")

    confirm_discard = st.checkbox(
        "I understand this will permanently discard the running timer.",
        key=DISCARD_CONFIRM_KEY,
    )

    if st.button(
        "Discard running timer",
        key="st_discard_running",
        disabled=not confirm_discard,
    ):
        ok, result = attempt(queries.discard_running_session, session_id)

        if ok:
            st.session_state.pop(STOP_PANEL_KEY, None)
            st.session_state.pop(DISCARD_CONFIRM_KEY, None)
            _flash("success", "The running timer was discarded.")
            st.rerun()
        else:
            st.error(result)

    if st.button("Cancel", key="st_cancel_long_stop"):
        st.session_state.pop(STOP_PANEL_KEY, None)
        st.session_state.pop(DISCARD_CONFIRM_KEY, None)
        st.rerun()


def render_running(session, names, colors, tz_name):
    """Show the running timer and safe stop controls."""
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

    if elapsed > MAX_SESSION_SECONDS:
        st.warning(
            "This timer has been running for more than 12 hours. "
            "It will not be automatically shortened or stopped."
        )

    refresh_col, stop_col = st.columns(2)

    with refresh_col:
        st.button("🔄 Refresh", key="st_refresh")

    with stop_col:
        if st.button("⏹️ Stop timer", key="st_stop", type="primary"):
            _stop_running_timer(session, started, tz_name)

    render_long_timer_controls(session, started, tz_name)


# ---------------------------------------------------------------------------
# Start form
# ---------------------------------------------------------------------------

def render_start_form(active_ids, names):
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
        submitted = st.form_submit_button(
            "▶️ Start timer",
            type="primary",
        )

    if not submitted:
        return

    notes = notes.strip()
    problem = check_notes(notes)

    if problem:
        st.error(problem)
        return

    ok, result = attempt(
        queries.start_session,
        subject_id,
        notes or None,
    )

    if ok:
        st.session_state[START_NONCE_KEY] = int(nonce) + 1
        _flash("success", "Timer started.")
    else:
        _flash("error", result)

    st.rerun()


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------

def render_totals(tz_name):
    week_begin = helpers.week_start(tz_name)
    today_begin = helpers.today_start(tz_name)

    ok, rows = attempt(
        queries.list_sessions,
        started_from=week_begin,
    )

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
            (
                "Today",
                helpers.format_duration(
                    helpers.sum_durations(today_rows)
                ),
            ),
            (
                "This week",
                helpers.format_duration(
                    helpers.sum_durations(rows)
                ),
            ),
        ]
    )

    st.caption(
        "Totals count finished sessions only. The week starts on Monday."
    )


# ---------------------------------------------------------------------------
# Manual session
# ---------------------------------------------------------------------------

def render_manual_form(active_ids, names, tz_name):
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
                "Date *",
                value=today,
                max_value=today,
                key="st_manual_date_" + nonce,
            )

            start = st.time_input(
                "Start time *",
                value=DEFAULT_START,
                step=timedelta(minutes=5),
                key="st_manual_start_" + nonce,
            )

            end = st.time_input(
                "End time *",
                value=DEFAULT_END,
                step=timedelta(minutes=5),
                key="st_manual_end_" + nonce,
            )

            notes = st.text_input(
                "Notes (optional)",
                key="st_manual_notes_" + nonce,
            )

            submitted = st.form_submit_button(
                "Save session",
                type="primary",
            )

        st.caption(
            "A manual session must start and end on the same day, "
            "and can be at most 12 hours long."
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
            subject_id,
            started_at,
            ended_at,
            helpers.now_in_zone(tz_name),
        )

        if problem:
            st.error(problem)
            return

        duration = helpers.seconds_between(started_at, ended_at)

        ok, result = attempt(
            queries.add_manual_session,
            subject_id,
            started_at,
            ended_at,
            duration,
            notes or None,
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
# History cards and actions
# ---------------------------------------------------------------------------

def render_history_item(row, names, colors, tz_name):
    sid = str(row.get("subject_id"))
    name = html.escape(names.get(sid, "(unknown subject)"))

    started = helpers.parse_db_datetime(row.get("started_at"))
    ended = helpers.parse_db_datetime(row.get("ended_at"))

    if started is not None and ended is not None:
        local_start = helpers.to_local(started, tz_name)
        local_end = helpers.to_local(ended, tz_name)

        when = (
            str(local_start.day)
            + " "
            + local_start.strftime("%b %Y")
            + " · "
            + helpers.format_time(local_start)
            + " – "
            + str(local_end.day)
            + " "
            + local_end.strftime("%b")
            + " "
            + helpers.format_time(local_end)
        )
    else:
        when = "Time not available"

    source = "Manual entry" if row.get("source") == "manual" else "Timer"

    details = (
        '<div class="ss-card-caption">'
        + html.escape(when)
        + "</div>"
        + '<div class="ss-card-caption">'
        + html.escape(source)
        + "</div>"
    )

    if row.get("notes"):
        details += (
            '<div class="ss-card-caption">Notes: '
            + html.escape(str(row["notes"]))
            + "</div>"
        )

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

    edit_col, delete_col = st.columns(2)
    session_id = str(row["id"])

    with edit_col:
        if st.button("✏️ Edit", key="st_edit_" + session_id):
            st.session_state[EDIT_SESSION_KEY] = session_id
            st.session_state.pop(DELETE_SESSION_KEY, None)
            st.rerun()

    with delete_col:
        if st.button("🗑️ Delete", key="st_delete_" + session_id):
            st.session_state[DELETE_SESSION_KEY] = session_id
            st.session_state.pop(EDIT_SESSION_KEY, None)
            st.rerun()


def render_edit_form(row, active_ids, names, tz_name):
    """Edit a completed session. Duration is derived from its timestamps."""
    session_id = str(row["id"])

    if st.session_state.get(EDIT_SESSION_KEY) != session_id:
        return

    st.divider()
    st.markdown("**Edit completed session**")

    start_day, start_clock = _local_date_time(
        row.get("started_at"),
        tz_name,
    )
    end_day, end_clock = _local_date_time(
        row.get("ended_at"),
        tz_name,
    )

    if start_day is None or end_day is None:
        st.error("This session's timestamps could not be read.")
        return

    subject_ids = list(active_ids)
    current_subject = str(row.get("subject_id"))

    if current_subject not in subject_ids:
        subject_ids.append(current_subject)

    nonce = str(st.session_state.get(EDIT_NONCE_KEY, 0))

    with st.form("st_edit_session_form_" + session_id):
        subject_id = st.selectbox(
            "Subject",
            subject_ids,
            index=subject_ids.index(current_subject),
            format_func=lambda sid: names.get(sid, "(unknown subject)"),
            key="st_edit_subject_" + session_id + "_" + nonce,
        )

        col1, col2 = st.columns(2)

        with col1:
            edited_start_day = st.date_input(
                "Start date",
                value=start_day,
                key="st_edit_start_date_" + session_id + "_" + nonce,
            )
            edited_start_clock = st.time_input(
                "Start time",
                value=start_clock,
                step=timedelta(minutes=5),
                key="st_edit_start_time_" + session_id + "_" + nonce,
            )

        with col2:
            edited_end_day = st.date_input(
                "End date",
                value=end_day,
                key="st_edit_end_date_" + session_id + "_" + nonce,
            )
            edited_end_clock = st.time_input(
                "End time",
                value=end_clock,
                step=timedelta(minutes=5),
                key="st_edit_end_time_" + session_id + "_" + nonce,
            )

        notes = st.text_area(
            "Notes",
            value=row.get("notes") or "",
            max_chars=MAX_NOTES_LENGTH,
            key="st_edit_notes_" + session_id + "_" + nonce,
        )

        save = st.form_submit_button(
            "Save changes",
            type="primary",
        )

    if st.button("Cancel editing", key="st_cancel_edit"):
        st.session_state.pop(EDIT_SESSION_KEY, None)
        st.rerun()

    if not save:
        return

    notes = notes.strip()
    problem = check_notes(notes)

    if problem:
        st.error(problem)
        return

    started_at = make_aware(
        edited_start_day,
        edited_start_clock,
        tz_name,
    )
    ended_at = make_aware(
        edited_end_day,
        edited_end_clock,
        tz_name,
    )

    now = helpers.now_in_zone(tz_name)

    if ended_at <= started_at:
        st.error("The end time must be later than the start time.")
        return

    if ended_at > now:
        st.error("A session cannot end in the future.")
        return

    duration = helpers.seconds_between(started_at, ended_at)

    if duration > MAX_SESSION_SECONDS:
        st.error("An edited session can be at most 12 hours long.")
        return

    ok, result = attempt(
        queries.edit_session,
        session_id,
        subject_id,
        started_at,
        ended_at,
        notes or None,
    )

    if ok:
        st.session_state.pop(EDIT_SESSION_KEY, None)
        st.session_state[EDIT_NONCE_KEY] = int(nonce) + 1
        _flash(
            "success",
            "Session updated. Duration: " + minutes_text(duration) + ".",
        )
        st.rerun()
    else:
        st.error(result)


def render_delete_confirmation(row):
    session_id = str(row["id"])

    if st.session_state.get(DELETE_SESSION_KEY) != session_id:
        return

    st.warning(
        "Delete this completed study session permanently? "
        "This cannot be undone."
    )

    confirm_col, cancel_col = st.columns(2)

    with confirm_col:
        if st.button(
            "Yes, delete session",
            key="st_confirm_delete_" + session_id,
            type="primary",
        ):
            ok, result = attempt(
                queries.delete_session,
                session_id,
            )

            if ok:
                st.session_state.pop(DELETE_SESSION_KEY, None)
                _flash("success", "Study session deleted.")
                st.rerun()
            else:
                st.error(result)

    with cancel_col:
        if st.button(
            "Cancel",
            key="st_cancel_delete_" + session_id,
        ):
            st.session_state.pop(DELETE_SESSION_KEY, None)
            st.rerun()


def history_limit():
    value = st.session_state.get(HISTORY_LIMIT_KEY, HISTORY_START)

    if not isinstance(value, int) or isinstance(value, bool):
        return HISTORY_START

    return max(value, HISTORY_START)


def render_history(names, colors, active_ids, tz_name):
    ui.section_title("Recent sessions")

    limit = history_limit()

    ok, rows = attempt(
        queries.list_sessions,
        limit=limit + 2,
    )

    if not ok:
        st.error(rows)
        return

    all_finished = [
        row for row in rows
        if row.get("ended_at") and row.get("duration_seconds") is not None
    ]

    finished = all_finished[:limit]
    has_more = len(all_finished) > limit

    if not finished:
        ui.empty_state(
            "No finished sessions yet. Start the timer or add a past "
            "session above.",
            icon="⏱️",
        )
        return

    visible_ids = {str(row["id"]) for row in finished}

    selected_edit = st.session_state.get(EDIT_SESSION_KEY)
    selected_delete = st.session_state.get(DELETE_SESSION_KEY)

    if selected_edit and selected_edit not in visible_ids:
        st.session_state.pop(EDIT_SESSION_KEY, None)

    if selected_delete and selected_delete not in visible_ids:
        st.session_state.pop(DELETE_SESSION_KEY, None)

    for row in finished:
        render_history_item(row, names, colors, tz_name)

        if str(row["id"]) == st.session_state.get(EDIT_SESSION_KEY):
            render_edit_form(row, active_ids, names, tz_name)

        if str(row["id"]) == st.session_state.get(DELETE_SESSION_KEY):
            render_delete_confirmation(row)

    st.caption(
        "Showing your latest " + str(len(finished)) + " sessions."
    )

    more_col, less_col = st.columns(2)

    with more_col:
        if has_more and st.button(
            "Show " + str(HISTORY_STEP) + " more",
            key="st_history_more",
        ):
            st.session_state[HISTORY_LIMIT_KEY] = limit + HISTORY_STEP
            st.rerun()

    with less_col:
        if limit > HISTORY_START and st.button(
            "Show fewer",
            key="st_history_fewer",
        ):
            st.session_state.pop(HISTORY_LIMIT_KEY, None)
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    ui.page_setup("Study Timer", icon="⏱️")

    ui.page_header(
        "Study timer",
        "Track how long you study. Your timer is saved, so it keeps "
        "running on every device.",
    )

    _show_flash()
    tz_name = load_timezone()

    ok, subjects = attempt(
        queries.list_subjects,
        include_archived=True,
    )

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
        st.session_state.pop(STOP_PANEL_KEY, None)
        st.session_state.pop(DISCARD_CONFIRM_KEY, None)
        render_start_form(active_ids, names)

    ui.section_title("Your study time")
    render_totals(tz_name)

    render_manual_form(active_ids, names, tz_name)
    render_history(names, colors, active_ids, tz_name)


main()
      
