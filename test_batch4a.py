"""
Batch 4A tests: Study Timer editing, deletion and long-running timers.

MOCK tests. They reuse the fake Supabase and fake Streamlit from
test_batch3a.py and run the REAL database/queries.py and the REAL
pages/3_Study_Timer.py. No real database and no real Streamlit are used,
so these tests cannot prove how the real Supabase library behaves
(see "What the mock cannot prove" at the end of this file).

Two things are added on top of the 3a fakes, only while these tests run:
  * Timestamps come back the way PostgREST sends them (UTC, "+00:00"), and
    a timestamp filter such as .eq("ended_at", x) compares the INSTANT, as
    PostgreSQL does, instead of comparing text.
  * Streamlit forms and widgets (date/time inputs, select boxes, check
    boxes, form buttons) return values the tests choose.

Usage:  python3 test_batch4a.py        (or: python3 -m pytest test_batch4a.py)
"""
import copy
import inspect
import unittest
import uuid
from datetime import datetime, timedelta, timezone, tzinfo
from unittest import mock

from dateutil import parser as dparser

import test_batch3a as h
from test_batch3a import (FST, FakeAPIError, FakeDB, RerunSignal, helpers,
                          load_page, mk_subject, new_db, queries)

UTC = timezone.utc
TZ = "Asia/Kolkata"
TS_COLUMNS = ("started_at", "ended_at")
TWELVE_HOURS = 12 * 3600


# ----------------------------------------------------------------------
# Realistic timestamps (PostgREST style) and instant comparison
# ----------------------------------------------------------------------
def instant(value):
    """A timestamp text as an aware datetime, or None."""
    try:
        parsed = dparser.isoparse(str(value))
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed if parsed.tzinfo is not None else None


def like_postgrest(row):
    for column in TS_COLUMNS + ("created_at",):
        moment = instant(row.get(column)) if isinstance(row.get(column), str) else None
        if moment is not None:
            row[column] = moment.astimezone(UTC).isoformat()
    return row


REQUESTS = []          # (table, operation, filters) of every request run
_real_execute = h.Query.execute
_real_match = h.Query._match


def _execute(self):
    REQUESTS.append((self.name, self.op, list(self.filters)))
    response = _real_execute(self)
    response.data = [like_postgrest(dict(r)) for r in response.data]
    return response


def _match(self, row):
    handled = [f for f in self.filters if f[0] == "eq" and f[1] in TS_COLUMNS]
    for _kind, column, wanted in handled:
        a, b = instant(row.get(column)), instant(wanted)
        if a is None or b is None or a != b:
            return False
    saved = self.filters
    self.filters = [f for f in saved if f not in handled]
    try:
        return _real_match(self, row)
    finally:
        self.filters = saved


# ----------------------------------------------------------------------
# Controllable Streamlit widgets
# ----------------------------------------------------------------------
class W:
    values, submits, checked, seen, disabled = {}, set(), set(), {}, {}

    @classmethod
    def reset(cls):
        cls.values, cls.submits = {}, set()
        cls.checked, cls.seen, cls.disabled = set(), {}, {}


def _selectbox(label, options, index=0, key=None, **kw):
    W.seen[key] = list(options)
    return W.values.get(key, options[index])


def _plain_input(label, value=None, key=None, **kw):
    W.seen[key] = value
    return W.values.get(key, value)


def _checkbox(label, key=None, **kw):
    return key in W.checked


def _submit(label, **kw):
    return label in W.submits


def _button(label, key=None, type=None, disabled=False, **kw):
    FST.buttons.append(label)
    W.disabled[key] = disabled
    return key in FST.pressed and not disabled


FAKE_WIDGETS = {
    "selectbox": _selectbox, "date_input": _plain_input,
    "time_input": _plain_input, "text_area": _plain_input,
    "text_input": _plain_input, "checkbox": _checkbox,
    "form_submit_button": _submit, "button": _button,
    "form": lambda *a, **k: h._Ctx(),
}


# ----------------------------------------------------------------------
# Data helpers (rows go through the REAL queries.py where possible)
# ----------------------------------------------------------------------
def now_utc():
    return datetime.now(UTC).replace(microsecond=0)


def minute_floor(moment):
    return moment.replace(second=0, microsecond=0)


def local_parts(moment):
    local = moment.astimezone(helpers.get_zone(TZ))
    return local.date(), local.time().replace(second=0, microsecond=0, tzinfo=None)


def mk_done(subject_id, end_ago=timedelta(hours=3), minutes=90, notes=None):
    end = minute_floor(now_utc()) - end_ago
    return queries.add_manual_session(
        subject_id, end - timedelta(minutes=minutes), end, minutes * 60, notes)


def mk_running(subject_id, started_ago=timedelta(hours=2), notes=None, started_text=None):
    start = minute_floor(now_utc()) - started_ago
    row = {"id": str(uuid.uuid4()), "user_id": FakeDB.current.user,
           "subject_id": subject_id,
           "started_at": started_text or start.isoformat(),
           "ended_at": None, "duration_seconds": None, "source": "timer",
           "notes": notes, "created_at": "2026-11-01T00:00:00Z"}
    FakeDB.current.tables["study_sessions"].append(row)
    return copy.deepcopy(row)


def mk_raw_finished(subject_id, started_text, ended_text, seconds):
    row = {"id": str(uuid.uuid4()), "user_id": FakeDB.current.user,
           "subject_id": subject_id, "started_at": started_text,
           "ended_at": ended_text, "duration_seconds": seconds,
           "source": "manual", "notes": None, "created_at": "2026-11-01T00:00:00Z"}
    FakeDB.current.tables["study_sessions"].append(row)
    return copy.deepcopy(row)


def row_of(session_id):
    for row in FakeDB.current.tables["study_sessions"]:
        if row["id"] == session_id:
            return copy.deepcopy(row)
    return None


def direct_update(session_id, **changes):
    for row in FakeDB.current.tables["study_sessions"]:
        if row["id"] == session_id:
            row.update(changes)


def direct_delete(session_id):
    tables = FakeDB.current.tables
    tables["study_sessions"] = [r for r in tables["study_sessions"] if r["id"] != session_id]


