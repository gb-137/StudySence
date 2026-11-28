"""
pages/1_Subjects.py  (Batch 2D)

Subjects page: list, add, edit, archive/restore and delete subjects.

Database access goes only through the existing functions in
database/queries.py:
    list_subjects, add_subject, update_subject,
    archive_subject, unarchive_subject, delete_subject,
    count_subject_dependents, describe_dependents

A subject can only be deleted when nothing uses it. Otherwise the page
lists what uses it and recommends Archive, which keeps all history.

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own subjects.
"""

import html
import re

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "subj_flash"            # (kind, message) shown once after an action
EDITING_KEY = "subj_editing"        # id of the subject being edited
CONFIRM_KEY = "subj_confirm_delete"  # id of the subject awaiting delete confirm
ADD_NONCE_KEY = "subj_add_nonce"    # changes after each add, to empty the form

DEFAULT_COLOR = "#4F46E5"
DEFAULT_TARGET = 75.0
MAX_NAME_LENGTH = 100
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


def attempt(func, *args):
    """
    Run a database function safely.
    Returns (True, result) or (False, error_message).
    If the login has gone, the user is logged out and the page restarts.
    """
    try:
        return True, func(*args)
    except NotLoggedInError:
        auth.logout()
        st.rerun()
    except (DatabaseError, ValueError) as error:
        return False, str(error)


def _to_float(value, default):
    """Convert a database value to a float, or use the default."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _number(value):
    """Send whole numbers as int (75.0 becomes 75), others as float."""
    if float(value).is_integer():
        return int(value)
    return float(value)


def _minutes_text(minutes):
    """Show minutes as hours and minutes, e.g. 90 -> '1 h 30 min'."""
    minutes = int(minutes)
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return str(hours) + " h " + str(rest) + " min"
    if hours:
        return str(hours) + " h"
    return str(rest) + " min"


def _shown_color(subject):
    """The colour to show in the edit form for this subject."""
    color = subject.get("color")
    if isinstance(color, str) and HEX_COLOR.match(color):
        return color
    return DEFAULT_COLOR


def _shown_target(subject):
    """The attendance target to show in the edit form (0 to 100)."""
    value = _to_float(subject.get("target_attendance"), DEFAULT_TARGET)
    return min(max(value, 0.0), 100.0)


def _shown_goal(subject):
    """The weekly goal in minutes to show in the edit form."""
    value = _to_float(subject.get("weekly_goal_minutes"), 0)
    return max(int(value), 0)


def check_name(name):
    """Return an error message if the name is not acceptable, else None."""
    if not name:
        return "Please enter a subject name."
    if len(name) > MAX_NAME_LENGTH:
        return "The name must be at most " + str(MAX_NAME_LENGTH) + " characters."
    return None


def build_new_values(name, code, teacher, color, target, goal):
    """Values for a new subject. Empty optional fields are left out."""
    values = {
        "name": name,
        "color": color,
        "target_attendance": _number(target),
    }
    if code:
        values["code"] = code
    if teacher:
        values["teacher"] = teacher
    if goal > 0:
        values["weekly_goal_minutes"] = int(goal)
    return values


def build_changes(subject, name, code, teacher, color, target, goal):
    """Only the fields the user actually changed, for update_subject()."""
    changes = {}
    if name != (subject.get("name") or ""):
        changes["name"] = name
    if code != (subject.get("code") or ""):
        changes["code"] = code if code else None
    if teacher != (subject.get("teacher") or ""):
        changes["teacher"] = teacher if teacher else None
    if color.lower() != _shown_color(subject).lower():
        changes["color"] = color
    if float(target) != _shown_target(subject):
        changes["target_attendance"] = _number(target)
    if int(goal) != _shown_goal(subject):
        changes["weekly_goal_minutes"] = int(goal)
    return changes


def _clear_edit_state(subject_id):
    """Stop editing and forget the edit form's typed values."""
    st.session_state.pop(EDITING_KEY, None)
    for prefix in (
        "edit_name_", "edit_code_", "edit_teacher_",
        "edit_color_", "edit_target_", "edit_goal_",
    ):
        st.session_state.pop(prefix + str(subject_id), None)


# ---------------------------------------------------------------------------
# Add form
# ---------------------------------------------------------------------------

