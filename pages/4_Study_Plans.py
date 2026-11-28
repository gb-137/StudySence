"""
pages/4_Study_Plans.py  (Batch 2G)

Study plans page: create, list, filter, edit, change status and delete
study plans. Each plan belongs to one of your subjects.

Database access goes only through the existing functions in
database/queries.py:
    list_plans, add_plan, update_plan, delete_plan, list_subjects,
    get_or_create_user_settings

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own plans.
queries.py also checks that the chosen subject really belongs to you.

Plan statuses (same as the database): planned, done, skipped.
"Today" and "overdue" are worked out in the user's own timezone
(Asia/Kolkata unless the settings say otherwise).
"""

import html
import re
from datetime import date, time, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "sp_flash"             # (kind, message) shown once after an action
EDITING_KEY = "sp_editing"         # id of the plan being edited
CONFIRM_KEY = "sp_confirm_delete"  # id of the plan awaiting delete confirm
ADD_NONCE_KEY = "sp_add_nonce"     # changes after each add, to empty the form

STATUS_VALUES = ["planned", "done", "skipped"]
STATUS_LABELS = {"planned": "Planned", "done": "Done", "skipped": "Skipped"}
STATUS_ICONS = {"planned": "🕒", "done": "✅", "skipped": "⏭️"}
STATUS_COLORS = {"planned": "#4F46E5", "done": "#16A34A", "skipped": "#6B7280"}

PERIOD_OPTIONS = [
    "Upcoming", "Today", "This week", "Past", "All dates", "Custom range",
]

DEFAULT_START = time(18, 0)
DEFAULT_END = time(19, 0)
# Show 12-hour times with an AM/PM indicator (Streamlit 1.61 or newer).
# Display only: the widget still returns a datetime.time in 24-hour form,
# which is what check_plan() and the database receive.
TIME_FORMAT = "12h"
MAX_TITLE_LENGTH = 100
MIN_DATE = date(2000, 1, 1)
MAX_DATE = date(2100, 12, 31)
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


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


def parse_time(value):
    """
    Turn a database time such as '18:00:00' into a time(18, 0).
    Seconds are dropped. Returns None if the value cannot be read.
    """
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    try:
        parsed = time.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed.replace(second=0, microsecond=0, tzinfo=None)


def parse_date(value):
    """Turn a database date such as '2026-12-01' into a date, or None."""
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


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


def check_plan(subject_id, title, day, start, end):
    """Return an error message if the plan is not acceptable, else None."""
    if not subject_id:
        return "Please choose a subject."
    if not title:
        return "Please enter a title for the plan."
    if len(title) > MAX_TITLE_LENGTH:
        return "The title must be at most " + str(MAX_TITLE_LENGTH) + " characters."
    if not isinstance(day, date):
        return "Please choose a date."
    if start is None or end is None:
        return "Please choose a start time and an end time."
    if end <= start:
        return "The end time must be later than the start time."
    return None


def build_new_values(subject_id, title, day, start, end):
    """Values for a new plan. New plans always start as 'planned'."""
    return {
        "subject_id": subject_id,
        "title": title,
        "planned_date": day,
        "start_time": start,
        "end_time": end,
        "status": "planned",
    }


def build_changes(plan, subject_id, title, day, start, end, status):
    """Only the fields the user actually changed, for update_plan()."""
    changes = {}
    if subject_id != str(plan.get("subject_id")):
        changes["subject_id"] = subject_id
    if title != (plan.get("title") or ""):
        changes["title"] = title
    if day != parse_date(plan.get("planned_date")):
        changes["planned_date"] = day
    if start != parse_time(plan.get("start_time")):
        changes["start_time"] = start
    if end != parse_time(plan.get("end_time")):
        changes["end_time"] = end
    if status != plan.get("status"):
        changes["status"] = status
    return changes


def date_range_for(period, today):
    """
    The (date_from, date_to) pair for a ready-made period.
    None means "no limit on that side".
    """
    if period == "Upcoming":
        return today, None
    if period == "Today":
        return today, today
    if period == "This week":
        monday = helpers.start_of_week(today)
        return monday, monday + timedelta(days=6)
    if period == "Past":
        return None, today - timedelta(days=1)
    return None, None  # "All dates"


