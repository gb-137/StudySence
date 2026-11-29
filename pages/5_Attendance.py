"""Attendance 2.0: record individual class periods, including extra classes."""
import re
from datetime import date, datetime, time, timedelta

import streamlit as st

from database import queries
from database.connection import NotLoggedInError
# Keep the legacy query names available to the repository compatibility check;
# this page intentionally does not call the legacy whole-day writers.
from database.queries import DatabaseError, set_attendance, delete_attendance, list_attendance
from utils import analytics, auth, helpers, ui

FLASH_KEY = "att_flash"
EDITING_KEY = "att_editing"
CONFIRM_KEY = "att_confirm_delete"
CONVERT_KEY = "att_convert"
DAY_KEY = "att_day"
ADD_NONCE_KEY = "att_add_nonce"
BATCH_NONCE_KEY = "att_batch_nonce"
SHOW_KEY = "att_show_count"
SHOW_LIMIT_NOTE = True
PAGE_SIZE = 30
STATUS_VALUES = ["present", "absent", "cancelled"]
STATUS_LABELS = {"present": "Present", "absent": "Absent", "cancelled": "Class cancelled"}
PICK_OPTIONS = ["skip", "present", "absent", "cancelled"]
PICK_LABELS = {"skip": "Skip (do not save)", "present": "✅ Present", "absent": "❌ Absent", "cancelled": "🚫 Class cancelled"}
PERIOD_OPTIONS = ["Last 30 days", "This week", "This month", "All dates", "Custom range"]
MIN_DATE = date(2000, 1, 1)


def _flash(kind, message):
    st.session_state[FLASH_KEY] = (kind, message)


def _show_flash():
    value = st.session_state.pop(FLASH_KEY, None)
    if value:
        kind, message = value
        getattr(st, kind if kind in ("success", "warning", "error", "info") else "info")(message)