def with_race(mutate):
    """Run `mutate` right after edit/delete has READ the session and before
    it WRITES: another tab changing the session at the worst moment."""
    real = queries.fetch_by_id
    state = {"done": False}

    def wrapper(table, row_id):
        row = real(table, row_id)
        if table == "study_sessions" and not state["done"]:
            state["done"] = True
            mutate()
        return row
    return mock.patch.object(queries, "fetch_by_id", wrapper)


class NoOffset(tzinfo):
    """A tzinfo that gives no UTC offset (so the time is not really aware)."""
    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None


def _real_now(tz_name=None):
    return datetime.now(helpers.get_zone(tz_name))


def _real_today(tz_name=None):
    return _real_now(tz_name).date()


class Base(unittest.TestCase):
    def setUp(self):
        # test_batch3b.py fixes the clock for everything in the same process.
        # These tests need the real clock, so it is put back for their duration.
        self._clock = (helpers.now_in_zone, helpers.today_in_zone)
        helpers.now_in_zone, helpers.today_in_zone = _real_now, _real_today
        FST.reset()
        REQUESTS.clear()
        W.reset()
        h.Query.execute, h.Query._match = _execute, _match
        for name, function in FAKE_WIDGETS.items():
            setattr(FST, name, function)
        self.db = new_db()
        self.a = mk_subject("Maths")
        self.b = mk_subject("Physics")

    def tearDown(self):
        helpers.now_in_zone, helpers.today_in_zone = self._clock
        h.Query.execute, h.Query._match = _real_execute, _real_match
        for name in FAKE_WIDGETS:
            FST.__dict__.pop(name, None)

    def other_users_session(self):
        self.db.user = "user-b"
        subject = mk_subject("Chem-B")
        session = mk_done(subject["id"])
        self.db.user = "user-a"
        return subject, session

    def times(self, hours_ago_end=1, minutes=90):
        end = minute_floor(now_utc()) - timedelta(hours=hours_ago_end)
        return end - timedelta(minutes=minutes), end


# ======================================================================
# edit_session (queries.py)
# ======================================================================
class EditSessionQueries(Base):
    def test_successful_edit_changes_every_field(self):
        s = mk_done(self.a["id"], notes="old")
        start, end = self.times(1, 120)
        row = queries.edit_session(s["id"], self.b["id"], start, end, "new")
        self.assertEqual(row["subject_id"], self.b["id"])
        self.assertEqual(row["notes"], "new")
        self.assertEqual(row["duration_seconds"], 7200)
        self.assertEqual(instant(row["started_at"]), start)
        self.assertEqual(instant(row["ended_at"]), end)
        saved = row_of(s["id"])
        self.assertEqual(saved["id"], s["id"])
        self.assertEqual(saved["user_id"], "user-a")
        self.assertEqual(saved["source"], "manual")

    def test_duration_is_calculated_from_the_timestamps(self):
        for minutes in (1, 59, 90, 600, 720):
            with self.subTest(minutes=minutes):
                s = mk_done(self.a["id"])
                start, end = self.times(1, minutes)
                row = queries.edit_session(s["id"], self.a["id"], start, end)
                self.assertEqual(row["duration_seconds"], minutes * 60)

    def test_seconds_are_kept(self):
        s = mk_done(self.a["id"])
        end = minute_floor(now_utc()) - timedelta(hours=1)
        row = queries.edit_session(s["id"], self.a["id"], end - timedelta(seconds=59), end)
        self.assertEqual(row["duration_seconds"], 59)

    def test_no_way_to_pass_a_duration(self):
        names = list(inspect.signature(queries.edit_session).parameters)
        self.assertEqual(names, ["session_id", "subject_id", "started_at",
                                 "ended_at", "notes"])
        s = mk_done(self.a["id"])
        start, end = self.times()
        with self.assertRaises(TypeError):
            queries.edit_session(s["id"], self.a["id"], start, end, None, 99999)

    def test_duration_uses_real_instants_across_timezones(self):
        s = mk_done(self.a["id"])
        end = minute_floor(now_utc()) - timedelta(hours=1)
        ist = timezone(timedelta(hours=5, minutes=30))
        start_ist = (end - timedelta(minutes=90)).astimezone(ist)
        row = queries.edit_session(s["id"], self.a["id"], start_ist, end)
        self.assertEqual(row["duration_seconds"], 5400)
        self.assertEqual(instant(row["started_at"]), end - timedelta(minutes=90))

    def test_empty_notes_clear_old_notes(self):
        s = mk_done(self.a["id"], notes="old")
        start, end = self.times()
        self.assertIsNone(queries.edit_session(s["id"], self.a["id"], start, end, None)["notes"])

    def test_notes_limits(self):
        s = mk_done(self.a["id"])
        start, end = self.times()
        queries.edit_session(s["id"], self.a["id"], start, end, "x" * 500)
        for bad, fragment in (("x" * 501, "500 characters"), (123, "must be text"),
                              (["a"], "must be text")):
            with self.subTest(notes=str(bad)[:5]):
                before = row_of(s["id"])
                with self.assertRaisesRegex(ValueError, fragment):
                    queries.edit_session(s["id"], self.a["id"], start, end, bad)
                self.assertEqual(row_of(s["id"]), before)

    def test_exactly_12_hours_is_allowed_and_one_second_more_is_not(self):
        s = mk_done(self.a["id"])
        end = minute_floor(now_utc()) - timedelta(minutes=1)
        row = queries.edit_session(s["id"], self.a["id"], end - timedelta(hours=12), end)
        self.assertEqual(row["duration_seconds"], TWELVE_HOURS)
        before = row_of(s["id"])
        with self.assertRaisesRegex(ValueError, "12 hours"):
            queries.edit_session(s["id"], self.a["id"],
                                 end - timedelta(hours=12, seconds=1), end)
        self.assertEqual(row_of(s["id"]), before)

    def test_invalid_input_is_refused_and_nothing_changes(self):
        s = mk_done(self.a["id"])
        start, end = self.times(2, 60)
        now = now_utc()
        cases = [
            ("naive start", (s["id"], self.a["id"], datetime(2026, 1, 1, 9), end), "valid timezone"),
            ("naive end", (s["id"], self.a["id"], start, datetime(2026, 1, 1, 10)), "valid timezone"),
            ("text start", (s["id"], self.a["id"], "2026-01-01", end), "valid timezone"),
            ("none end", (s["id"], self.a["id"], start, None), "valid timezone"),
            ("no offset", (s["id"], self.a["id"], datetime(2026, 1, 1, 9, tzinfo=NoOffset()), end),
             "valid timezone"),
            ("end equals start", (s["id"], self.a["id"], end, end), "after the start"),
            ("end before start", (s["id"], self.a["id"], end, start), "after the start"),
            ("end in future", (s["id"], self.a["id"], now - timedelta(hours=1),
                               now + timedelta(hours=1)), "future"),
            ("all in future", (s["id"], self.a["id"], now + timedelta(hours=1),
                               now + timedelta(hours=2)), "future"),
            ("bad session id", ("nope", self.a["id"], start, end), "session_id"),
            ("bad subject id", (s["id"], "nope", start, end), "subject_id"),
            ("no session id", (None, self.a["id"], start, end), "session_id"),
        ]
        before = row_of(s["id"])
        for label, args, fragment in cases:
            with self.subTest(label):
                with self.assertRaisesRegex(ValueError, fragment):
                    queries.edit_session(*args)
                self.assertEqual(row_of(s["id"]), before)

    def test_missing_session(self):
        start, end = self.times()
        with self.assertRaisesRegex(queries.DatabaseError, "not found"):
            queries.edit_session(str(uuid.uuid4()), self.a["id"], start, end)

    def test_other_users_session_cannot_be_edited(self):
        _subject, theirs = self.other_users_session()
        before = row_of(theirs["id"])
        start, end = self.times()
        with self.assertRaisesRegex(queries.DatabaseError, "not found or is not yours"):
            queries.edit_session(theirs["id"], self.a["id"], start, end, "hacked")
        self.assertEqual(row_of(theirs["id"]), before)

    def test_other_users_subject_and_missing_subject_are_refused(self):
        s = mk_done(self.a["id"])
        foreign, _ = self.other_users_session()
        start, end = self.times()
        before = row_of(s["id"])
        for subject_id in (foreign["id"], str(uuid.uuid4())):
            with self.subTest(subject=subject_id[:8]):
                with self.assertRaisesRegex(queries.DatabaseError, "not yours"):
                    queries.edit_session(s["id"], subject_id, start, end)
                self.assertEqual(row_of(s["id"]), before)

    def test_running_session_cannot_be_edited(self):
        start, end = self.times()
        running = mk_running(self.a["id"])
        corrupt_a = mk_raw_finished(self.a["id"], start.isoformat(), None, 60)
        corrupt_b = mk_raw_finished(self.a["id"], start.isoformat(), end.isoformat(), None)
        for row in (running, corrupt_a, corrupt_b):
            with self.subTest(row["id"][:6]):
                before = row_of(row["id"])
                with self.assertRaisesRegex(queries.DatabaseError, "running timer"):
                    queries.edit_session(row["id"], self.b["id"], start, end, "x")
                self.assertEqual(row_of(row["id"]), before)

    def test_session_of_an_archived_subject_can_be_edited(self):
        old = mk_subject("Old", archived=True)
        s = mk_done(old["id"])
        start, end = self.times(1, 45)
        row = queries.edit_session(s["id"], old["id"], start, end, "kept")
        self.assertEqual(row["subject_id"], old["id"])
        self.assertEqual(row["duration_seconds"], 2700)

    def test_other_sessions_are_not_touched(self):
        s = mk_done(self.a["id"], end_ago=timedelta(hours=8))
        other = mk_done(self.a["id"], end_ago=timedelta(hours=5), notes="keep")
        before = row_of(other["id"])
        start, end = self.times()
        queries.edit_session(s["id"], self.b["id"], start, end)
        self.assertEqual(row_of(other["id"]), before)

    def test_database_failure_becomes_a_friendly_error(self):
        s = mk_done(self.a["id"])
        start, end = self.times()
        self.db.fail[("study_sessions", "update")] = FakeAPIError("23514", "check")
        with self.assertRaisesRegex(queries.DatabaseError, "edit study session"):
            queries.edit_session(s["id"], self.a["id"], start, end)