def is_overdue(plan, today, now_clock):
    """A plan is overdue if it is still 'planned' and its time has passed."""
    if plan.get("status") != "planned":
        return False
    day = parse_date(plan.get("planned_date"))
    if day is None:
        return False
    if day < today:
        return True
    if day == today:
        end = parse_time(plan.get("end_time"))
        return end is not None and end < now_clock
    return False


def group_by_date(plans):
    """Return a list of (date, [plans]) in the order the plans arrived."""
    groups = {}
    for plan in plans:
        day = parse_date(plan.get("planned_date"))
        groups.setdefault(day, []).append(plan)
    return list(groups.items())


def _clear_edit_state(plan_id):
    """Stop editing and forget the edit form's typed values."""
    st.session_state.pop(EDITING_KEY, None)
    for prefix in (
        "sp_edit_subject_", "sp_edit_title_", "sp_edit_date_",
        "sp_edit_start_", "sp_edit_end_", "sp_edit_status_",
    ):
        st.session_state.pop(prefix + str(plan_id), None)


def change_status(plan, new_status):
    """Save a new status for a plan, then refresh the page."""
    ok, result = attempt(queries.update_plan, plan["id"], {"status": new_status})
    if ok:
        _flash("success", "Marked as " + STATUS_LABELS[new_status].lower() + ".")
    else:
        _flash("error", result)
    st.rerun()


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

def render_filters(today):
    """
    Period and status filters.
    Returns (period, date_from, date_to, status), or None if the custom
    date range is not valid.
    """
    col_period, col_status = st.columns(2)
    with col_period:
        period = st.selectbox("Show", PERIOD_OPTIONS, key="sp_filter_period")
    with col_status:
        status = st.selectbox(
            "Status",
            [None] + STATUS_VALUES,
            format_func=lambda value: "All" if value is None else STATUS_LABELS[value],
            key="sp_filter_status",
        )

    if period != "Custom range":
        date_from, date_to = date_range_for(period, today)
        return period, date_from, date_to, status

    col_from, col_to = st.columns(2)
    with col_from:
        date_from = st.date_input(
            "From", value=today, min_value=MIN_DATE, max_value=MAX_DATE,
            key="sp_filter_from",
        )
    with col_to:
        date_to = st.date_input(
            "To", value=today + timedelta(days=7),
            min_value=MIN_DATE, max_value=MAX_DATE,
            key="sp_filter_to",
        )
    if not isinstance(date_from, date) or not isinstance(date_to, date):
        st.error("Please choose both a start date and an end date.")
        return None
    if date_from > date_to:
        st.error("The 'From' date must not be later than the 'To' date.")
        return None
    return period, date_from, date_to, status


# ---------------------------------------------------------------------------
# Add form
# ---------------------------------------------------------------------------

def render_add_form(active_ids, names, today, expanded):
    """Form for adding a new study plan."""
    nonce = str(st.session_state.get(ADD_NONCE_KEY, 0))
    with st.expander("➕ Add a study plan", expanded=expanded):
        if not active_ids:
            st.info(
                "You need at least one active subject before you can add "
                "a study plan."
            )
            st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
            return

        with st.form("sp_add_form"):
            subject_id = st.selectbox(
                "Subject *",
                active_ids,
                format_func=lambda sid: names.get(sid, "(unknown subject)"),
                key="sp_add_subject_" + nonce,
            )
            title = st.text_input(
                "What will you study? *",
                placeholder="e.g. Revise Unit 2 notes",
                key="sp_add_title_" + nonce,
            )
            day = st.date_input(
                "Date *", value=today, min_value=MIN_DATE, max_value=MAX_DATE,
                key="sp_add_date_" + nonce,
            )
            start = st.time_input(
                "Start time *", value=DEFAULT_START, step=timedelta(minutes=5),
                format=TIME_FORMAT, key="sp_add_start_" + nonce,
            )
            end = st.time_input(
                "End time *", value=DEFAULT_END, step=timedelta(minutes=5),
                format=TIME_FORMAT, key="sp_add_end_" + nonce,
            )
            submitted = st.form_submit_button("Add plan", type="primary")

        if not submitted:
            return

        title = title.strip()
        problem = check_plan(subject_id, title, day, start, end)
        if problem:
            st.error(problem)
            return

        values = build_new_values(subject_id, title, day, start, end)
        ok, result = attempt(queries.add_plan, values)
        if ok:
            st.session_state[ADD_NONCE_KEY] = int(nonce) + 1
            _flash("success", "Study plan added.")
            st.rerun()
        else:
            st.error(result)


