"""
pages/5_Attendance.py  (Batch 2H)

Attendance page: mark attendance, see subject-wise percentages, browse and
filter the history, change a status and delete a wrong record.

Database access goes only through the existing functions in
database/queries.py:
    list_attendance, set_attendance, delete_attendance, list_subjects,
    get_or_create_user_settings

No user_id is ever sent. The database fills it in from the login, and
Row Level Security means each user only sees their own records.

The table allows ONE record per subject per date. set_attendance() either
creates the record or changes the status of the one that already exists,
so marking the same subject and date twice never creates a duplicate.

Statuses (same as the database): present, absent, cancelled.
Attendance % = present / (present + absent) x 100.
Cancelled classes are not counted either way.

All records are loaded once (a student has only a few hundred), and the
history filters are applied here in Python. "Today" is worked out in the
user's timezone (Asia/Kolkata unless the settings say otherwise).
"""

import html
import re
from datetime import date, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
from database.queries import DatabaseError
from utils import auth, helpers, ui

# Keys used in st.session_state by this page.
FLASH_KEY = "att_flash"             # (kind, message) shown once after an action
EDITING_KEY = "att_editing"         # id of the record being edited
CONFIRM_KEY = "att_confirm_delete"  # id of the record awaiting delete confirm
ADD_NONCE_KEY = "att_add_nonce"     # changes after each save, to empty the form
SHOW_KEY = "att_show_count"         # how many history rows are shown

STATUS_VALUES = ["present", "absent", "cancelled"]
STATUS_LABELS = {
    "present": "Present",
    "absent": "Absent",
    "cancelled": "Class cancelled",
}
STATUS_ICONS = {"present": "✅", "absent": "❌", "cancelled": "🚫"}
STATUS_COLORS = {"present": "#16A34A", "absent": "#DC2626", "cancelled": "#6B7280"}

PERIOD_OPTIONS = [
    "Last 30 days", "This week", "This month", "All dates", "Custom range",
]

GOOD_COLOR = "#16A34A"
BAD_COLOR = "#DC2626"
NEUTRAL_COLOR = "#6B7280"
DEFAULT_TARGET = 75
PAGE_SIZE = 30
MIN_DATE = date(2000, 1, 1)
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
    """Turn a database date such as '2026-12-01' into a date, or None."""
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _target_of(subject):
    """The subject's attendance target (0 to 100), or the default."""
    try:
        value = int(float(subject.get("target_attendance")))
    except (TypeError, ValueError):
        return DEFAULT_TARGET
    return min(max(value, 0), 100)


def _plural(number, word):
    """'1 class' or '3 classes'."""
    return str(number) + " " + word + ("" if number == 1 else "es")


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
# Attendance calculations (plain Python, no database)
# ---------------------------------------------------------------------------

def count_statuses(records):
    """Return {'present': n, 'absent': n, 'cancelled': n} for the records."""
    counts = {"present": 0, "absent": 0, "cancelled": 0}
    for record in records:
        status = record.get("status")
        if status in counts:
            counts[status] += 1
    return counts


def percentage(present, absent):
    """Attendance %, or None if no class has been counted yet."""
    held = present + absent
    if held == 0:
        return None
    return present * 100.0 / held


def percent_text(value):
    """Show a percentage such as '82.5%', or a dash when there is none."""
    if value is None:
        return "–"
    return "{:.1f}%".format(value)