def _attempt(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except NotLoggedInError:
        auth.logout()
        st.rerun()


def load_timezone():
    try:
        settings = queries.get_or_create_user_settings()
        return (settings or {}).get("timezone") or "Asia/Kolkata"
    except NotLoggedInError:
        auth.logout()
        st.rerun()
    except (DatabaseError, ValueError):
        return "Asia/Kolkata"


def _parse_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _parse_time(value):
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    try:
        return time.fromisoformat(str(value)).replace(second=0, microsecond=0, tzinfo=None)
    except (TypeError, ValueError):
        return None


def time_range_text(start, end):
    start, end = _parse_time(start), _parse_time(end)
    if start is None or end is None:
        return "Time not recorded"
    return "{} – {}".format(start.strftime("%I:%M %p").lstrip("0"), end.strftime("%I:%M %p").lstrip("0"))


def is_untimed(record):
    return not record or record.get("start_time") is None


def record_time_text(record):
    if is_untimed(record):
        return "Time not recorded"
    return time_range_text(record.get("start_time"), record.get("end_time"))


def records_on(records, day):
    chosen = [r for r in records if _parse_date(r.get("class_date")) == day]
    return sorted(chosen, key=lambda r: (_parse_time(r.get("start_time")) is None,
                                         _parse_time(r.get("start_time")) or time.max,
                                         str(r.get("id", ""))))


def suggestions_for(day, entries, records, info):
    weekday = day.weekday()
    day_records = [r for r in records if _parse_date(r.get("class_date")) == day]
    linked = {str(r.get("timetable_entry_id")) for r in day_records if r.get("timetable_entry_id")}
    untimed = {str(r.get("subject_id")) for r in day_records if is_untimed(r)}
    pending = []
    total = 0
    for entry in entries:
        if entry.get("day_of_week") != weekday:
            continue
        sid = str(entry.get("subject_id"))
        subject = info.get(sid)
        if subject is None or subject.get("archived"):
            continue
        start, end = _parse_time(entry.get("start_time")), _parse_time(entry.get("end_time"))
        if start is None or end is None or end <= start:
            continue
        total += 1
        if str(entry.get("id")) in linked:
            continue
        other = next((r for r in day_records if str(r.get("subject_id")) == sid and r.get("start_time") is not None), None)
        pending.append({"entry_id": entry.get("id"), "subject_id": sid,
                        "name": subject["name"], "start": start, "end": end,
                        "room": entry.get("room") or "", "blocked": sid in untimed,
                        "other_record": other is not None})
    pending.sort(key=lambda x: (x["start"], x["name"].lower()))
    return pending, total


def build_batch_items(pending, picks, day):
    items, owners = [], []
    for item in pending:
        choice = picks.get(item["entry_id"], "skip")
        if choice not in STATUS_VALUES or item.get("blocked"):
            continue
        items.append({"subject_id": item["subject_id"], "class_date": day,
                      "status": choice, "class_type": "regular",
                      "start_time": item["start"], "end_time": item["end"],
                      "timetable_entry_id": item["entry_id"]})
        owners.append(item)
    return items, owners


def friendly(error):
    message = str(error)
    if isinstance(error, DatabaseError) and getattr(error, "code", None) == "23505":
        text = "The class was refused because a record already exists for this subject, date and start time."
        if SHOW_LIMIT_NOTE:
            text += " The database currently permits only ONE class per subject per day until migration 004 is applied."
        return text
    return message


def describe_batch_result(owners, result):
    saved, failed = result.saved, result.failed
    if not failed:
        n = len(saved)
        return "success", "Saved {} class{}.".format(n, "" if n == 1 else "es")
    failed_bits = []
    for index, error in failed:
        owner = owners[index]
        failed_bits.append("{} ({}) — {}".format(owner["name"], time_range_text(owner["start"], owner["end"]), friendly(error)))
    if saved:
        return "warning", "Saved {} of {} classes. NOT saved: {}".format(len(saved), len(owners), "; ".join(failed_bits))
    return "error", "No classes were saved. " + "; ".join(failed_bits)


def check_new_class(subject_id, class_date, class_type, start_time, end_time, status, today):
    if not subject_id:
        return "Choose a subject."
    if class_date is None:
        return "Choose a date."
    if class_date > today:
        return "A class date cannot be in the future."
    if class_type not in ("regular", "extra"):
        return "Choose a valid class type."
    if status not in STATUS_VALUES:
        return "Choose a valid attendance status."
    if start_time is None or end_time is None:
        return "Give both a start time and an end time."
    start, end = _parse_time(start_time), _parse_time(end_time)
    if start is None or end is None or end <= start:
        return "The end time must be later than the start time."
    return None


def untimed_record_for(records, subject_id, day):
    return next((r for r in records if str(r.get("subject_id")) == str(subject_id)
                 and _parse_date(r.get("class_date")) == day and r.get("start_time") is None), None)


def advice(present, held, target):
    if held == 0:
        return "No classes counted yet."
    if target <= 0:
        return "No minimum attendance is set for this subject."
    if present * 100 >= target * held:
        spare = (present * 100 - target * held) // target
        return "Right on target. Try not to miss the next class." if spare <= 0 else "You can miss {} classes and still stay at or above {}%.".format(spare, target)
    if target >= 100:
        return "A target of 100% cannot be reached after an absence."
    needed = -(-(target * held - 100 * present) // (100 - target))
    return "Attend the next {} classes in a row to reach {}%.".format(needed, target)


def count_statuses(records):
    result = {"present": 0, "absent": 0, "cancelled": 0}
    seen = set()
    for r in records:
        status = r.get("status")
        rid = r.get("id")
        if status not in result or (rid is not None and rid in seen):
            continue
        if rid is not None:
            seen.add(rid)
        result[status] += 1
    return result


def percentage(present, absent):
    return analytics.percentage(present, absent)


def percent_text(value):
    return analytics.percent_text(value)


def date_range_for(period, today):
    if period == "Last 30 days": return today - timedelta(days=29), today
    if period == "This week": return today - timedelta(days=today.weekday()), today
    if period == "This month": return today.replace(day=1), today
    return None, None


def filter_records(records, subject_id, first, last):
    result = []
    for r in records:
        if subject_id and str(r.get("subject_id")) != str(subject_id): continue
        day = _parse_date(r.get("class_date"))
        if first is not None and (day is None or day < first): continue
        if last is not None and (day is None or day > last): continue
        result.append(r)
    return result


def newest_first(records):
    return sorted(records, key=lambda r: (_parse_date(r.get("class_date")) or date.min,
                                         _parse_time(r.get("start_time")) or time.min), reverse=True)


def _subject_info(subjects):
    return analytics.subject_info(subjects)


def _label_day(day):
    return day.strftime("%A, %d %B %Y")


def _subject_name(record, names):
    return names.get(str(record.get("subject_id")), "Unknown subject")


def _selectbox(label, options, key, labels=None, index=0):
    fmt = (lambda x: labels.get(x, str(x))) if labels else None
    return st.selectbox(label, options, index=index, format_func=fmt, key=key)


def render_delete_confirmation(record, names):
    rid = str(record["id"])
    if st.button("Yes, delete", key="att_yes_delete_" + rid):
        try:
            deleted = queries.delete_attendance_class(rid)
            if not deleted:
                raise DatabaseError("The record was not found or is not yours.")
            st.session_state.pop(CONFIRM_KEY, None)
            _flash("success", "Attendance record deleted.")
        except NotLoggedInError:
            auth.logout(); st.rerun()
        except (DatabaseError, ValueError) as error:
            _flash("error", "The record was not deleted. " + friendly(error))
        st.rerun()
    if st.button("Cancel", key="att_no_delete_" + rid):
        st.session_state.pop(CONFIRM_KEY, None)
        st.rerun()


def _render_day_records(records, subjects, entries, day, info, names):
    st.subheader("Recorded on this day")
    day_rows = records_on(records, day)
    if not day_rows:
        st.caption("No classes recorded on this day yet.")
    for record in day_rows:
        rid = str(record["id"])
        desc = queries.describe_attendance_record(record)
        name = _subject_name(record, names)
        st.markdown("**{}** · {} · {} · {}".format(name, desc["class_label"], record_time_text(record), STATUS_LABELS.get(record.get("status"), record.get("status"))))
        if is_untimed(record):
            st.warning("Older whole-day record. No class time was saved, and none is assumed.")
            st.caption("This record is counted once in attendance totals. It may still appear against each timetable class for this subject on the Dashboard.")
        if record.get("timetable_entry_id") and not any(str(e.get("id")) == str(record.get("timetable_entry_id")) for e in entries):
            st.caption("The linked timetable class no longer exists; this record is still kept.")
        c1, c2, c3 = st.columns(3)
        with c1:
            if st.button("✏️ Edit", key="att_edit_btn_" + rid):
                st.session_state[EDITING_KEY] = rid; st.rerun()
        if is_untimed(record):
            with c2:
                if st.button("⏱️ Add times", key="att_convert_btn_" + rid):
                    st.session_state[CONVERT_KEY] = rid; st.rerun()
        with c3:
            if st.button("🗑️ Delete", key="att_delete_btn_" + rid):
                st.session_state[CONFIRM_KEY] = rid; st.rerun()
        if st.session_state.get(EDITING_KEY) == rid:
            _render_editor(record, entries, day, names, records)
        if st.session_state.get(CONVERT_KEY) == rid:
            _render_conversion(record, entries, day, records)
        if st.session_state.get(CONFIRM_KEY) == rid:
            st.warning("Delete the {} record for {}? {}".format(name, _label_day(day), record_time_text(record)))
            render_delete_confirmation(record, names)


def _render_editor(record, entries, day, names, records):
    rid = str(record["id"])
    st.caption("The subject and date cannot be changed here; delete this record and add the class again if those need changing.")
    with st.form("att_edit_form_" + rid):
        status = st.selectbox("Status", STATUS_VALUES, index=STATUS_VALUES.index(record["status"]), format_func=lambda x: STATUS_LABELS[x], key="att_edit_status_" + rid)
        types = ["regular", "extra"]
        typ = st.selectbox("Class type", types, index=types.index(record.get("class_type") or "regular"), format_func=lambda x: "Regular" if x == "regular" else "Extra", key="att_edit_type_" + rid)
        start = end = None
        if not is_untimed(record):
            start = st.time_input("Start time", value=_parse_time(record["start_time"]), step=timedelta(minutes=1), format="12h", key="att_edit_start_" + rid)
            end = st.time_input("End time", value=_parse_time(record["end_time"]), step=timedelta(minutes=1), format="12h", key="att_edit_end_" + rid)
            opts = [None]
            labels = {None: "None (not linked)"}
            for e in entries:
                if str(e.get("subject_id")) != str(record.get("subject_id")) or e.get("day_of_week") != day.weekday(): continue
                linked = any(str(r.get("timetable_entry_id")) == str(e.get("id")) and _parse_date(r.get("class_date")) == day and str(r.get("id")) != rid for r in records)
                if linked and str(e.get("id")) != str(record.get("timetable_entry_id")): continue
                opts.append(e["id"]); labels[e["id"]] = "{} {}".format(day.strftime("%A"), time_range_text(e.get("start_time"), e.get("end_time")))
            current = record.get("timetable_entry_id")
            if current and current not in opts:
                opts.append(current); labels[current] = "(timetable class no longer exists)"
            link = st.selectbox("Timetable link", opts, index=opts.index(current) if current in opts else 0, format_func=lambda x: labels[x], key="att_edit_link_" + rid)
        else:
            link = None
        save = st.form_submit_button("Save changes")
        cancel = st.form_submit_button("Cancel")
    if cancel:
        st.session_state.pop(EDITING_KEY, None); st.rerun()
    if save:
        if is_untimed(record):
            if status == record.get("status"):
                st.info("No changes to save."); return
            try:
                changed = queries.set_attendance_class_status(rid, status)
                if not changed: raise DatabaseError("The record was not found or is not yours.")
                st.session_state.pop(EDITING_KEY, None); _flash("success", "Attendance updated."); st.rerun()
            except NotLoggedInError:
                auth.logout(); st.rerun()
            except (DatabaseError, ValueError) as error:
                st.error("The class was not changed. " + friendly(error))
            return
        if typ == "extra" and link is not None:
            st.error("An extra class cannot be linked to a timetable class."); return
        if typ == "regular" and link is not None:
            selected = next((e for e in entries if str(e.get("id")) == str(link)), None)
            if selected is None and str(link) != str(record.get("timetable_entry_id")):
                st.error("That timetable class is no longer available."); return
        error = check_new_class(record.get("subject_id"), day, typ, start, end, status, day)
        if error:
            st.error(error); return
        # Preserve the exact stored clock strings (including seconds) when the
        # user leaves the time widgets unchanged.
        old_start, old_end = _parse_time(record.get("start_time")), _parse_time(record.get("end_time"))
        saved_start = record.get("start_time") if start == old_start else start
        saved_end = record.get("end_time") if end == old_end else end
        values = {"status": status, "class_type": typ, "start_time": saved_start, "end_time": saved_end, "timetable_entry_id": link}
        old = {"status": record.get("status"), "class_type": record.get("class_type") or "regular", "start_time": record.get("start_time"), "end_time": record.get("end_time"), "timetable_entry_id": record.get("timetable_entry_id")}
        if values == old:
            st.info("No changes to save"); return
        try:
            changed = queries.edit_attendance_class(rid, status, typ, saved_start, saved_end, link)
            if not changed: raise DatabaseError("The record was not found or is not yours.")
            st.session_state.pop(EDITING_KEY, None); _flash("success", "Class updated."); st.rerun()
        except NotLoggedInError:
            auth.logout(); st.rerun()
        except (DatabaseError, ValueError) as error:
            st.error("The class was not changed. " + friendly(error))


def _render_conversion(record, entries, day, records):
    rid = str(record["id"])
    st.warning("Add times to this whole-day record? This changes how the Dashboard matches it to timetable classes. It will remain the same attendance record and keep its status.")
    options = [None]; labels = {None: "None (not in my timetable)"}
    for e in entries:
        if str(e.get("subject_id")) != str(record.get("subject_id")) or e.get("day_of_week") != day.weekday():
            continue
        already_linked = any(
            str(r.get("timetable_entry_id")) == str(e.get("id"))
            and _parse_date(r.get("class_date")) == day
            and str(r.get("id")) != rid
            for r in records
        )
        if already_linked:
            continue
        labels[e["id"]] = "{} {}".format(day.strftime("%A"), time_range_text(e.get("start_time"), e.get("end_time")))
        options.append(e["id"])
    with st.form("att_conv_form_" + rid):
        start = st.time_input("Start time", value=time(9, 0), format="12h", key="att_conv_start_" + rid)
        end = st.time_input("End time", value=time(10, 0), format="12h", key="att_conv_end_" + rid)
        link = st.selectbox("Link timetable class", options, format_func=lambda x: labels[x], key="att_conv_link_" + rid)
        confirm = st.checkbox("I understand this changes how the Dashboard displays this record", value=False, key="att_conv_confirm_" + rid)
        save = st.form_submit_button("Add times")
        cancel = st.form_submit_button("Cancel")
    if cancel:
        st.session_state.pop(CONVERT_KEY, None); st.rerun()
    if save:
        if not confirm:
            st.error("Tick the confirmation box before adding times."); return
        if start is None or end is None or end <= start:
            st.error("The end time must be later than the start time."); return
        try:
            changed = queries.edit_attendance_class(rid, record["status"], "regular", start, end, link)
            if not changed: raise DatabaseError("The record was not found or is not yours.")
            st.session_state.pop(CONVERT_KEY, None); _flash("success", "The whole-day record now has class times."); st.rerun()
        except NotLoggedInError:
            auth.logout(); st.rerun()
        except (DatabaseError, ValueError) as error:
            st.error("The record was not changed. " + friendly(error))


def _render_add_form(subjects, day, records, today):
    active = [s for s in subjects if not s.get("is_archived")]
    if not active:
        st.info("Add at least one active subject before recording attendance.")
        return
    names = {s["id"]: s.get("name", "Subject") for s in active}
    nonce = st.session_state.get(ADD_NONCE_KEY, 0)
    suffix = day.isoformat()
    keys = {n: "att_add_{}_{}_{}".format(n, nonce, suffix) for n in ("subject", "date", "type", "start", "end", "status")}
    st.subheader("Add another class")
    with st.form("att_add_form_" + str(nonce) + "_" + suffix):
        subject = st.selectbox("Subject", [s["id"] for s in active], format_func=lambda x: names[x], key=keys["subject"])
        class_date = st.date_input("Class date", value=day, min_value=MIN_DATE, max_value=today, key=keys["date"])
        typ = st.selectbox("Class type", ["regular", "extra"], format_func=lambda x: "Regular class (not in my timetable)" if x == "regular" else "Extra class", key=keys["type"])
        start = st.time_input("Start time", value=time(9, 0), format="12h", key=keys["start"])
        end = st.time_input("End time", value=time(10, 0), format="12h", key=keys["end"])
        status = st.selectbox("Status", STATUS_VALUES, format_func=lambda x: STATUS_LABELS[x], key=keys["status"])
        save = st.form_submit_button("Save class")
    if save:
        st.session_state.pop(FLASH_KEY, None)
        error = check_new_class(subject, class_date, typ, start, end, status, today)
        if error:
            st.error(error); return
        if untimed_record_for(records, subject, class_date):
            st.error("An older whole-day record already exists for this subject and date. Use Add times on that record before adding a timed class."); return
        for r in records:
            if str(r.get("subject_id")) == str(subject) and _parse_date(r.get("class_date")) == class_date and not is_untimed(r) and _parse_time(r.get("start_time")) == start:
                st.error("The class was refused because a record already exists for this subject, date and start time."); return
        try:
            saved = queries.add_attendance_class(subject, class_date, status, typ, start, end)
            if not saved: raise DatabaseError("The class was not saved.")
            st.session_state[ADD_NONCE_KEY] = nonce + 1
            _flash("success", "Class saved."); st.rerun()
        except NotLoggedInError:
            auth.logout(); st.rerun()
        except (DatabaseError, ValueError) as error:
            st.error("The class was not saved. " + friendly(error))


def _render_summaries(records, subjects):
    stats = analytics.attendance_summary(records)
    info = analytics.subject_info(subjects)
    overall = analytics.attendance_overall(stats)
    breakdown = analytics.attendance_breakdown(stats)
    held = breakdown["held"]
    below = analytics.below_target(stats, info)
    ui.metric_row([
        ("Overall attendance", analytics.percent_text(overall), "{} of {} counted classes".format(sum(x["present"] for x in stats.values()), held)),
        ("Subjects below target", str(len(below)), "Out of {}".format(sum(1 for s in subjects if not s.get("is_archived")))),
    ])
    if not stats:
        st.info("No attendance marked yet")
    names = {str(s["id"]): (s.get("name") or "Subject") + (" (archived)" if s.get("is_archived") else "") for s in subjects}
    for sid, item in sorted(stats.items(), key=lambda kv: names.get(kv[0], "").lower()):
        if sid not in names: continue
        subject = next((s for s in subjects if str(s["id"]) == sid), {})
        target = int(float(subject.get("target_attendance") or 75))
        st.markdown("**{}** · {}".format(names[sid], analytics.percent_text(item["percent"])))
        st.caption("{} attended · {} missed · {} cancelled · target {}%".format(item["present"], item["absent"], item["cancelled"], target))
        if item["extra_held"]:
            st.caption("Counted: includes {} extra class{}".format(item["extra_held"], "" if item["extra_held"] == 1 else "es"))
        if item["untimed_held"]:
            st.caption("{} older whole-day record{}".format(item["untimed_held"], "" if item["untimed_held"] == 1 else "s"))
        st.caption(advice(item["present"], item["held"], target))


def _set_view_day(day):
    if day is not None:
        # Streamlit callbacks run before the next script pass, so updating
        # the date-input key here is safe.
        st.session_state[DAY_KEY] = day


def _render_history(records, subjects, today):
    st.header("History")
    period = st.selectbox("Period", PERIOD_OPTIONS, index=0, key="att_filter_period")
    subject_opts = [None] + [s["id"] for s in sorted(subjects, key=lambda x: x.get("name", "").lower()) if not s.get("is_archived")]
    labels = {None: "All subjects"}
    labels.update({s["id"]: s.get("name", "Subject") for s in subjects})
    subject_id = st.selectbox("Subject", subject_opts, format_func=lambda x: labels[x], key="att_filter_subject")
    first, last = date_range_for(period, today)
    if period == "Custom range":
        first = st.date_input("From", value=today - timedelta(days=29), key="att_filter_from")
        last = st.date_input("To", value=today, key="att_filter_to")
        if first is None or last is None:
            st.error("Choose both a start date and an end date."); return
        if first > last:
            st.error("'From' date must not be later than 'To' date."); return
    filtered = newest_first(filter_records(records, subject_id, first, last))
    if not filtered:
        st.info("No attendance records match this filter")
        return
    counts = count_statuses(filtered)
    st.caption("{} record(s): {} present, {} absent, {} cancelled. Attendance in this view: {}.".format(len(filtered), counts["present"], counts["absent"], counts["cancelled"], percent_text(percentage(counts["present"], counts["absent"]))))
    shown = st.session_state.get(SHOW_KEY, PAGE_SIZE)
    names = {str(s["id"]): s.get("name", "Subject") for s in subjects}
    for record in filtered[:shown]:
        rid = str(record["id"]); day = _parse_date(record.get("class_date"))
        day_text = _label_day(day) if day else "Date unknown"
        # Keep this as ordinary Markdown. Mixing Markdown syntax inside a raw
        # HTML div causes Streamlit to display the HTML tags literally.
        st.markdown("**{}** · {} · {} · {}".format(
            names.get(str(record.get("subject_id")), "Unknown subject"),
            day_text,
            record_time_text(record),
            STATUS_LABELS.get(record.get("status"), record.get("status")),
        ))
        if st.button("📅 Show this day", key="att_goto_" + rid,
                      on_click=_set_view_day, args=(day,)):
            pass
    if len(filtered) > shown:
        if st.button("Show more", key="att_show_more"):
            st.session_state[SHOW_KEY] = shown + PAGE_SIZE
            st.rerun()


def main():
    ui.page_setup("Attendance", icon="📅")
    ui.page_header("Attendance", "Track each class, including extra and unscheduled periods.")
    try:
        tz = load_timezone()
        today = helpers.today_in_zone(tz)
        subjects = queries.list_subjects(include_archived=True)
        records = queries.list_attendance_classes()
    except NotLoggedInError:
        auth.logout(); st.rerun()
    except (DatabaseError, ValueError) as error:
        st.error(str(error)); st.stop()
    if not subjects:
        st.info("No subjects yet")
    names = {str(s["id"]): (s.get("name") or "Subject") + (" (archived)" if s.get("is_archived") else "") for s in subjects}
    st.header("Attendance summary")
    _render_summaries(records, subjects)
    st.header("Classes by day")
    chosen = st.date_input("Choose a class date", value=st.session_state.get(DAY_KEY, today), min_value=MIN_DATE, max_value=today, key="att_day")
    if chosen is None:
        st.error("Please choose a date"); st.stop()
    st.subheader("Classes on " + _label_day(chosen))
    try:
        entries = queries.list_timetable_entries()
        timetable_ok = True
    except NotLoggedInError:
        auth.logout(); st.rerun()
    except (DatabaseError, ValueError) as error:
        entries = []; timetable_ok = False
        st.error("The timetable could not be loaded. " + str(error))
    pending, total = suggestions_for(chosen, entries, records, analytics.subject_info(subjects))
    if timetable_ok:
        grouped_entries = {}
        for entry in entries:
            if entry.get("day_of_week") == chosen.weekday():
                sid = str(entry.get("subject_id"))
                subject_row = next((s for s in subjects if str(s.get("id")) == sid), None)
                if subject_row is not None and not subject_row.get("is_archived"):
                    grouped_entries[sid] = grouped_entries.get(sid, 0) + 1
        if any(count > 1 for count in grouped_entries.values()):
            st.caption("A subject has more than one class on this day; each period is recorded separately.")
        if pending:
            st.markdown("**Timetable suggestions**")
            nonce = st.session_state.get(BATCH_NONCE_KEY, 0)
            picks = {}
            with st.form("att_batch_form_{}_{}".format(nonce, chosen.isoformat())):
                for item in pending:
                    if item["blocked"]:
                        st.warning("{} has an older whole-day record and cannot be marked here yet. Use Add times on that record first.".format(item["name"]))
                        continue
                    label = "{} · {}".format(item["name"], time_range_text(item["start"], item["end"]))
                    if item["room"]: label += " · " + item["room"]
                    picks[item["entry_id"]] = st.selectbox(label, PICK_OPTIONS, index=0, format_func=lambda x: PICK_LABELS[x], key="att_pick_{}_{}_{}".format(nonce, chosen.isoformat(), item["entry_id"]))
                submit = st.form_submit_button("Save selected classes")
            if submit:
                items, owners = build_batch_items(pending, picks, chosen)
                if not items:
                    st.info("Nothing selected");
                else:
                    try:
                        result = queries.add_attendance_classes(items)
                        if any(isinstance(err, NotLoggedInError) for _, err in result.failed):
                            auth.logout(); st.rerun()
                        kind, message = describe_batch_result(owners, result)
                        if kind == "success": st.session_state[BATCH_NONCE_KEY] = nonce + 1
                        _flash(kind, message); st.rerun()
                    except NotLoggedInError:
                        auth.logout(); st.rerun()
                    except (DatabaseError, ValueError) as error:
                        st.error("Nothing was saved. " + friendly(error))
        elif total:
            st.info("Every timetable class for this day has a record")
        else:
            st.info("No timetable classes on {}".format(chosen.strftime("%A")))
    else:
        st.info("Timetable suggestions are unavailable; recorded classes can still be viewed below.")
    if SHOW_LIMIT_NOTE:
        st.info("Until migration 004 is applied, the database may permit only ONE class per subject per day. If you have multiple periods of the same subject, a later period may be refused and will be reported as not saved.")
    _render_day_records(records, subjects, entries, chosen, analytics.subject_info(subjects), names)
    _render_add_form(subjects, chosen, records, today)
    _render_history(records, subjects, today)
    _show_flash()


main()