# ---------------------------------------------------------------------------
# One plan: card, edit form, delete confirmation
# ---------------------------------------------------------------------------

def render_card(plan, names, colors, today, now_clock):
    """Show one study plan as a small card."""
    sid = str(plan.get("subject_id"))
    subject_name = html.escape(names.get(sid, "(unknown subject)"))
    color = colors.get(sid, "#888888")  # grey if no usable colour
    title = html.escape(plan.get("title") or "(no title)")

    start = parse_time(plan.get("start_time"))
    end = parse_time(plan.get("end_time"))
    if start is not None and end is not None:
        time_text = helpers.format_time(start) + " – " + helpers.format_time(end)
    else:
        time_text = "Time not set"

    status = plan.get("status")
    if status not in STATUS_VALUES:
        status = "planned"
    badge = (
        '<span style="color:' + STATUS_COLORS[status] + ';font-weight:600;">'
        + STATUS_ICONS[status] + " " + STATUS_LABELS[status] + "</span>"
    )
    if is_overdue(plan, today, now_clock):
        badge += ' <span style="color:#DC2626;font-weight:600;">⚠️ Overdue</span>'

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;">'
        + title + "</span></div>"
        '<div class="ss-card-caption">' + subject_name + "</div>"
        '<div class="ss-card-caption">' + html.escape(time_text) + "</div>"
        '<div class="ss-card-caption">' + badge + "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_edit_form(plan, names, active_ids, today):
    """Form for editing one existing plan. Starts with the saved values."""
    pid = str(plan["id"])
    current_subject = str(plan.get("subject_id"))

    # The subject list: active subjects, plus this plan's own subject
    # even if it has been archived since.
    options = list(active_ids)
    if current_subject not in options:
        options.insert(0, current_subject)

    status_now = plan.get("status")
    if status_now not in STATUS_VALUES:
        status_now = "planned"
    day_now = parse_date(plan.get("planned_date")) or today
    day_now = min(max(day_now, MIN_DATE), MAX_DATE)
    start_now = parse_time(plan.get("start_time")) or DEFAULT_START
    end_now = parse_time(plan.get("end_time")) or DEFAULT_END

    with st.form("sp_edit_form_" + pid):
        subject_id = st.selectbox(
            "Subject *",
            options,
            index=options.index(current_subject),
            format_func=lambda sid: names.get(sid, "(unknown subject)"),
            key="sp_edit_subject_" + pid,
        )
        title = st.text_input(
            "What will you study? *",
            value=plan.get("title") or "",
            key="sp_edit_title_" + pid,
        )
        day = st.date_input(
            "Date *", value=day_now, min_value=MIN_DATE, max_value=MAX_DATE,
            key="sp_edit_date_" + pid,
        )
        start = st.time_input(
            "Start time *", value=start_now, step=timedelta(minutes=5),
            format=TIME_FORMAT, key="sp_edit_start_" + pid,
        )
        end = st.time_input(
            "End time *", value=end_now, step=timedelta(minutes=5),
            format=TIME_FORMAT, key="sp_edit_end_" + pid,
        )
        status = st.selectbox(
            "Status *",
            STATUS_VALUES,
            index=STATUS_VALUES.index(status_now),
            format_func=lambda value: STATUS_LABELS[value],
            key="sp_edit_status_" + pid,
        )
        save = st.form_submit_button("Save changes", type="primary")
        cancel = st.form_submit_button("Cancel")

    if cancel:
        _clear_edit_state(pid)
        st.rerun()

    if not save:
        return

    title = title.strip()
    problem = check_plan(subject_id, title, day, start, end)
    if problem:
        st.error(problem)
        return

    changes = build_changes(plan, subject_id, title, day, start, end, status)
    if not changes:
        st.info("No changes to save.")
        return

    ok, result = attempt(queries.update_plan, plan["id"], changes)
    if ok:
        _clear_edit_state(pid)
        _flash("success", "Study plan updated.")
        st.rerun()
    else:
        st.error(result)