def advice(present, held, target):
    """
    One sentence telling the student where they stand against the target.
    Uses whole-number arithmetic so there are no rounding surprises.
    """
    if held == 0:
        return "No classes counted yet."
    if target <= 0:
        return "No minimum attendance is set for this subject."
    if present * 100 >= target * held:
        spare = (present * 100 - target * held) // target
        if spare <= 0:
            return "Right on target. Try not to miss the next class."
        return (
            "You can miss " + _plural(spare, "class")
            + " and still stay at or above " + str(target) + "%."
        )
    if target >= 100:
        return "A target of 100% cannot be reached after an absence."
    needed = -(-(target * held - 100 * present) // (100 - target))  # round up
    return (
        "Attend the next " + _plural(needed, "class")
        + " in a row to reach " + str(target) + "%."
    )


def build_lookup(records):
    """{(subject_id, date): record} so we can spot an existing record."""
    lookup = {}
    for record in records:
        key = (str(record.get("subject_id")), parse_date(record.get("class_date")))
        lookup[key] = record
    return lookup


def date_range_for(period, today):
    """
    The (date_from, date_to) pair for a ready-made period.
    None means "no limit on that side".
    """
    if period == "Last 30 days":
        return today - timedelta(days=29), today
    if period == "This week":
        return helpers.start_of_week(today), today
    if period == "This month":
        return today.replace(day=1), today
    return None, None  # "All dates"


def filter_records(records, subject_id, date_from, date_to):
    """Keep only the records for one subject and/or inside a date range."""
    kept = []
    for record in records:
        if subject_id is not None and str(record.get("subject_id")) != subject_id:
            continue
        if date_from is not None or date_to is not None:
            day = parse_date(record.get("class_date"))
            if day is None:
                continue
            if date_from is not None and day < date_from:
                continue
            if date_to is not None and day > date_to:
                continue
        kept.append(record)
    return kept


def check_mark(subject_id, day, status, today):
    """Return an error message if the attendance entry is not acceptable."""
    if not subject_id:
        return "Please choose a subject."
    if not isinstance(day, date):
        return "Please choose a date."
    if day > today:
        return "You cannot mark attendance for a future date."
    if status not in STATUS_VALUES:
        return "Please choose a status."
    return None


def _clear_edit_state(record_id):
    """Stop editing and forget the edit form's typed value."""
    st.session_state.pop(EDITING_KEY, None)
    st.session_state.pop("att_edit_status_" + str(record_id), None)


# ---------------------------------------------------------------------------
# Mark attendance
# ---------------------------------------------------------------------------

def render_mark_form(active_ids, names, today, lookup, expanded):
    """Form for marking attendance for one subject on one date."""
    nonce = str(st.session_state.get(ADD_NONCE_KEY, 0))
    with st.expander("➕ Mark attendance", expanded=expanded):
        if not active_ids:
            st.info("You need at least one active subject before you can mark attendance.")
            st.page_link("pages/1_Subjects.py", label="Go to Subjects", icon="📚")
            return

        with st.form("att_mark_form"):
            subject_id = st.selectbox(
                "Subject *",
                active_ids,
                format_func=lambda sid: names.get(sid, "(unknown subject)"),
                key="att_add_subject_" + nonce,
            )
            day = st.date_input(
                "Date *", value=today, min_value=MIN_DATE, max_value=today,
                key="att_add_date_" + nonce,
            )
            status = st.radio(
                "Status *",
                STATUS_VALUES,
                format_func=lambda value: (
                    STATUS_ICONS[value] + " " + STATUS_LABELS[value]
                ),
                horizontal=True,
                key="att_add_status_" + nonce,
            )
            submitted = st.form_submit_button("Save attendance", type="primary")

        st.caption(
            "One record per subject per day. Saving the same subject and "
            "date again changes the existing record."
        )

        if not submitted:
            return

        problem = check_mark(subject_id, day, status, today)
        if problem:
            st.error(problem)
            return

        existing = lookup.get((str(subject_id), day))
        if existing and existing.get("status") == status:
            st.info(
                "That day is already marked as "
                + STATUS_LABELS[status].lower() + ". Nothing was changed."
            )
            return

        ok, result = attempt(queries.set_attendance, subject_id, day, status)
        if not ok:
            st.error(result)
            return

        if existing:
            old = STATUS_LABELS.get(existing.get("status"), "an earlier status")
            message = (
                "That day was already marked (" + old.lower()
                + "). It is now " + STATUS_LABELS[status].lower() + "."
            )
        else:
            message = "Attendance saved."
        st.session_state[ADD_NONCE_KEY] = int(nonce) + 1
        _flash("success", message)
        st.rerun()


# ---------------------------------------------------------------------------
# Subject-wise summary
# ---------------------------------------------------------------------------

def render_subject_summary(subject, records):
    """One card for one subject: percentage, counts, target and advice."""
    counts = count_statuses(records)
    present = counts["present"]
    absent = counts["absent"]
    held = present + absent
    target = _target_of(subject)
    pct = percentage(present, absent)

    if pct is None:
        bar_color = NEUTRAL_COLOR
        width = 0.0
    else:
        bar_color = GOOD_COLOR if present * 100 >= target * held else BAD_COLOR
        width = min(max(pct, 0.0), 100.0)

    color = subject.get("color")
    if not (isinstance(color, str) and HEX_COLOR.match(color)):
        color = "#888888"
    name = html.escape(subject.get("name") or "(no name)")
    if subject.get("is_archived"):
        name += ' <span style="opacity:0.6">(archived)</span>'

    detail = (
        str(present) + " attended · " + str(absent) + " missed · "
        + str(counts["cancelled"]) + " cancelled · target " + str(target) + "%"
    )

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;flex:1;">' + name + "</span>"
        '<span style="font-weight:700;font-size:1.2rem;color:' + bar_color + ';">'
        + html.escape(percent_text(pct)) + "</span></div>"
        '<div style="position:relative;height:8px;border-radius:4px;'
        'background:rgba(128,128,128,0.25);margin:0.5rem 0;">'
        '<div style="width:{:.1f}%;height:100%;border-radius:4px;background:'.format(width)
        + bar_color + ';"></div>'
        '<div style="position:absolute;top:-3px;bottom:-3px;width:2px;left:'
        + str(target) + '%;background:rgba(128,128,128,0.9);"></div></div>'
        '<div class="ss-card-caption">' + html.escape(detail) + "</div>"
        '<div class="ss-card-caption">' + html.escape(advice(present, held, target))
        + "</div></div>",
        unsafe_allow_html=True,
    )


