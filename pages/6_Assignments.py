"""
pages/6_Assignments.py  (Batch 2I)

Assignments page: add, view, filter, edit, change status and delete
assignments. Each assignment belongs to one of your subjects.

Database access goes only through the existing functions in
database/queries.py:
    list_assignments, add_assignment, update_assignment, delete_assignment,
    list_subjects, get_or_create_user_settings

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own assignments.
queries.py also checks that the chosen subject really belongs to you.

What the database allows (migration 001):
    status    pending, in_progress, submitted   ("submitted" = completed)
    priority  low, medium, high
    due_date  a date (there is no due TIME column)
    marks     optional number from 0 to 9999.99

"Overdue" is not stored. It is worked out here: an assignment that is not
submitted and whose due date is before today (in the user's timezone,
Asia/Kolkata unless the settings say otherwise).

All assignments are loaded once and the filters are applied here in Python.
"""

import html
import math
import re
from datetime import date, datetime, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "asg_flash"             # (kind, message) shown once after an action
EDITING_KEY = "asg_editing"         # id of the assignment being edited
CONFIRM_KEY = "asg_confirm_delete"  # id of the assignment awaiting delete confirm
ADD_NONCE_KEY = "asg_add_nonce"     # changes after each add, to empty the form
EDIT_VERSION_KEY = "asg_edit_version"  # changes after each save/cancel, so the
                                       # next edit form starts with fresh keys

STATUS_VALUES = ["pending", "in_progress", "submitted"]
STATUS_LABELS = {
    "pending": "Pending",
    "in_progress": "In progress",
    "submitted": "Submitted",
}
STATUS_ICONS = {"pending": "🕒", "in_progress": "🛠️", "submitted": "✅"}
STATUS_COLORS = {
    "pending": "#D97706",
    "in_progress": "#2563EB",
    "submitted": "#16A34A",
}

PRIORITY_VALUES = ["low", "medium", "high"]
PRIORITY_LABELS = {"low": "Low", "medium": "Medium", "high": "High"}
PRIORITY_COLORS = {"low": "#6B7280", "medium": "#D97706", "high": "#DC2626"}

FILTER_VALUES = ["all", "pending", "in_progress", "submitted", "overdue"]
FILTER_LABELS = {
    "all": "All",
    "pending": "Pending",
    "in_progress": "In progress",
    "submitted": "Submitted",
    "overdue": "Overdue",
}

SORT_OPTIONS = ["Soonest due first", "Latest due first"]

# The order the groups appear in, with their heading and card colour.
CATEGORY_ORDER = ["overdue", "today", "upcoming", "submitted"]
CATEGORY_TITLES = {
    "overdue": "⚠️ Overdue",
    "today": "📌 Due today",
    "upcoming": "🗓️ Upcoming",
    "submitted": "✅ Submitted",
}
CATEGORY_COLORS = {
    "overdue": "#DC2626",
    "today": "#D97706",
    "upcoming": "#2563EB",
    "submitted": "#16A34A",
}

MAX_TITLE_LENGTH = 150
MAX_DESCRIPTION_LENGTH = 2000
DESCRIPTION_PREVIEW_LENGTH = 200
MAX_MARKS = 9999.99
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


def parse_date(value):
    """
    Turn a database date such as '2026-12-01' into a plain date, or None.
    A datetime is a kind of date in Python, so it is converted with .date()
    to make sure comparisons with today's date never mix the two types.
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _to_float(value):
    """A database number as a float, or None if there is none."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def marks_to_text(value):
    """Marks for display and for the form, e.g. 8.5 or 10 (never 10.0)."""
    number = _to_float(value)
    if number is None:
        return ""
    text = "{:.2f}".format(number).rstrip("0").rstrip(".")
    return text or "0"