# ======================================================================
# The concurrent-change guard and the timestamp equality it relies on
# ======================================================================
class EditGuard(Base):
    def attempt(self, session, mutate):
        start, end = self.times(1, 30)
        before = row_of(session["id"])
        with with_race(mutate):
            with self.assertRaisesRegex(queries.DatabaseError, "changed, deleted"):
                queries.edit_session(session["id"], self.b["id"], start, end, "mine")
        return before

    def test_ended_at_changed_in_between_is_not_overwritten(self):
        s = mk_done(self.a["id"])
        newer = (now_utc() - timedelta(hours=2)).isoformat()
        self.attempt(s, lambda: direct_update(s["id"], ended_at=newer))
        saved = row_of(s["id"])
        self.assertEqual(saved["ended_at"], newer)
        self.assertEqual(saved["subject_id"], self.a["id"])
        self.assertNotEqual(saved.get("notes"), "mine")

    def test_duration_changed_in_between_is_not_overwritten(self):
        s = mk_done(self.a["id"])
        self.attempt(s, lambda: direct_update(s["id"], duration_seconds=1))
        self.assertEqual(row_of(s["id"])["duration_seconds"], 1)

    def test_deleted_in_between(self):
        s = mk_done(self.a["id"])
        self.attempt(s, lambda: direct_delete(s["id"]))
        self.assertIsNone(row_of(s["id"]))

    def test_update_carries_id_and_both_guards(self):
        s = mk_done(self.a["id"])
        original = instant(s["ended_at"])
        start, end = self.times()
        queries.edit_session(s["id"], self.a["id"], start, end)
        updates = [r for r in REQUESTS if r[0] == "study_sessions" and r[1] == "update"]
        self.assertEqual(len(updates), 1)
        filters = updates[0][2]
        self.assertIn(("eq", "id", s["id"]), filters)
        ended = [f for f in filters if f[1] == "ended_at"]
        durations = [f for f in filters if f[1] == "duration_seconds"]
        self.assertEqual(len(ended), 1)
        self.assertEqual(instant(ended[0][2]), original)        # same INSTANT
        self.assertEqual(durations, [("eq", "duration_seconds", 5400)])
    def test_stored_z_form_comes_back_as_plus_zero_and_still_edits(self):
        s = mk_done(self.a["id"])
        stored = [r for r in FakeDB.current.tables["study_sessions"] if r["id"] == s["id"]][0]
        self.assertTrue(stored["ended_at"].endswith("Z"))       # how the app writes
        self.assertTrue(s["ended_at"].endswith("+00:00"))       # how Supabase answers
        start, end = self.times()
        queries.edit_session(s["id"], self.a["id"], start, end)  # guard still matches

    def test_microseconds_are_not_lost_in_the_guard(self):
        base = minute_floor(now_utc()) - timedelta(hours=4)
        started = (base - timedelta(minutes=30)).isoformat().replace("+00:00", ".250000+00:00")
        ended = base.isoformat().replace("+00:00", ".123456+00:00")
        row = mk_raw_finished(self.a["id"], started, ended, 1800)
        start, end = self.times()
        queries.edit_session(row["id"], self.a["id"], start, end)
        guard = [f for r in REQUESTS if r[1] == "update" for f in r[2] if f[1] == "ended_at"]
        self.assertEqual(instant(guard[0][2]).microsecond, 123456)

    def test_one_microsecond_difference_is_a_change(self):
        base = minute_floor(now_utc()) - timedelta(hours=4)
        row = mk_raw_finished(self.a["id"], (base - timedelta(minutes=30)).isoformat(),
                              base.isoformat(), 1800)
        bumped = base.isoformat().replace("+00:00", ".000001+00:00")
        start, end = self.times()
        with with_race(lambda: direct_update(row["id"], ended_at=bumped)):
            with self.assertRaisesRegex(queries.DatabaseError, "changed"):
                queries.edit_session(row["id"], self.a["id"], start, end)

    def test_timestamp_in_another_offset_matches_by_instant(self):
        base = minute_floor(now_utc()) - timedelta(hours=4)
        ist = timezone(timedelta(hours=5, minutes=30))
        row = mk_raw_finished(self.a["id"],
                              (base - timedelta(minutes=30)).astimezone(ist).isoformat(),
                              base.astimezone(ist).isoformat(), 1800)
        start, end = self.times()
        queries.edit_session(row["id"], self.a["id"], start, end)