def render_summary(subjects, records):
    """Overall figures, then one card per subject (all dates)."""
    ui.section_title("Your attendance")

    by_subject = {}
    for record in records:
        by_subject.setdefault(str(record.get("subject_id")), []).append(record)

    # Active subjects always show. Archived ones show only if they have records.
    shown = [
        subject for subject in subjects
        if not subject.get("is_archived") or str(subject["id"]) in by_subject
    ]
    if not shown:
        ui.empty_state(
            "No subjects yet. Add a subject first, then mark your attendance.",
            icon="✅",
        )
        return

    total = count_statuses(records)
    held = total["present"] + total["absent"]
    below = 0
    for subject in shown:
        counts = count_statuses(by_subject.get(str(subject["id"]), []))
        subject_held = counts["present"] + counts["absent"]
        if subject_held > 0 and counts["present"] * 100 < _target_of(subject) * subject_held:
            below += 1

    ui.metric_row(
        [
            (
                "Overall attendance",
                percent_text(percentage(total["present"], total["absent"])),
                str(total["present"]) + " of " + str(held) + " counted classes",
            ),
            (
                "Subjects below target",
                str(below),
                "Out of " + str(len(shown)),
            ),
        ]
    )

    for subject in shown:
        render_subject_summary(subject, by_subject.get(str(subject["id"]), []))

    st.caption(
        "Percentages use all dates. Cancelled classes are not counted. "
        "The thin line on each bar marks the target."
    )


# ---------------------------------------------------------------------------
# History: filters, record cards, edit, delete
# ---------------------------------------------------------------------------