def render_delete_confirmation(plan):
    """Ask 'are you sure?' before deleting a plan."""
    pid = str(plan["id"])
    title = html.escape(plan.get("title") or "this plan")
    st.warning("Delete '" + title + "'? This cannot be undone.")
    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Yes, delete", key="sp_yes_delete_" + pid, type="primary"):
            ok, result = attempt(queries.delete_plan, plan["id"])
            st.session_state.pop(CONFIRM_KEY, None)
            if ok:
                _flash("success", "Study plan deleted.")
            else:
                _flash("error", result)
            st.rerun()
    with no_col:
        if st.button("Cancel", key="sp_no_delete_" + pid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()


def render_plan(plan, names, colors, active_ids, today, now_clock):
    """Card plus its buttons (or its edit form / delete confirmation)."""
    pid = str(plan["id"])

    render_card(plan, names, colors, today, now_clock)

    if st.session_state.get(EDITING_KEY) == pid:
        render_edit_form(plan, names, active_ids, today)
        return

    if st.session_state.get(CONFIRM_KEY) == pid:
        render_delete_confirmation(plan)
        return

    status = plan.get("status")
    first_col, second_col, edit_col, delete_col = st.columns(4)

    with first_col:
        if status == "planned":
            if st.button("✅ Done", key="sp_done_" + pid):
                change_status(plan, "done")
        else:
            if st.button("↩️ Reopen", key="sp_reopen_" + pid):
                change_status(plan, "planned")

    with second_col:
        if status == "planned":
            if st.button("⏭️ Skip", key="sp_skip_" + pid):
                change_status(plan, "skipped")

    with edit_col:
        if st.button("✏️ Edit", key="sp_edit_btn_" + pid):
            st.session_state[EDITING_KEY] = pid
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()

    with delete_col:
        if st.button("🗑️ Delete", key="sp_delete_btn_" + pid):
            st.session_state[CONFIRM_KEY] = pid
            st.session_state.pop(EDITING_KEY, None)
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Study Plans", icon="🎯")

    ui.page_header(
        "Study plans",
        "Plan what to study and when, then tick it off.",
    )
    _show_flash()

    tz_name = load_timezone()
    today = helpers.today_in_zone(tz_name)
    now_clock = helpers.now_in_zone(tz_name).time().replace(
        second=0, microsecond=0
    )

    # All subjects (including archived) so old plans still show a name.
    ok, subjects = attempt(queries.list_subjects, include_archived=True)
    if not ok:
        st.error(subjects)
        st.stop()
    names, colors, active_ids = subject_lookups(subjects)

    # The add form is drawn here at the top, but filled in after the plans
    # are loaded, so it can open by itself when there are no plans.
    add_area = st.container()

    ui.section_title("Your plans")
    chosen = render_filters(today)

    plans = None  # None means the list could not be loaded
    if chosen is not None:
        period, date_from, date_to, status = chosen
        ok, result = attempt(
            queries.list_plans,
            date_from=date_from,
            date_to=date_to,
            status=status,
        )
        if ok:
            plans = result
            if period == "Past":
                plans = list(reversed(plans))  # newest first
        else:
            st.error(result)

    with add_area:
        render_add_form(active_ids, names, today, expanded=(plans == []))

    if plans is None:
        return

    if not plans:
        ui.empty_state(
            "No study plans match this filter. Open 'Add a study plan' "
            "above, or change the filter.",
            icon="🎯",
        )
        return

    for day, day_plans in group_by_date(plans):
        if day is None:
            heading = "Date unknown"
        else:
            heading = helpers.format_date(day)
            if day == today:
                heading += " (today)"
        ui.section_title(heading)
        for plan in day_plans:
            render_plan(plan, names, colors, active_ids, today, now_clock)
            st.divider()


main()