def parse_marks(text):
    """
    Turn what the user typed into marks.
    Returns (value, error). An empty box means no marks: (None, None).
    """
    text = (text or "").strip()
    if not text:
        return None, None
    try:
        number = float(text)
    except ValueError:
        return None, "Marks must be a number, for example 8.5."
    if not math.isfinite(number):
        return None, "Marks must be a number, for example 8.5."
    if number < 0:
        return None, "Marks cannot be negative."
    if number > MAX_MARKS:
        return None, "Marks cannot be more than " + str(MAX_MARKS) + "."
    return round(number, 2), None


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


# ---------------------------------------------------------------------------
# Validation and building values (plain Python, no database)
# ---------------------------------------------------------------------------

def check_assignment(subject_id, title, description, day, priority, status):
    """Return an error message if the assignment is not acceptable."""
    if not subject_id:
        return "Please choose a subject."
    if not title:
        return "Please enter a title for the assignment."
    if len(title) > MAX_TITLE_LENGTH:
        return "The title must be at most " + str(MAX_TITLE_LENGTH) + " characters."
    if len(description) > MAX_DESCRIPTION_LENGTH:
        return (
            "The notes must be at most " + str(MAX_DESCRIPTION_LENGTH)
            + " characters."
        )
    if not isinstance(day, date):
        return "Please choose a due date."
    if priority not in PRIORITY_VALUES:
        return "Please choose a priority."
    if status not in STATUS_VALUES:
        return "Please choose a status."
    return None


def build_new_values(subject_id, title, description, day, priority, status, marks):
    """Values for a new assignment. Empty optional fields are left out."""
    values = {
        "subject_id": subject_id,
        "title": title,
        "due_date": day,
        "priority": priority,
        "status": status,
    }
    if description:
        values["description"] = description
    if marks is not None:
        values["marks"] = marks
    return values


def build_changes(assignment, subject_id, title, description, day,
                  priority, status, marks):
    """Only the fields the user actually changed, for update_assignment()."""
    changes = {}
    if subject_id != str(assignment.get("subject_id")):
        changes["subject_id"] = subject_id
    if title != (assignment.get("title") or ""):
        changes["title"] = title
    if description != (assignment.get("description") or "").strip():
        changes["description"] = description if description else None
    if day != parse_date(assignment.get("due_date")):
        changes["due_date"] = day
    if priority != assignment.get("priority"):
        changes["priority"] = priority
    if status != assignment.get("status"):
        changes["status"] = status
    old_marks = _to_float(assignment.get("marks"))
    if marks is None and old_marks is not None:
        changes["marks"] = None
    elif marks is not None and (old_marks is None or abs(marks - old_marks) > 0.0001):
        changes["marks"] = marks
    return changes

# ---------------------------------------------------------------------------
# Overdue / upcoming logic, filtering, sorting, grouping
# ---------------------------------------------------------------------------

def category_of(assignment, today):
    """One of: overdue, today, upcoming, submitted."""
    if assignment.get("status") == "submitted":
        return "submitted"
    day = parse_date(assignment.get("due_date"))
    if day is None:
        return "upcoming"
    if day < today:
        return "overdue"
    if day == today:
        return "today"
    return "upcoming"


def due_text(assignment, today):
    """Short text such as 'Due tomorrow' or 'Overdue by 3 days'."""
    day = parse_date(assignment.get("due_date"))
    if day is None:
        return "Due date unknown"
    difference = (day - today).days
    if assignment.get("status") == "submitted":
        return "Was due " + helpers.format_date(day)
    if difference == 0:
        return "Due today"
    if difference == 1:
        return "Due tomorrow"
    if difference > 1:
        return "Due in " + str(difference) + " days"
    late = -difference
    return "Overdue by " + str(late) + (" day" if late == 1 else " days")


def filter_assignments(assignments, status_filter, subject_id, today):
    """Keep the assignments that match the status and subject filters."""
    kept = []
    for assignment in assignments:
        if subject_id is not None and str(assignment.get("subject_id")) != subject_id:
            continue
        if status_filter == "overdue":
            if category_of(assignment, today) != "overdue":
                continue
        elif status_filter in STATUS_VALUES:
            if assignment.get("status") != status_filter:
                continue
        kept.append(assignment)
    return kept