# ======================================================================
# delete_session and discard_running_session (queries.py)
# ======================================================================
class DeleteSessionQueries(Base):
    def test_deletes_a_completed_session_only(self):
        keep = mk_done(self.a["id"], end_ago=timedelta(hours=8))
        gone = mk_done(self.a["id"])
        self.assertTrue(queries.delete_session(gone["id"]))
        self.assertIsNone(row_of(gone["id"]))
        self.assertIsNotNone(row_of(keep["id"]))

    def test_running_session_is_refused(self):
        running = mk_running(self.a["id"])
        corrupt = mk_raw_finished(self.a["id"], now_utc().isoformat(), None, None)
        for row in (running, corrupt):
            before = row_of(row["id"])
            with self.assertRaisesRegex(queries.DatabaseError, "running timer"):
                queries.delete_session(row["id"])
            self.assertEqual(row_of(row["id"]), before)

    def test_bad_missing_and_foreign_ids(self):
        _subject, theirs = self.other_users_session()
        with self.assertRaises(ValueError):
            queries.delete_session("not-a-uuid")
        with self.assertRaises(ValueError):
            queries.delete_session(None)
        for sid in (str(uuid.uuid4()), theirs["id"]):
            with self.assertRaisesRegex(queries.DatabaseError, "not found or is not yours"):
                queries.delete_session(sid)
        self.assertIsNotNone(row_of(theirs["id"]))

    def test_request_is_guarded_by_id_and_values(self):
        s = mk_done(self.a["id"])
        queries.delete_session(s["id"])
        deletes = [r for r in REQUESTS if r[1] == "delete"]
        filters = deletes[0][2]
        self.assertIn(("eq", "id", s["id"]), filters)
        self.assertEqual(instant([f for f in filters if f[1] == "ended_at"][0][2]),
                         instant(s["ended_at"]))
        self.assertIn(("eq", "duration_seconds", 5400), filters)

    def test_changed_in_between_is_not_deleted(self):
        s = mk_done(self.a["id"])
        newer = (now_utc() - timedelta(hours=2)).isoformat()
        with with_race(lambda: direct_update(s["id"], ended_at=newer)):
            with self.assertRaisesRegex(queries.DatabaseError, "changed, deleted"):
                queries.delete_session(s["id"])
        self.assertEqual(row_of(s["id"])["ended_at"], newer)

    def test_already_deleted_in_between(self):
        s = mk_done(self.a["id"])
        with with_race(lambda: direct_delete(s["id"])):
            with self.assertRaisesRegex(queries.DatabaseError, "changed, deleted"):
                queries.delete_session(s["id"])

    def test_database_failure_is_friendly(self):
        s = mk_done(self.a["id"])
        self.db.fail[("study_sessions", "delete")] = FakeAPIError("42501", "denied")
        with self.assertRaisesRegex(queries.DatabaseError, "Permission denied"):
            queries.delete_session(s["id"])
        self.assertIsNotNone(row_of(s["id"]))


