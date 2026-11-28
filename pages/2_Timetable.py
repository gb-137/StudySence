"""
pages/2_Timetable.py  (Batch 2E)

Weekly timetable page: show, add, edit and delete timetable entries.

Database access goes only through the existing functions in
database/queries.py:
    list_timetable_entries, add_timetable_entry,
    update_timetable_entry, delete_timetable_entry, list_subjects

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own entries.

Weekday numbers: 0 = Monday ... 6 = Sunday (same as the database).
"""

import html
import re
from datetime import time, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "tt_flash"             # (kind, message) shown once after an action
EDITING_KEY = "tt_editing"         # id of the entry being edited
CONFIRM_KEY = "tt_confirm_delete"  # id of the entry awaiting delete confirm
ADD_NONCE_KEY = "tt_add_nonce"     # changes after each add, to empty the form

DAY_NUMBERS = [0, 1, 2, 3, 4, 5, 6]
TYPE_VALUES = ["class", "lab", "tutorial"]
TYPE_LABELS = {"class": "Class", "lab": "Lab", "tutorial": "Tutorial"}

DEFAULT_START = time(9, 0)
DEFAULT_END = time(10, 0)
# Show 12-hour times with an AM/PM indicator (Streamlit 1.61 or newer).
# This is display only: the widget still returns a datetime.time in
# 24-hour form, and that is what check_entry() and the database receive.
TIME_FORMAT = "12h"
MAX_ROOM_LENGTH = 50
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


def parse_time(value):
    """
    Turn a database time such as '09:00:00' into a time(9, 0).
    Seconds are dropped. Returns None if the value cannot be read.
    """
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    try:
        parsed = time.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed.replace(second=0, microsecond=0, tzinfo=None)


def check_entry(subject_id, start, end, room):
    """Return an error message if the entry is not acceptable, else None."""
    if not subject_id:
        return "Please choose a subject."
    if start is None or end is None:
        return "Please choose a start time and an end time."
    if end <= start:
        return "The end time must be later than the start time."
    if len(room) > MAX_ROOM_LENGTH:
        return "The room must be at most " + str(MAX_ROOM_LENGTH) + " characters."
    return None


def build_new_values(subject_id, day, start, end, room, entry_type):
    """Values for a new entry. An empty room is left out."""
    values = {
        "subject_id": subject_id,
        "day_of_week": int(day),
        "start_time": start,
        "end_time": end,
        "entry_type": entry_type,
        "source": "manual",
    }
    if room:
        values["room"] = room
    return values


def build_changes(entry, subject_id, day, start, end, room, entry_type):
    """Only the fields the user actually changed, for update_timetable_entry()."""
    changes = {}
    if subject_id != str(entry.get("subject_id")):
        changes["subject_id"] = subject_id
    if int(day) != entry.get("day_of_week"):
        changes["day_of_week"] = int(day)
    if start != parse_time(entry.get("start_time")):
        changes["start_time"] = start
    if end != parse_time(entry.get("end_time")):
        changes["end_time"] = end
    if room != (entry.get("room") or ""):
        changes["room"] = room if room else None
    if entry_type != entry.get("entry_type"):
        changes["entry_type"] = entry_type
    return changes


def group_by_day(entries):
    """Return {0: [...], 1: [...], ... 6: [...]} with entries sorted by start."""
    days = {number: [] for number in DAY_NUMBERS}
    for entry in entries:
        day = entry.get("day_of_week")
        if isinstance(day, int) and day in days:
            days[day].append(entry)
    for number in DAY_NUMBERS:
        days[number].sort(
            key=lambda e: parse_time(e.get("start_time")) or time.min
        )
    return days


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


def _clear_edit_state(entry_id):
    """Stop editing and forget the edit form's typed values."""
    st.session_state.pop(EDITING_KEY, None)
    for prefix in (
        "tt_edit_subject_", "tt_edit_day_", "tt_edit_start_",
        "tt_edit_end_", "tt_edit_room_", "tt_edit_type_",
    ):
        st.session_state.pop(prefix + str(entry_id), None)


# ---------------------------------------------------------------------------
# Add form
# ---------------------------------------------------------------------------