def sort_by_due(assignments, latest_first):
    """
    Sort by due date, soonest first or latest first. Assignments whose date
    is missing or unreadable always stay at the bottom. Returns a new list;
    the original list is not changed.
    """
    dated = []
    undated = []
    for assignment in assignments:
        day = parse_date(assignment.get("due_date"))
        if day is None:
            undated.append(assignment)
        else:
            dated.append((day, assignment))
    dated.sort(key=lambda pair: pair[0], reverse=latest_first)
    return [assignment for _, assignment in dated] + undated


def group_by_category(assignments, today):
    """Return {category: [assignments]} for every category."""
    groups = {name: [] for name in CATEGORY_ORDER}
    for assignment in assignments:
        groups[category_of(assignment, today)].append(assignment)
    return groups


def summary_counts(assignments, today):
    """Counts for the top cards: overdue, due within 7 days, submitted."""
    overdue = 0
    soon = 0
    submitted = 0
    last_day = today + timedelta(days=6)
    for assignment in assignments:
        category = category_of(assignment, today)
        if category == "overdue":
            overdue += 1
        elif category == "submitted":
            submitted += 1
        else:
            day = parse_date(assignment.get("due_date"))
            if day is not None and day <= last_day:
                soon += 1
    return overdue, soon, submitted


def _clear_edit_state(assignment_id=None):
    """
    Stop editing. The edit form's widget keys include a version number, so
    raising the version gives the next edit form brand-new keys (with the
    saved values). Widget keys are never touched here, because this runs
    after the form's widgets already exist and Streamlit does not allow that.
    assignment_id is accepted only to keep the old call style.
    """
    st.session_state.pop(EDITING_KEY, None)
    st.session_state[EDIT_VERSION_KEY] = (
        int(st.session_state.get(EDIT_VERSION_KEY, 0)) + 1
    )


def change_status(assignment, new_status):
    """Save a new status for an assignment, then refresh the page."""
    ok, result = attempt(
        queries.update_assignment, assignment["id"], {"status": new_status}
    )
    if ok:
        _flash("success", "Marked as " + STATUS_LABELS[new_status].lower() + ".")
    else:
        _flash("error", result)
    st.rerun()


# ---------------------------------------------------------------------------
# Summary and filters
# ---------------------------------------------------------------------------

def render_summary(assignments, today):
    """Three small cards: overdue, due within 7 days, submitted."""
    overdue, soon, submitted = summary_counts(assignments, today)
    ui.metric_row(
        [
            ("Overdue", str(overdue), "Not submitted, past the due date"),
            ("Due in 7 days", str(soon), "Today and the next 6 days"),
            ("Submitted", str(submitted), "Completed"),
        ]
    )


def render_filters(subject_ids, names):
    """Status, subject and sort choices. Returns (status, subject_id, latest_first)."""
    # If the chosen subject no longer has assignments, forget the choice
    # (otherwise Streamlit would complain about a value that is not in the list).
    subject_options = [None] + subject_ids
    if st.session_state.get("asg_filter_subject") not in subject_options:
        st.session_state.pop("asg_filter_subject", None)

    col_status, col_subject, col_sort = st.columns(3)
    with col_status:
        status_filter = st.selectbox(
            "Show",
            FILTER_VALUES,
            format_func=lambda value: FILTER_LABELS[value],
            key="asg_filter_status",
        )
    with col_subject:
        subject_id = st.selectbox(
            "Subject",
            subject_options,
            format_func=lambda sid: (
                "All subjects" if sid is None else names.get(sid, "(unknown subject)")
            ),
            key="asg_filter_subject",
        )
    with col_sort:
        sort_choice = st.selectbox("Sort", SORT_OPTIONS, key="asg_filter_sort")
    return status_filter, subject_id, sort_choice == SORT_OPTIONS[1]


# ---------------------------------------------------------------------------
# Add form
# ---------------------------------------------------------------------------