def render_filters(subject_ids, names, today):
    """
    Subject and period filters.
    Returns (subject_id, date_from, date_to), or None if the custom
    date range is not valid.
    """
    col_subject, col_period = st.columns(2)
    with col_subject:
        subject_id = st.selectbox(
            "Subject",
            [None] + subject_ids,
            format_func=lambda sid: (
                "All subjects" if sid is None else names.get(sid, "(unknown subject)")
            ),
            key="att_filter_subject",
        )
    with col_period:
        period = st.selectbox("Period", PERIOD_OPTIONS, key="att_filter_period")

    if period != "Custom range":
        date_from, date_to = date_range_for(period, today)
        return subject_id, date_from, date_to

    col_from, col_to = st.columns(2)
    with col_from:
        date_from = st.date_input(
            "From", value=today - timedelta(days=29),
            min_value=MIN_DATE, max_value=today, key="att_filter_from",
        )
    with col_to:
        date_to = st.date_input(
            "To", value=today, min_value=MIN_DATE, max_value=today,
            key="att_filter_to",
        )
    if not isinstance(date_from, date) or not isinstance(date_to, date):
        st.error("Please choose both a start date and an end date.")
        return None
    if date_from > date_to:
        st.error("The 'From' date must not be later than the 'To' date.")
        return None
    return subject_id, date_from, date_to