def render_add_form(active_ids, names, expanded):
    """Form for adding a new timetable entry."""
    nonce = str(st.session_state.get(ADD_NONCE_KEY, 0))
    with st.expander("➕ Add a class", expanded=expanded):
        if not active_ids:
            st.info(
                "You need at least one active subject before you can add "
                "a class."
            )
            st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
            return

        with st.form("tt_add_form"):
            subject_id = st.selectbox(
                "Subject *",
                active_ids,
                format_func=lambda sid: names.get(sid, "(unknown subject)"),
                key="tt_add_subject_" + nonce,
            )
            day = st.selectbox(
                "Day *",
                DAY_NUMBERS,
                index=helpers.today_in_zone().weekday(),
                format_func=helpers.weekday_name,
                key="tt_add_day_" + nonce,
            )
            start = st.time_input(
                "Start time *", value=DEFAULT_START, step=timedelta(minutes=5),
                format=TIME_FORMAT, key="tt_add_start_" + nonce,
            )
            end = st.time_input(
                "End time *", value=DEFAULT_END, step=timedelta(minutes=5),
                format=TIME_FORMAT, key="tt_add_end_" + nonce,
            )
            room = st.text_input(
                "Room (optional)", placeholder="e.g. Room 204",
                key="tt_add_room_" + nonce,
            )
            entry_type = st.selectbox(
                "Type *",
                TYPE_VALUES,
                format_func=lambda value: TYPE_LABELS[value],
                key="tt_add_type_" + nonce,
            )
            submitted = st.form_submit_button("Add to timetable", type="primary")

        if not submitted:
            return

        room = room.strip()
        problem = check_entry(subject_id, start, end, room)
        if problem:
            st.error(problem)
            return

        values = build_new_values(subject_id, day, start, end, room, entry_type)
        ok, result = attempt(queries.add_timetable_entry, values)
        if ok:
            st.session_state[ADD_NONCE_KEY] = int(nonce) + 1
            _flash("success", "Class added to your timetable.")
            st.rerun()
        else:
            st.error(result)


# ---------------------------------------------------------------------------
# One entry: card, edit form, delete confirmation
# ---------------------------------------------------------------------------

def render_card(entry, names, colors):
    """Show one timetable entry as a small card."""
    sid = str(entry.get("subject_id"))
    name = html.escape(names.get(sid, "(unknown subject)"))
    color = colors.get(sid, "#888888")  # grey if no usable colour

    start = parse_time(entry.get("start_time"))
    end = parse_time(entry.get("end_time"))
    if start is not None and end is not None:
        time_text = helpers.format_time(start) + " – " + helpers.format_time(end)
    else:
        time_text = "Time not set"

    lines = [html.escape(time_text)]
    if entry.get("room"):
        lines.append("Room: " + html.escape(str(entry["room"])))
    type_label = TYPE_LABELS.get(entry.get("entry_type"), "Class")
    lines.append(html.escape(type_label))

    details = ""
    for line in lines:
        details += '<div class="ss-card-caption">' + line + "</div>"

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;">'
        + name + "</span></div>" + details + "</div>",
        unsafe_allow_html=True,
    )