def render_add_form(active_ids, names, today, expanded):
    """Form for adding a new assignment."""
    nonce = str(st.session_state.get(ADD_NONCE_KEY, 0))
    with st.expander("➕ Add an assignment", expanded=expanded):
        if not active_ids:
            st.info(
                "You need at least one active subject before you can add "
                "an assignment."
            )
            st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
            return

        # Forget a remembered subject that is no longer active (archived).
        if st.session_state.get("asg_add_subject_" + nonce) not in active_ids:
            st.session_state.pop("asg_add_subject_" + nonce, None)

        with st.form("asg_add_form"):
            subject_id = st.selectbox(
                "Subject *",
                active_ids,
                format_func=lambda sid: names.get(sid, "(unknown subject)"),
                key="asg_add_subject_" + nonce,
            )
            title = st.text_input(
                "Title *",
                placeholder="e.g. Lab report 3",
                key="asg_add_title_" + nonce,
            )
            description = st.text_area(
                "Notes (optional)", key="asg_add_notes_" + nonce
            )
            day = st.date_input(
                "Due date *", value=today, min_value=MIN_DATE, max_value=MAX_DATE,
                key="asg_add_date_" + nonce,
            )
            priority = st.selectbox(
                "Priority *",
                PRIORITY_VALUES,
                index=PRIORITY_VALUES.index("medium"),
                format_func=lambda value: PRIORITY_LABELS[value],
                key="asg_add_priority_" + nonce,
            )
            status = st.selectbox(
                "Status *",
                STATUS_VALUES,
                format_func=lambda value: STATUS_LABELS[value],
                key="asg_add_status_" + nonce,
            )
            marks_text = st.text_input(
                "Marks (optional)", placeholder="e.g. 8.5",
                key="asg_add_marks_" + nonce,
            )
            submitted = st.form_submit_button("Add assignment", type="primary")

        if not submitted:
            return

        title = title.strip()
        description = description.strip()
        problem = check_assignment(
            subject_id, title, description, day, priority, status
        )
        marks, marks_problem = parse_marks(marks_text)
        problem = problem or marks_problem
        if problem:
            st.error(problem)
            return

        values = build_new_values(
            subject_id, title, description, day, priority, status, marks
        )
        ok, result = attempt(queries.add_assignment, values)
        if ok:
            st.session_state[ADD_NONCE_KEY] = int(nonce) + 1
            _flash("success", "Assignment added.")
            st.rerun()
        else:
            st.error(result)


# ---------------------------------------------------------------------------
# One assignment: card, edit form, delete confirmation
# ---------------------------------------------------------------------------

def render_card(assignment, names, colors, today):
    """Show one assignment as a small card."""
    sid = str(assignment.get("subject_id"))
    subject_name = html.escape(names.get(sid, "(unknown subject)"))
    subject_color = colors.get(sid, "#888888")  # grey if no usable colour
    title = html.escape(assignment.get("title") or "(no title)")

    category = category_of(assignment, today)
    card_color = CATEGORY_COLORS[category]

    day = parse_date(assignment.get("due_date"))
    date_text = helpers.format_date(day) if day is not None else "Date unknown"
    due_line = "📅 " + html.escape(date_text) + " · "
    relative = html.escape(due_text(assignment, today))
    if category == "overdue":
        due_line += '<span style="color:#DC2626;font-weight:600;">' + relative + "</span>"
    elif category == "today":
        due_line += '<span style="color:#D97706;font-weight:600;">' + relative + "</span>"
    else:
        due_line += relative

    status = assignment.get("status")
    if status not in STATUS_VALUES:
        status = "pending"
    priority = assignment.get("priority")
    if priority not in PRIORITY_VALUES:
        priority = "medium"
    badges = (
        '<span style="color:' + STATUS_COLORS[status] + ';font-weight:600;">'
        + STATUS_ICONS[status] + " " + STATUS_LABELS[status] + "</span>"
        + ' · <span style="color:' + PRIORITY_COLORS[priority] + ';">'
        + PRIORITY_LABELS[priority] + " priority</span>"
    )
    marks = marks_to_text(assignment.get("marks"))
    if marks:
        badges += " · Marks: " + html.escape(marks)

    notes = ""
    description = assignment.get("description")
    if description:
        text = str(description)
        if len(text) > DESCRIPTION_PREVIEW_LENGTH:
            text = text[:DESCRIPTION_PREVIEW_LENGTH].rstrip() + "…"
        notes = (
            '<div class="ss-card-caption">'
            + html.escape(text).replace("\n", "<br>") + "</div>"
        )

    st.markdown(
        '<div class="ss-card" style="border-left:4px solid ' + card_color + ';">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + subject_color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;">' + title + "</span></div>"
        '<div class="ss-card-caption">' + subject_name + "</div>"
        '<div class="ss-card-caption">' + due_line + "</div>"
        '<div class="ss-card-caption">' + badges + "</div>"
        + notes
        + "</div>",
        unsafe_allow_html=True,
    )