class DiscardRunningQueries(Base):
    def test_discards_the_running_timer_only(self):
        done = mk_done(self.a["id"])
        running = mk_running(self.a["id"])
        self.assertTrue(queries.discard_running_session(running["id"]))
        self.assertIsNone(row_of(running["id"]))
        self.assertIsNotNone(row_of(done["id"]))

    def test_a_completed_session_is_never_discarded(self):
        done = mk_done(self.a["id"])
        before = row_of(done["id"])
        with self.assertRaisesRegex(queries.DatabaseError, "already stopped"):
            queries.discard_running_session(done["id"])
        self.assertEqual(row_of(done["id"]), before)

    def test_half_finished_rows_are_not_discarded_either(self):
        start, end = self.times()
        only_end = mk_raw_finished(self.a["id"], start.isoformat(), end.isoformat(), None)
        only_duration = mk_raw_finished(self.a["id"], start.isoformat(), None, 60)
        for row in (only_end, only_duration):
            with self.assertRaises(queries.DatabaseError):
                queries.discard_running_session(row["id"])
            self.assertIsNotNone(row_of(row["id"]))

    def test_stopped_in_between_is_not_discarded(self):
        running = mk_running(self.a["id"])
        stopped_at = now_utc().isoformat()
        self.db.before_delete = lambda: direct_update(
            running["id"], ended_at=stopped_at, duration_seconds=7200)
        with self.assertRaisesRegex(queries.DatabaseError, "already stopped"):
            queries.discard_running_session(running["id"])
        self.assertEqual(row_of(running["id"])["duration_seconds"], 7200)

    def test_bad_missing_and_foreign_ids(self):
        self.db.user = "user-b"
        sub = mk_subject("B-subject")
        theirs = mk_running(sub["id"])
        self.db.user = "user-a"
        with self.assertRaises(ValueError):
            queries.discard_running_session("nope")
        for sid in (str(uuid.uuid4()), theirs["id"]):
            with self.assertRaises(queries.DatabaseError):
                queries.discard_running_session(sid)
        self.assertIsNotNone(row_of(theirs["id"]))

    def test_request_requires_both_columns_to_be_empty(self):
        running = mk_running(self.a["id"])
        queries.discard_running_session(running["id"])
        filters = [r for r in REQUESTS if r[1] == "delete"][0][2]
        self.assertIn(("eq", "id", running["id"]), filters)
        self.assertIn(("is", "ended_at", "null"), filters)
        self.assertIn(("is", "duration_seconds", "null"), filters)


class RegressionQueries(Base):
    def test_stop_session_still_stops_once(self):
        running = mk_running(self.a["id"])
        end = now_utc()
        row = queries.stop_session(running["id"], end, 7200)
        self.assertEqual(row["duration_seconds"], 7200)
        with self.assertRaises(queries.DatabaseError):
            queries.stop_session(running["id"], end, 7300)
        with self.assertRaises(ValueError):
            queries.stop_session(mk_running(self.b["id"])["id"], end, -1)

    def test_manual_session_still_works_and_rejects_naive_times(self):
        end = minute_floor(now_utc()) - timedelta(hours=1)
        row = queries.add_manual_session(self.a["id"], end - timedelta(hours=1), end, 3600, "n")
        self.assertEqual(row["source"], "manual")
        with self.assertRaises(ValueError):
            queries.add_manual_session(self.a["id"], datetime(2026, 1, 1, 9), end, 3600)
        with self.assertRaises(ValueError):
            queries.add_manual_session(
                self.a["id"], datetime(2026, 1, 1, 9, tzinfo=NoOffset()), end, 3600)

    def test_update_session_still_exists_for_old_callers(self):
        s = mk_done(self.a["id"])
        self.assertEqual(queries.update_session(s["id"], {"notes": "hi"})["notes"], "hi")

    def test_list_sessions_sees_edits_newest_first(self):
        old = mk_done(self.a["id"], end_ago=timedelta(hours=9))
        new = mk_done(self.a["id"], end_ago=timedelta(hours=5))
        start, end = self.times(1, 30)
        queries.edit_session(old["id"], self.a["id"], start, end)
        ids = [r["id"] for r in queries.list_sessions()]
        self.assertEqual(ids, [old["id"], new["id"]])

    def test_twelve_hour_limit_is_the_same_everywhere(self):
        page = load_page("pages/3_Study_Timer.py", "timer_page_limits")
        self.assertEqual(queries.MAX_SESSION_SECONDS, TWELVE_HOURS)
        self.assertEqual(page.MAX_SESSION_SECONDS, TWELVE_HOURS)
        self.assertEqual(page.MAX_MANUAL_SECONDS, TWELVE_HOURS)


# ======================================================================
# Study Timer page helpers
# ======================================================================
class PageBase(Base):
    @classmethod
    def setUpClass(cls):
        cls.page = load_page("pages/3_Study_Timer.py", "timer_page_4a")

    def lookups(self):
        return self.page.subject_lookups(queries.list_subjects(include_archived=True))

    def prepare(self, pressed, submit):
        FST.log.clear()
        FST.buttons.clear()
        FST.pressed = set(pressed)
        W.submits = set(submit)

    def history(self, pressed=(), submit=()):
        self.prepare(pressed, submit)
        names, colors, active = self.lookups()
        self.page.render_history(names, colors, active, TZ)

    def running(self, session, pressed=(), submit=()):
        self.prepare(pressed, submit)
        names, colors, _active = self.lookups()
        self.page.render_running(session, names, colors, TZ)

    def rerun(self, function, *args, **kw):
        with self.assertRaises(RerunSignal):
            function(*args, **kw)

    def text(self, *kinds):
        return FST.text(kinds or ("warning", "info", "error", "success", "caption", "markdown"))

    def errors(self):
        return FST.text(("error",))

    def flash(self):
        return FST.session_state.get(self.page.FLASH_KEY)

    def ekey(self, field, sid):
        nonce = FST.session_state.get(self.page.EDIT_NONCE_KEY, 0)
        return "st_edit_%s_%s_%s" % (field, sid, nonce)

    def set_edit(self, sid, start=None, end=None, subject=None, notes=None):
        for prefix, moment in (("start", start), ("end", end)):
            if moment is not None:
                day, clock = local_parts(moment)
                W.values[self.ekey(prefix + "_date", sid)] = day
                W.values[self.ekey(prefix + "_time", sid)] = clock
        if subject is not None:
            W.values[self.ekey("subject", sid)] = subject
        if notes is not None:
            W.values[self.ekey("notes", sid)] = notes

    def open_editor(self, sid):
        FST.session_state[self.page.EDIT_SESSION_KEY] = sid