def render_card(record, names, colors):
    """Show one attendance record as a small card."""
    sid = str(record.get("subject_id"))
    name = html.escape(names.get(sid, "(unknown subject)"))
    color = colors.get(sid, "#888888")  # grey if no usable colour

    day = parse_date(record.get("class_date"))
    date_text = helpers.format_date(day) if day is not None else "Date unknown"

    status = record.get("status")
    if status not in STATUS_VALUES:
        status = "present"
    badge = (
        '<span style="color:' + STATUS_COLORS[status] + ';font-weight:600;">'
        + STATUS_ICONS[status] + " " + STATUS_LABELS[status] + "</span>"
    )

    st.markdown(
        '<div class="ss-card">'
        '<div style="display:flex;align-items:center;gap:0.6rem;">'
        '<span style="width:14px;height:14px;border-radius:50%;'
        "display:inline-block;flex:none;background:" + color + ';"></span>'
        '<span style="font-weight:600;font-size:1.05rem;">' + name + "</span></div>"
        '<div class="ss-card-caption">' + html.escape(date_text) + "</div>"
        '<div class="ss-card-caption">' + badge + "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_edit_form(record):
    """Form for changing the status of one record."""
    rid = str(record["id"])
    day = parse_date(record.get("class_date"))
    status_now = record.get("status")
    if status_now not in STATUS_VALUES:
        status_now = "present"

    with st.form("att_edit_form_" + rid):
        status = st.radio(
            "Status *",
            STATUS_VALUES,
            index=STATUS_VALUES.index(status_now),
            format_func=lambda value: STATUS_ICONS[value] + " " + STATUS_LABELS[value],
            horizontal=True,
            key="att_edit_status_" + rid,
        )
        save = st.form_submit_button("Save changes", type="primary")
        cancel = st.form_submit_button("Cancel")
    st.caption("To fix a wrong date, delete this record and mark the right date.")

    if cancel:
        _clear_edit_state(rid)
        st.rerun()

    if not save:
        return

    if status == status_now:
        st.info("No changes to save.")
        return
    if day is None:
        st.error("This record has an unreadable date, so it cannot be edited. Delete it instead.")
        return

    ok, result = attempt(
        queries.set_attendance, str(record.get("subject_id")), day, status
    )
    if ok:
        _clear_edit_state(rid)
        _flash("success", "Attendance updated.")
        st.rerun()
    else:
        st.error(result)


def render_delete_confirmation(record, names):
    """Ask 'are you sure?' before deleting a record."""
    rid = str(record["id"])
    name = html.escape(names.get(str(record.get("subject_id")), "this subject"))
    day = parse_date(record.get("class_date"))
    when = helpers.format_date(day) if day is not None else "an unknown date"
    st.warning("Delete the " + name + " record for " + when + "? This cannot be undone.")
    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Yes, delete", key="att_yes_delete_" + rid, type="primary"):
            ok, result = attempt(queries.delete_attendance, record["id"])
            st.session_state.pop(CONFIRM_KEY, None)
            if ok:
                _flash("success", "Attendance record deleted.")
            else:
                _flash("error", result)
            st.rerun()
    with no_col:
        if st.button("Cancel", key="att_no_delete_" + rid):
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()


def render_record(record, names, colors):
    """Card plus its buttons (or its edit form / delete confirmation)."""
    rid = str(record["id"])

    render_card(record, names, colors)

    if st.session_state.get(EDITING_KEY) == rid:
        render_edit_form(record)
        return

    if st.session_state.get(CONFIRM_KEY) == rid:
        render_delete_confirmation(record, names)
        return

    edit_col, delete_col = st.columns(2)
    with edit_col:
        if st.button("✏️ Change status", key="att_edit_btn_" + rid):
            st.session_state[EDITING_KEY] = rid
            st.session_state.pop(CONFIRM_KEY, None)
            st.rerun()
    with delete_col:
        if st.button("🗑️ Delete", key="att_delete_btn_" + rid):
            st.session_state[CONFIRM_KEY] = rid
            st.session_state.pop(EDITING_KEY, None)
            st.rerun()


def render_history(records, names, colors, today):
    """Filters, a short summary of the filtered view, and the record list."""
    ui.section_title("History")

    if not records:
        ui.empty_state(
            "No attendance marked yet. Open 'Mark attendance' above to "
            "record your first class.",
            icon="✅",
        )
        return

    # Only subjects that have records are offered in the filter.
    seen = []
    for subject_id in names:
        if any(str(r.get("subject_id")) == subject_id for r in records):
            seen.append(subject_id)

    chosen = render_filters(seen, names, today)
    if chosen is None:
        return
    subject_id, date_from, date_to = chosen

    filtered = filter_records(records, subject_id, date_from, date_to)
    if not filtered:
        ui.empty_state("No attendance records match this filter.", icon="🔎")
        return

    counts = count_statuses(filtered)
    st.caption(
        str(len(filtered)) + " record(s): "
        + str(counts["present"]) + " present, "
        + str(counts["absent"]) + " absent, "
        + str(counts["cancelled"]) + " cancelled. Attendance in this view: "
        + percent_text(percentage(counts["present"], counts["absent"])) + "."
    )

    newest_first = list(reversed(filtered))
    show_count = st.session_state.get(SHOW_KEY, PAGE_SIZE)
    for record in newest_first[:show_count]:
        render_record(record, names, colors)
        st.divider()

    if len(newest_first) > show_count:
        if st.button("Show more", key="att_show_more"):
            st.session_state[SHOW_KEY] = show_count + PAGE_SIZE
            st.rerun()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Protected page: stops here with a login link if nobody is logged in.
    ui.page_setup("Attendance", icon="✅")

    ui.page_header(
        "Attendance",
        "Mark your classes and see where you stand against your target.",
    )
    _show_flash()

    tz_name = load_timezone()
    today = helpers.today_in_zone(tz_name)

    # All subjects (including archived) so old records still show a name.
    ok, subjects = attempt(queries.list_subjects, include_archived=True)
    if not ok:
        st.error(subjects)
        st.stop()
    names, colors, active_ids = subject_lookups(subjects)

    ok, records = attempt(queries.list_attendance)
    if not ok:
        st.error(records)
        st.stop()

    lookup = build_lookup(records)

    render_mark_form(active_ids, names, today, lookup, expanded=not records)
    render_summary(subjects, records)
    render_history(records, names, colors, today)


main()