def render_edit_form(assignment, active_ids, names, today):
    """Form for changing every field of one assignment."""
    aid = str(assignment["id"])
    # Widget keys carry the version so they are fresh after every save/cancel.
    suffix = aid + "_" + str(st.session_state.get(EDIT_VERSION_KEY, 0))
    current_sid = str(assignment.get("subject_id"))

    # An archived subject stays selectable so the assignment can keep it.
    subject_options = list(active_ids)
    if current_sid not in subject_options:
        subject_options.append(current_sid)

    current_day = parse_date(assignment.get("due_date")) or today
    priority_now = assignment.get("priority")
    if priority_now not in PRIORITY_VALUES:
        priority_now = "medium"
    status_now = assignment.get("status")
    if status_now not in STATUS_VALUES:
        status_now = "pending"

    with st.form("asg_edit_form_" + suffix):
        subject_id = st.selectbox(
            "Subject *",
            subject_options,
            index=subject_options.index(current_sid),
            format_func=lambda sid: names.get(sid, "(unknown subject)"),
            key="asg_edit_subject_" + suffix,
        )
        title = st.text_input(
            "Title *", value=assignment.get("title") or "",
            key="asg_edit_title_" + suffix,
        )
        description = st.text_area(
            "Notes (optional)", value=assignment.get("description") or "",
            key="asg_edit_notes_" + suffix,
        )
        day = st.date_input(
            "Due date *", value=current_day,
            min_value=min(MIN_DATE, current_day),
            max_value=max(MAX_DATE, current_day),
            key="asg_edit_date_" + suffix,
        )
        priority = st.selectbox(
            "Priority *",
            PRIORITY_VALUES,
            index=PRIORITY_VALUES.index(priority_now),
            format_func=lambda value: PRIORITY_LABELS[value],
            key="asg_edit_priority_" + suffix,
        )
        status = st.selectbox(
            "Status *",
            STATUS_VALUES,
            index=STATUS_VALUES.index(status_now),
            format_func=lambda value: STATUS_LABELS[value],
            key="asg_edit_status_" + suffix,
        )
        marks_text = st.text_input(
            "Marks (optional)", value=marks_to_text(assignment.get("marks")),
            key="asg_edit_marks_" + suffix,
        )
        save = st.form_submit_button("Save changes", type="primary")
        cancel = st.form_submit_button("Cancel")

    if cancel:
        _clear_edit_state(aid)
        st.rerun()

    if not save:
        return

    title = title.strip()
    description = description.strip()
    problem = check_assignment(
        subject_id, title, description, day, priority, status
    )
    marks, marks_problem = parse_marks(marks_text)
    problem = problem or marks_problem
    if problem:
        st.error(problem)
        return

    changes = build_changes(
        assignment, subject_id, title, description, day, priority, status, marks
    )
    if not changes:
        st.info("No changes to save.")
        return

    ok, result = attempt(queries.update_assignment, assignment["id"], changes)
    if ok:
        _clear_edit_state(aid)
        _flash("success", "Assignment updated.")
        st.rerun()
    else:
        st.error(result)