def render_add_form(expanded):
    """Form for adding a new subject."""
    nonce = st.session_state.get(ADD_NONCE_KEY, 0)
    with st.expander("➕ Add a subject", expanded=expanded):
        with st.form("add_subject_form"):
            name = st.text_input(
                "Subject name *",
                placeholder="e.g. Engineering Mathematics",
                key="add_name_" + str(nonce),
            )
            code = st.text_input(
                "Subject code (optional)",
                placeholder="e.g. MAT101",
                key="add_code_" + str(nonce),
            )
            teacher = st.text_input(
                "Teacher (optional)", key="add_teacher_" + str(nonce)
            )
            color = st.color_picker(
                "Colour", value=DEFAULT_COLOR, key="add_color_" + str(nonce)
            )
            target = st.number_input(
                "Attendance target (%)",
                min_value=0.0,
                max_value=100.0,
                value=DEFAULT_TARGET,
                step=1.0,
                key="add_target_" + str(nonce),
            )
            goal = st.number_input(
                "Weekly study goal (minutes, 0 = none)",
                min_value=0,
                value=0,
                step=30,
                key="add_goal_" + str(nonce),
            )
            submitted = st.form_submit_button("Add subject", type="primary")

        if not submitted:
            return

        name = name.strip()
        problem = check_name(name)
        if problem:
            st.error(problem)
            return

        values = build_new_values(
            name, code.strip(), teacher.strip(), color, target, goal
        )
        ok, result = attempt(queries.add_subject, values)
        if ok:
            st.session_state[ADD_NONCE_KEY] = nonce + 1
            _flash("success", "Subject '" + name + "' was added.")
            st.rerun()
        else:
            st.error(result)


# ---------------------------------------------------------------------------
# One subject: card, edit form, delete confirmation
# ---------------------------------------------------------------------------

def render_card(subject):
    """Show one subject as a small card."""
    color = subject.get("color")
    if not (isinstance(color, str) and HEX_COLOR.match(color)):
        color = "#888888"  # safe grey if the stored colour is unusable

    name = html.escape(subject.get("name") or "(no name)")
    archived = ""
    if subject.get("is_archived"):
        archived = ' <span style="opacity:0.6">(archived)</span>'

    lines = []
    who = []
    if subject.get("code"):
        who.append(html.escape(str(subject["code"])))
    if subject.get("teacher"):
        who.append(html.escape(str(subject["teacher"])))
    if who:
        lines.append(" · ".join(who))
    if subject.get("target_attendance") is not None:
        target = _to_float(subject.get("target_attendance"), DEFAULT_TARGET)
        lines.append("Attendance target: " + html.escape(str(_number(target))) + "%")
    goal = _shown_goal(subject)
    if goal > 0:
        lines.append("Weekly study goal: " + html.escape(_minutes_text(goal)))

    details = ""
    for line in lines:
        details += '<div class="ss-card-caption">' + line + "</div>"

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;">'
        + name + archived + "</span></div>" + details + "</div>",
        unsafe_allow_html=True,
    )


def render_edit_form(subject):
    """Form for editing one existing subject."""
    sid = str(subject["id"])
    with st.form("edit_form_" + sid):
        name = st.text_input(
            "Subject name *",
            value=subject.get("name") or "",
            key="edit_name_" + sid,
        )
        code = st.text_input(
            "Subject code",
            value=subject.get("code") or "",
            key="edit_code_" + sid,
        )
        teacher = st.text_input(
            "Teacher",
            value=subject.get("teacher") or "",
            key="edit_teacher_" + sid,
        )
        color = st.color_picker(
            "Colour", value=_shown_color(subject), key="edit_color_" + sid
        )
        target = st.number_input(
            "Attendance target (%)",
            min_value=0.0,
            max_value=100.0,
            value=_shown_target(subject),
            step=1.0,
            key="edit_target_" + sid,
        )
        goal = st.number_input(
            "Weekly study goal (minutes, 0 = none)",
            min_value=0,
            value=_shown_goal(subject),
            step=30,
            key="edit_goal_" + sid,
        )
        save = st.form_submit_button("Save changes", type="primary")
        cancel = st.form_submit_button("Cancel")

    if cancel:
        _clear_edit_state(sid)
        st.rerun()

    if not save:
        return

    name = name.strip()
    problem = check_name(name)
    if problem:
        st.error(problem)
        return

    changes = build_changes(
        subject, name, code.strip(), teacher.strip(), color, target, goal
    )
    if not changes:
        st.info("No changes to save.")
        return

    ok, result = attempt(queries.update_subject, subject["id"], changes)
    if ok:
        _clear_edit_state(sid)
        _flash("success", "Subject '" + name + "' was updated.")
        st.rerun()
    else:
        st.error(result)