# ======================================================================
# Page: edit flow
# ======================================================================
class PageEdit(PageBase):
    def setUp(self):
        super().setUp()
        self.s = mk_done(self.a["id"], notes="old")
        self.sid = self.s["id"]

    def save(self):
        self.history(submit=("Save changes",))

    def assert_unchanged_with_error(self, fragment):
        self.save()
        self.assertIn(fragment, self.errors())
        self.assertEqual(row_of(self.sid)["duration_seconds"], 5400)
        self.assertEqual(FST.session_state.get(self.page.EDIT_SESSION_KEY), self.sid)

    def test_every_history_card_has_edit_and_delete(self):
        mk_done(self.a["id"], end_ago=timedelta(hours=6))
        self.history()
        self.assertEqual(FST.buttons.count("✏️ Edit"), 2)
        self.assertEqual(FST.buttons.count("🗑️ Delete"), 2)

    def test_edit_button_opens_the_editor_and_closes_delete(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        self.rerun(self.history, pressed=("st_edit_" + self.sid,))
        self.assertEqual(FST.session_state[self.page.EDIT_SESSION_KEY], self.sid)
        self.assertNotIn(self.page.DELETE_SESSION_KEY, FST.session_state)
        self.assertIsNotNone(row_of(self.sid))

    def test_form_starts_with_the_sessions_own_local_values(self):
        self.open_editor(self.sid)
        self.history()
        self.assertIn("Edit completed session", self.text())
        start_day, start_clock = local_parts(instant(self.s["started_at"]))
        end_day, end_clock = local_parts(instant(self.s["ended_at"]))
        self.assertEqual(W.seen[self.ekey("start_date", self.sid)], start_day)
        self.assertEqual(W.seen[self.ekey("start_time", self.sid)], start_clock)
        self.assertEqual(W.seen[self.ekey("end_date", self.sid)], end_day)
        self.assertEqual(W.seen[self.ekey("end_time", self.sid)], end_clock)
        self.assertEqual(W.seen[self.ekey("notes", self.sid)], "old")
        self.assertEqual(W.seen[self.ekey("subject", self.sid)], [self.a["id"], self.b["id"]])

    def test_saving_updates_the_row_and_reports_the_duration(self):
        self.open_editor(self.sid)
        start, end = self.times(4, 90)
        self.set_edit(self.sid, start=start, end=end, subject=self.b["id"], notes="  fresh  ")
        self.rerun(self.save)
        row = row_of(self.sid)
        self.assertEqual(instant(row["started_at"]), start)
        self.assertEqual(instant(row["ended_at"]), end)
        self.assertEqual(row["subject_id"], self.b["id"])
        self.assertEqual(row["notes"], "fresh")
        self.assertEqual(row["duration_seconds"], 5400)
        self.assertEqual(self.flash(), ("success", "Session updated. Duration: 1h 30m."))
        self.assertNotIn(self.page.EDIT_SESSION_KEY, FST.session_state)
        self.assertEqual(FST.session_state[self.page.EDIT_NONCE_KEY], 1)

    def test_saving_without_changes_keeps_the_values(self):
        self.open_editor(self.sid)
        before = row_of(self.sid)
        self.rerun(self.save)
        after = row_of(self.sid)
        self.assertEqual(instant(after["started_at"]), instant(before["started_at"]))
        self.assertEqual(instant(after["ended_at"]), instant(before["ended_at"]))
        self.assertEqual(after["duration_seconds"], 5400)

    def test_empty_notes_clear_the_notes(self):
        self.open_editor(self.sid)
        self.set_edit(self.sid, notes="   ")
        self.rerun(self.save)
        self.assertIsNone(row_of(self.sid)["notes"])

    def test_end_before_or_equal_to_start_is_refused(self):
        self.open_editor(self.sid)
        start, end = self.times(4, 90)
        for label, new_end in (("before", start - timedelta(hours=1)), ("equal", start)):
            with self.subTest(label):
                self.set_edit(self.sid, start=start, end=new_end)
                self.assert_unchanged_with_error("later than the start")

    def test_end_in_the_future_is_refused(self):
        self.open_editor(self.sid)
        now = minute_floor(now_utc())
        self.set_edit(self.sid, start=now - timedelta(hours=1), end=now + timedelta(hours=2))
        self.assert_unchanged_with_error("cannot end in the future")

    def test_more_than_12_hours_is_refused(self):
        self.open_editor(self.sid)
        end = minute_floor(now_utc()) - timedelta(minutes=30)
        self.set_edit(self.sid, start=end - timedelta(hours=12, minutes=5), end=end)
        self.assert_unchanged_with_error("at most 12 hours")

    def test_notes_over_500_characters_are_refused(self):
        self.open_editor(self.sid)
        self.set_edit(self.sid, notes="x" * 501)
        self.assert_unchanged_with_error("500 characters")

    def test_another_users_subject_is_refused_by_the_database_layer(self):
        foreign, _ = self.other_users_session()
        self.open_editor(self.sid)
        self.set_edit(self.sid, subject=foreign["id"])
        self.assert_unchanged_with_error("not yours")
        self.assertEqual(row_of(self.sid)["subject_id"], self.a["id"])

    def test_session_changed_elsewhere_shows_an_error_not_a_crash(self):
        self.open_editor(self.sid)
        start, end = self.times(4, 60)
        self.set_edit(self.sid, start=start, end=end)
        with with_race(lambda: direct_delete(self.sid)):
            self.save()
        self.assertIn("changed, deleted", self.errors())
        self.assertEqual(FST.session_state.get(self.page.EDIT_SESSION_KEY), self.sid)

    def test_archived_subject_stays_selectable_for_its_own_session(self):
        old = mk_subject("Old", archived=True)
        other_old = mk_subject("Other old", archived=True)
        s = mk_done(old["id"], end_ago=timedelta(hours=1))
        self.open_editor(s["id"])
        self.history()
        options = W.seen[self.ekey("subject", s["id"])]
        self.assertIn(old["id"], options)
        self.assertNotIn(other_old["id"], options)
        self.rerun(self.save)
        self.assertEqual(row_of(s["id"])["subject_id"], old["id"])

    def test_cancel_closes_the_editor_without_saving(self):
        self.open_editor(self.sid)
        start, end = self.times(4, 90)
        self.set_edit(self.sid, start=start, end=end, notes="never saved")
        before = row_of(self.sid)
        self.rerun(self.history, pressed=("st_cancel_edit",))
        self.assertNotIn(self.page.EDIT_SESSION_KEY, FST.session_state)
        self.assertEqual(row_of(self.sid), before)

    def test_unknown_or_hidden_edit_target_is_dropped(self):
        FST.session_state[self.page.EDIT_SESSION_KEY] = str(uuid.uuid4())
        self.history()
        self.assertNotIn(self.page.EDIT_SESSION_KEY, FST.session_state)

    def test_unreadable_timestamps_cannot_be_edited(self):
        direct_delete(self.sid)       # the fake database cannot sort text with dates
        bad = mk_raw_finished(self.a["id"], "garbage", now_utc().isoformat(), 600)
        self.open_editor(bad["id"])
        self.history()
        self.assertIn("could not be read", self.errors())
        self.assertEqual(row_of(bad["id"])["duration_seconds"], 600)


# ======================================================================
# Page: delete flow
# ======================================================================
class PageDelete(PageBase):
    def setUp(self):
        super().setUp()
        self.keep = mk_done(self.a["id"], end_ago=timedelta(hours=8))
        self.s = mk_done(self.a["id"])
        self.sid = self.s["id"]

    def test_delete_button_only_asks_first(self):
        FST.session_state[self.page.EDIT_SESSION_KEY] = self.sid
        self.rerun(self.history, pressed=("st_delete_" + self.sid,))
        self.assertEqual(FST.session_state[self.page.DELETE_SESSION_KEY], self.sid)
        self.assertNotIn(self.page.EDIT_SESSION_KEY, FST.session_state)
        self.assertIsNotNone(row_of(self.sid))

    def test_confirmation_text_and_buttons(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        self.history()
        self.assertIn("permanently", self.text("warning"))
        self.assertIn("This cannot be undone", self.text("warning"))
        self.assertIn("Yes, delete session", FST.buttons)
        self.assertIn("Cancel", FST.buttons)

    def test_confirm_deletes_only_that_session(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        self.rerun(self.history, pressed=("st_confirm_delete_" + self.sid,))
        self.assertIsNone(row_of(self.sid))
        self.assertIsNotNone(row_of(self.keep["id"]))
        self.assertEqual(self.flash(), ("success", "Study session deleted."))
        self.assertNotIn(self.page.DELETE_SESSION_KEY, FST.session_state)

    def test_cancel_keeps_the_session(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        self.rerun(self.history, pressed=("st_cancel_delete_" + self.sid,))
        self.assertIsNotNone(row_of(self.sid))
        self.assertNotIn(self.page.DELETE_SESSION_KEY, FST.session_state)

    def test_session_changed_elsewhere_shows_an_error(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        newer = (now_utc() - timedelta(hours=2)).isoformat()
        with with_race(lambda: direct_update(self.sid, ended_at=newer)):
            self.history(pressed=("st_confirm_delete_" + self.sid,))
        self.assertIn("changed, deleted", self.errors())
        self.assertIsNotNone(row_of(self.sid))

    def test_running_timer_cannot_be_deleted_from_history(self):
        running = mk_running(self.a["id"])
        FST.session_state[self.page.DELETE_SESSION_KEY] = running["id"]
        self.history(pressed=("st_confirm_delete_" + running["id"],))
        self.assertIsNotNone(row_of(running["id"]))
        self.assertNotIn(self.page.DELETE_SESSION_KEY, FST.session_state)

    def test_delete_failure_is_shown(self):
        FST.session_state[self.page.DELETE_SESSION_KEY] = self.sid
        self.db.fail[("study_sessions", "delete")] = FakeAPIError("42501", "denied")
        self.history(pressed=("st_confirm_delete_" + self.sid,))
        self.assertIn("Permission denied", self.errors())
        self.assertIsNotNone(row_of(self.sid))


# ======================================================================
# Page: long-running timers (more than 12 hours)
# ======================================================================
class PageLongTimer(PageBase):
    def setUp(self):
        super().setUp()
        self.keep = mk_done(self.a["id"], end_ago=timedelta(hours=30))
        self.run = mk_running(self.a["id"], started_ago=timedelta(hours=14))
        self.rid = self.run["id"]
        self.started = instant(self.run["started_at"])

    def timer(self, pressed=(), submit=()):
        self.running(queries.get_running_session(), pressed, submit)

    def assert_still_running(self):
        row = row_of(self.rid)
        self.assertIsNone(row["ended_at"])
        self.assertIsNone(row["duration_seconds"])

    def open_panel(self):
        FST.session_state[self.page.STOP_PANEL_KEY] = self.rid

    def set_end(self, moment):
        day, clock = local_parts(moment)
        W.values["st_long_end_date"], W.values["st_long_end_time"] = day, clock

    def test_warning_is_shown_for_an_over_12_hour_timer(self):
        self.timer()
        self.assertIn("more than 12 hours", self.text("warning"))
        self.assertIn("not be automatically shortened or stopped", self.text("warning"))

    def test_stop_does_not_stop_it_but_opens_the_choices(self):
        self.rerun(self.timer, pressed=("st_stop",))
        self.assert_still_running()
        self.assertEqual(FST.session_state[self.page.STOP_PANEL_KEY], self.rid)
        self.timer()
        self.assertIn("Nothing has been stopped", self.text("warning"))
        self.assertIn("Discard running timer", FST.buttons)
        self.assertIn("Cancel", FST.buttons)

    def test_choices_are_hidden_until_stop_is_pressed(self):
        self.timer()
        self.assertNotIn("Discard running timer", FST.buttons)
        self.assertNotIn("Nothing has been stopped", self.text("warning"))

    def test_stop_with_the_actual_end_time_within_12_hours(self):
        self.open_panel()
        end = self.started + timedelta(hours=5)
        self.set_end(end)
        self.rerun(self.timer, submit=("Confirm stop",))
        row = row_of(self.rid)
        self.assertEqual(instant(row["ended_at"]), end)
        self.assertEqual(row["duration_seconds"], 5 * 3600)
        self.assertEqual(self.flash(), ("success", "Timer stopped. Recorded 5h."))
        self.assertNotIn(self.page.STOP_PANEL_KEY, FST.session_state)

    def test_over_12_hours_needs_the_confirmation_box(self):
        self.open_panel()
        self.set_end(self.started + timedelta(hours=13))
        self.timer(submit=("Confirm stop",))
        self.assertIn("Please confirm the longer duration first", self.errors())
        self.assertIn("longer than 12 hours", self.text("warning"))
        self.assert_still_running()

    def test_over_12_hours_is_recorded_once_confirmed(self):
        self.open_panel()
        end = self.started + timedelta(hours=13)
        self.set_end(end)
        W.checked.add("st_long_confirm")
        self.rerun(self.timer, submit=("Confirm stop",))
        row = row_of(self.rid)
        self.assertEqual(row["duration_seconds"], 13 * 3600)
        self.assertEqual(instant(row["ended_at"]), end)
        self.assertEqual(self.flash()[1], "Timer stopped. Recorded 13h.")

    def test_end_must_be_after_the_start_and_not_in_the_future(self):
        self.open_panel()
        for label, moment, fragment in (
                ("before", self.started - timedelta(hours=1), "later than the start"),
                ("equal", self.started, "later than the start"),
                ("future", minute_floor(now_utc()) + timedelta(hours=2), "cannot be in the future")):
            with self.subTest(label):
                self.set_end(moment)
                W.checked.add("st_long_confirm")
                self.timer(submit=("Confirm stop",))
                self.assertIn(fragment, self.errors())
                self.assert_still_running()

    def test_discard_needs_the_confirmation_box(self):
        self.open_panel()
        self.timer(pressed=("st_discard_running",))
        self.assertTrue(W.disabled["st_discard_running"])
        self.assertIsNotNone(row_of(self.rid))
        self.assert_still_running()

    def test_confirmed_discard_removes_only_the_running_timer(self):
        self.open_panel()
        W.checked.add(self.page.DISCARD_CONFIRM_KEY)
        self.rerun(self.timer, pressed=("st_discard_running",))
        self.assertFalse(W.disabled["st_discard_running"])
        self.assertIsNone(row_of(self.rid))
        self.assertIsNotNone(row_of(self.keep["id"]))
        self.assertEqual(self.flash(), ("success", "The running timer was discarded."))
        self.assertNotIn(self.page.STOP_PANEL_KEY, FST.session_state)

    def test_discard_after_it_was_stopped_elsewhere_deletes_nothing(self):
        self.open_panel()
        W.checked.add(self.page.DISCARD_CONFIRM_KEY)
        session = queries.get_running_session()
        direct_update(self.rid, ended_at=now_utc().isoformat(), duration_seconds=50000)
        self.running(session, pressed=("st_discard_running",))
        self.assertIn("already stopped", self.errors())
        self.assertEqual(row_of(self.rid)["duration_seconds"], 50000)

    def test_cancel_leaves_the_timer_running(self):
        self.open_panel()
        FST.session_state[self.page.DISCARD_CONFIRM_KEY] = True
        self.rerun(self.timer, pressed=("st_cancel_long_stop",))
        self.assert_still_running()
        self.assertNotIn(self.page.STOP_PANEL_KEY, FST.session_state)
        self.assertNotIn(self.page.DISCARD_CONFIRM_KEY, FST.session_state)

    def test_unreadable_start_time_offers_no_controls(self):
        run = mk_running(self.b["id"], started_text="garbage")
        self.running(run)
        self.assertIn("start time could not be read", self.errors())
        self.assertNotIn("⏹️ Stop timer", FST.buttons)


# ======================================================================
# Page: normal timer behaviour still works
# ======================================================================
class PageNormalTimer(PageBase):
    def test_short_timer_shows_no_long_timer_warning_and_has_stop(self):
        run = mk_running(self.a["id"], started_ago=timedelta(hours=2))
        self.running(run)
        self.assertNotIn("12 hours", self.text())
        self.assertIn("⏹️ Stop timer", FST.buttons)
        self.assertIn("🔄 Refresh", FST.buttons)

    def test_stop_saves_the_session_straight_away(self):
        run = mk_running(self.a["id"], started_ago=timedelta(hours=2))
        self.rerun(self.running, run, pressed=("st_stop",))
        row = row_of(run["id"])
        self.assertIsNotNone(row["ended_at"])
        self.assertTrue(7200 <= row["duration_seconds"] < 7260)   # started on a minute mark
        self.assertEqual(self.flash(), ("success", "Timer stopped. You studied 2h."))
        self.assertNotIn(self.page.STOP_PANEL_KEY, FST.session_state)
        self.assertIsNone(queries.get_running_session())

    def test_stop_when_already_stopped_elsewhere_shows_an_error(self):
        run = mk_running(self.a["id"], started_ago=timedelta(hours=1))
        direct_update(run["id"], ended_at=now_utc().isoformat(), duration_seconds=3000)
        self.rerun(self.running, run, pressed=("st_stop",))
        self.assertEqual(self.flash()[0], "error")
        self.assertEqual(row_of(run["id"])["duration_seconds"], 3000)

    def test_exactly_at_the_limit_still_stops_normally(self):
        run = mk_running(self.a["id"], started_ago=timedelta(hours=11, minutes=59))
        self.rerun(self.running, run, pressed=("st_stop",))
        self.assertIsNotNone(row_of(run["id"])["ended_at"])
        self.assertNotIn(self.page.STOP_PANEL_KEY, FST.session_state)

    def test_start_form_starts_a_timer(self):
        self.prepare((), ("▶️ Start timer",))
        W.values["st_start_notes_0"] = "  chapter 3 "
        self.rerun(self.page.render_start_form, [self.a["id"]], {self.a["id"]: "Maths"})
        running = queries.get_running_session()
        self.assertEqual(running["subject_id"], self.a["id"])
        self.assertEqual(running["notes"], "chapter 3")
        self.assertEqual(self.flash(), ("success", "Timer started."))

    def test_start_form_refuses_long_notes(self):
        self.prepare((), ("▶️ Start timer",))
        W.values["st_start_notes_0"] = "x" * 501
        self.page.render_start_form([self.a["id"]], {self.a["id"]: "Maths"})
        self.assertIn("500 characters", self.errors())
        self.assertIsNone(queries.get_running_session())

    def test_history_hides_the_running_timer_but_shows_finished_ones(self):
        mk_running(self.a["id"])
        mk_done(self.a["id"])
        self.history()
        self.assertEqual(FST.buttons.count("✏️ Edit"), 1)


# ======================================================================
# What the mock cannot prove (also listed in the batch report)
# ======================================================================
#  * Whether the real supabase-py accepts .select() after .update() and
#    .delete(). The 3a fake was changed to accept it; a live edit and a
#    live delete in the deployed app are the only proof.
#  * How a "+00:00" timestamp inside a URL filter is encoded by the real
#    HTTP layer. These tests prove the filter value has the same instant
#    as the stored value, not how it travels over the network.
#  * Real Row Level Security, real triggers and real clocks.
if __name__ == "__main__":
    unittest.main(verbosity=2)
  