def render_delete_confirmation(assignment):
    """Ask 'are you sure?' before deleting an assignment."""
    aid = str(assignment["id"])
    # The card just above already shows which assignment this is. The title
    # is not repeated here, because st.warning would read it as Markdown.
    st.warning("Delete this assignment? This cannot be undone.")
    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Yes, delete", key="asg_yes_delete_" + aid, type="primary"):
            ok, result = attempt(queries.delete_assignment, assignment["id"])
            st.session_state.pop(CONFIRM_KEY, None)
            if ok:
                _flash("success", "Assignment deleted.")
            else:
                _flash("error", result)
            st.rerun()
    with no_col:
        if st.button("Cancel", key="asg_no_delete_" + aid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()


def render_assignment(assignment, active_ids, names, colors, today):
    """Card plus its buttons (or its edit form / delete confirmation)."""
    aid = str(assignment["id"])

    render_card(assignment, names, colors, today)

    if st.session_state.get(EDITING_KEY) == aid:
        render_edit_form(assignment, active_ids, names, today)
        return

    if st.session_state.get(CONFIRM_KEY) == aid:
        render_delete_confirmation(assignment)
        return

    status = assignment.get("status")
    status_col, edit_col, delete_col = st.columns(3)
    with status_col:
        if status == "submitted":
            if st.button("↩️ Reopen", key="asg_reopen_btn_" + aid):
                change_status(assignment, "pending")
        elif status == "in_progress":
            if st.button("✅ Submitted", key="asg_submit_btn_" + aid):
                change_status(assignment, "submitted")
        else:
            if st.button("🛠️ Start", key="asg_start_btn_" + aid):
                change_status(assignment, "in_progress")
    with edit_col:
        if st.button("✏️ Edit", key="asg_edit_btn_" + aid):
            st.session_state[EDITING_KEY] = aid
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()
    with delete_col:
        if st.button("🗑️ Delete", key="asg_delete_btn_" + aid):
            st.session_state[CONFIRM_KEY] = aid
            st.session_state.pop(EDITING_KEY, None)
            st.rerun()

    # A pending assignment can also be marked submitted straight away.
    if status == "pending":
        if st.button("✅ Mark as submitted", key="asg_submit_now_btn_" + aid):
            change_status(assignment, "submitted")


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

def render_list(assignments, active_ids, names, colors, today):
    """Filters, then the assignments grouped by overdue / today / upcoming."""
    ui.section_title("Your assignments")

    if not assignments:
        ui.empty_state(
            "No assignments yet. Open 'Add an assignment' above to add "
            "your first one.",
            icon="📝",
        )
        return

    # Only subjects that have assignments are offered in the filter.
    used = {str(a.get("subject_id")) for a in assignments}
    seen = [sid for sid in names if sid in used]

    status_filter, subject_id, latest_first = render_filters(seen, names)

    filtered = filter_assignments(assignments, status_filter, subject_id, today)
    if not filtered:
        ui.empty_state("No assignments match this filter.", icon="🔎")
        return

    st.caption(str(len(filtered)) + " assignment(s)")

    groups = group_by_category(sort_by_due(filtered, latest_first), today)
    for category in CATEGORY_ORDER:
        items = groups[category]
        if not items:
            continue
        ui.section_title(CATEGORY_TITLES[category] + " (" + str(len(items)) + ")")
        for assignment in items:
            render_assignment(assignment, active_ids, names, colors, today)
            st.divider()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Assignments", icon="📝")

    ui.page_header(
        "Assignments",
        "Keep track of what is due and what you have submitted.",
    )
    _show_flash()

    tz_name = load_timezone()
    today = helpers.today_in_zone(tz_name)

    # All subjects (including archived) so old assignments still show a name.
    ok, subjects = attempt(queries.list_subjects, include_archived=True)
    if not ok:
        st.error(subjects)
        st.stop()
    names, colors, active_ids = subject_lookups(subjects)

    ok, assignments = attempt(queries.list_assignments)
    if not ok:
        st.error(assignments)
        st.stop()

    render_summary(assignments, today)
    render_add_form(active_ids, names, today, expanded=not assignments)
    render_list(assignments, active_ids, names, colors, today)


main()      