def render_delete_confirmation(subject):
    """
    Show what still uses the subject. Deleting is offered only when
    nothing does; otherwise the page recommends Archive instead.
    """
    sid = str(subject["id"])
    name = subject.get("name") or "this subject"
    is_archived = bool(subject.get("is_archived"))

    ok, counts = attempt(queries.count_subject_dependents, subject["id"])
    if not ok:
        # If we cannot check, we do not offer to delete.
        st.error(counts)
        if st.button("Close", key="close_delete_" + sid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()
        return

    used_by = queries.describe_dependents(counts)

    if used_by:
        st.warning(
            "'" + name + "' cannot be deleted because it is still used by:"
        )
        for part in used_by:
            st.markdown("- " + part)
        if is_archived:
            st.info(
                "This subject is already archived, so its history is kept. "
                "Keep it archived."
            )
        else:
            st.info(
                "Archive it instead. It is hidden from your lists, and all "
                "its sessions, plans, attendance, assignments and Analytics "
                "history are kept. You can restore it any time."
            )
        archive_col, close_col = st.columns(2)
        with archive_col:
            if not is_archived and st.button(
                "📦 Archive instead", key="archive_instead_" + sid,
                type="primary",
            ):
                ok, result = attempt(queries.archive_subject, subject["id"])
                st.session_state.pop(CONFIRM_KEY, None)
                if ok:
                    _flash("success", "Subject archived. Its history is kept.")
                else:
                    _flash("error", result)
                st.rerun()
        with close_col:
            if st.button("Close", key="close_delete_" + sid):
                st.session_state.pop(CONFIRM_KEY, None)
                st.rerun()
        return

    st.warning(
        "Delete '" + name + "'? Nothing uses it, but this cannot be undone."
    )
    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Yes, delete", key="yes_delete_" + sid, type="primary"):
            ok, result = attempt(queries.delete_subject, subject["id"])
            st.session_state.pop(CONFIRM_KEY, None)
            if ok:
                _flash("success", "Subject '" + name + "' was deleted.")
            else:
                _flash("error", result)
            st.rerun()
    with no_col:
        if st.button("Cancel", key="no_delete_" + sid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()


def render_subject(subject):
    """Card plus its buttons (or its edit form / delete confirmation)."""
    sid = str(subject["id"])
    is_archived = bool(subject.get("is_archived"))

    render_card(subject)

    if st.session_state.get(EDITING_KEY) == sid:
        render_edit_form(subject)
        return

    if st.session_state.get(CONFIRM_KEY) == sid:
        render_delete_confirmation(subject)
        return

    edit_col, archive_col, delete_col = st.columns(3)

    with edit_col:
        if st.button("✏️ Edit", key="edit_btn_" + sid):
            st.session_state[EDITING_KEY] = sid
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()

    with archive_col:
        if is_archived:
            if st.button("♻️ Restore", key="restore_btn_" + sid):
                ok, result = attempt(queries.unarchive_subject, subject["id"])
                if ok:
                    _flash("success", "Subject restored.")
                else:
                    _flash("error", result)
                st.rerun()
        else:
            if st.button("📦 Archive", key="archive_btn_" + sid):
                ok, result = attempt(queries.archive_subject, subject["id"])
                if ok:
                    _flash("success", "Subject archived. Its history is kept.")
                else:
                    _flash("error", result)
                st.rerun()

    with delete_col:
        if st.button("🗑️ Delete", key="delete_btn_" + sid):
            st.session_state[CONFIRM_KEY] = sid
            st.session_state.pop(EDITING_KEY, None)
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    # The returned user id is not needed because queries.py never takes it.
    ui.page_setup("Subjects", icon="📚")

    ui.page_header("Subjects", "Add and manage the subjects you study.")
    _show_flash()

    show_archived = st.checkbox("Show archived subjects", key="subj_show_archived")

    ok, result = attempt(queries.list_subjects, show_archived)
    if not ok:
        st.error(result)
        st.stop()
    subjects = result

    render_add_form(expanded=not subjects)

    ui.section_title("Your subjects")
    if not subjects:
        ui.empty_state(
    "No subjects yet. Open 'Add a subject' above to create your first one.")
        return

    for subject in subjects:
        render_subject(subject)
        st.divider()


main()