def render_edit_form(entry, names, active_ids):
    """Form for editing one existing entry. Starts with the saved values."""
    eid = str(entry["id"])
    current_subject = str(entry.get("subject_id"))

    # The subject list: active subjects, plus this entry's own subject
    # even if it has been archived since.
    options = list(active_ids)
    if current_subject not in options:
        options.insert(0, current_subject)

    day_now = entry.get("day_of_week")
    if not (isinstance(day_now, int) and day_now in DAY_NUMBERS):
        day_now = 0
    type_now = entry.get("entry_type")
    if type_now not in TYPE_VALUES:
        type_now = "class"
    start_now = parse_time(entry.get("start_time")) or DEFAULT_START
    end_now = parse_time(entry.get("end_time")) or DEFAULT_END

    with st.form("tt_edit_form_" + eid):
        subject_id = st.selectbox(
            "Subject *",
            options,
            index=options.index(current_subject),
            format_func=lambda sid: names.get(sid, "(unknown subject)"),
            key="tt_edit_subject_" + eid,
        )
        day = st.selectbox(
            "Day *",
            DAY_NUMBERS,
            index=day_now,
            format_func=helpers.weekday_name,
            key="tt_edit_day_" + eid,
        )
        start = st.time_input(
            "Start time *", value=start_now, step=timedelta(minutes=5),
            format=TIME_FORMAT, key="tt_edit_start_" + eid,
        )
        end = st.time_input(
            "End time *", value=end_now, step=timedelta(minutes=5),
            format=TIME_FORMAT, key="tt_edit_end_" + eid,
        )
        room = st.text_input(
            "Room (optional)", value=entry.get("room") or "",
            key="tt_edit_room_" + eid,
        )
        entry_type = st.selectbox(
            "Type *",
            TYPE_VALUES,
            index=TYPE_VALUES.index(type_now),
            format_func=lambda value: TYPE_LABELS[value],
            key="tt_edit_type_" + eid,
        )
        save = st.form_submit_button("Save changes", type="primary")
        cancel = st.form_submit_button("Cancel")

    if cancel:
        _clear_edit_state(eid)
        st.rerun()

    if not save:
        return

    room = room.strip()
    problem = check_entry(subject_id, start, end, room)
    if problem:
        st.error(problem)
        return

    changes = build_changes(entry, subject_id, day, start, end, room, entry_type)
    if not changes:
        st.info("No changes to save.")
        return

    ok, result = attempt(queries.update_timetable_entry, entry["id"], changes)
    if ok:
        _clear_edit_state(eid)
        _flash("success", "Timetable entry updated.")
        st.rerun()
    else:
        st.error(result)


def render_delete_confirmation(entry, names):
    """Ask 'are you sure?' before deleting an entry."""
    eid = str(entry["id"])
    name = names.get(str(entry.get("subject_id")), "this class")
    st.warning(
        "Delete this " + name + " entry from your timetable? "
        "This cannot be undone."
    )
    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Yes, delete", key="tt_yes_delete_" + eid, type="primary"):
            ok, result = attempt(queries.delete_timetable_entry, entry["id"])
            st.session_state.pop(CONFIRM_KEY, None)
            if ok:
                _flash("success", "Timetable entry deleted.")
            else:
                _flash("error", result)
            st.rerun()
    with no_col:
        if st.button("Cancel", key="tt_no_delete_" + eid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()


def render_entry(entry, names, colors, active_ids):
    """Card plus its buttons (or its edit form / delete confirmation)."""
    eid = str(entry["id"])

    render_card(entry, names, colors)

    if st.session_state.get(EDITING_KEY) == eid:
        render_edit_form(entry, names, active_ids)
        return

    if st.session_state.get(CONFIRM_KEY) == eid:
        render_delete_confirmation(entry, names)
        return

    edit_col, delete_col = st.columns(2)
    with edit_col:
        if st.button("✏️ Edit", key="tt_edit_btn_" + eid):
            st.session_state[EDITING_KEY] = eid
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()
    with delete_col:
        if st.button("🗑️ Delete", key="tt_delete_btn_" + eid):
            st.session_state[CONFIRM_KEY] = eid
            st.session_state.pop(EDITING_KEY, None)
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Timetable", icon="🗓️")

    ui.page_header(
        "Weekly timetable",
        "Your classes, labs and tutorials for each day of the week.",
    )
    _show_flash()

    # All subjects (including archived) so old entries still show a name.
    ok, subjects = attempt(queries.list_subjects, include_archived=True)
    if not ok:
        st.error(subjects)
        st.stop()

    ok, entries = attempt(queries.list_timetable_entries)
    if not ok:
        st.error(entries)
        st.stop()

    names, colors, active_ids = subject_lookups(subjects)

    render_add_form(active_ids, names, expanded=not entries)

    if not entries:
        ui.empty_state(
            "Your timetable is empty. Open 'Add a class' above to add your "
            "first one.",
            icon="🗓️",
        )
        return

    days = group_by_day(entries)
    today_number = helpers.today_in_zone().weekday()

    for number in DAY_NUMBERS:
        title = helpers.weekday_name(number)
        if number == today_number:
            title += " (today)"
        ui.section_title(title)

        if not days[number]:
            st.caption("Nothing scheduled.")
            continue

        for entry in days[number]:
            render_entry(entry, names, colors, active_ids)


main()

