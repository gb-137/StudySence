"""
Batch 5A tests: Attendance 2.0 query functions (class periods).

THESE ARE MOCK TESTS. They reuse the in-memory fake Supabase from
test_batch3a.py and run the REAL database/queries.py. No real Supabase
database is used and NO SQL IS EXECUTED anywhere.

On top of the 3a fake, these tests add (only while they run) a SIMULATION
of what migration 003 is meant to enforce on attendance_records:
  * new columns with their defaults,
  * the CHECK rules (class_type, times together, end after start,
    extra needs times, timetable link needs times),
  * the three partial unique indexes,
  * optionally the old "one record per subject per date" rule, which
    migration 003 keeps and migration 004 will remove.
That simulation is written by hand from the migration's design. It shows
the Python code behaves correctly IF the database behaves as designed.
It does NOT prove the SQL is valid or that PostgreSQL enforces it (see
"What the mock cannot prove" at the end of this file).

The class MigrationFileText only READS the .sql file as text. It is not
a SQL parser and not a test of SQL behaviour.

Usage:  python3 test_batch5a.py
        (or: python3 -m pytest test_batch5a.py, if pytest is installed)
"""
import ast
import copy
import hashlib
import os
import re
import unittest
from datetime import date, datetime, time
from unittest import mock

import test_batch3a as h
from test_batch3a import (FakeAPIError, FakeDB, mk_subject, new_db, queries)

DatabaseError = queries.DatabaseError
ROOT = h.TREE
D0, D1, D2 = "2026-11-09", "2026-11-10", "2026-11-11"
NEW_COLUMNS = ("class_type", "start_time", "end_time", "timetable_entry_id")


# ----------------------------------------------------------------------
# Simulation of migration 003 inside the fake database (MOCK ONLY)
# ----------------------------------------------------------------------
STATE = {"legacy_one_per_day": False}   # True = before migration 004
WRITES = []                             # (table, op, filters, payload)
_real_execute = h.Query.execute


def _with_defaults(row):
    row = dict(row)
    row.setdefault("class_type", "regular")
    for column in NEW_COLUMNS[1:]:
        row.setdefault(column, None)
    return row


def _breaks_check(row):
    start, end = row.get("start_time"), row.get("end_time")
    if row.get("class_type") not in ("regular", "extra"):
        return True
    if (start is None) != (end is None):
        return True
    if start is not None and not end > start:
        return True
    if row.get("class_type") == "extra" and start is None:
        return True
    if row.get("timetable_entry_id") is not None and start is None:
        return True
    return False


def _clashes(row, others):
    for other in others:
        if other["user_id"] != row["user_id"]:
            continue
        same_day = (other["subject_id"] == row["subject_id"]
                    and other["class_date"] == row["class_date"])
        if STATE["legacy_one_per_day"] and same_day:
            return True
        if same_day and row["start_time"] is None and other["start_time"] is None:
            return True
        if (same_day and row["start_time"] is not None
                and other["start_time"] == row["start_time"]):
            return True
        if (row["timetable_entry_id"] is not None
                and other["timetable_entry_id"] == row["timetable_entry_id"]
                and other["class_date"] == row["class_date"]):
            return True
    return False


def _execute(self):
    WRITES.append((self.name, self.op, list(self.filters),
                   copy.deepcopy(self.payload)))
    if self.name == "attendance_records" and self.db.user is not None:
        table = self.db.tables["attendance_records"]
        if self.op == "insert":
            row = _with_defaults(self.payload)
            row["user_id"] = self.db.user
            if _breaks_check(row):
                raise FakeAPIError("23514", "violates check constraint")
            if _clashes(row, table):
                raise FakeAPIError("23505", "duplicate key value")
            self.payload = row
        elif self.op == "update":
            for old in self._visible():
                new = {**old, **self.payload}
                if _breaks_check(new):
                    raise FakeAPIError("23514", "violates check constraint")
                others = [r for r in table if r["id"] != old["id"]]
                if _clashes(new, others):
                    raise FakeAPIError("23505", "duplicate key value")
    return _real_execute(self)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def mk_entry(subject_id, day=1, start="09:00:00", end="10:00:00"):
    return queries.add_timetable_entry({
        "subject_id": subject_id, "day_of_week": day,
        "start_time": start, "end_time": end})


def stored(user="user-a"):
    """The attendance rows of one user, straight from the fake tables."""
    return [copy.deepcopy(r) for r in FakeDB.current.tables["attendance_records"]
            if r["user_id"] == user]


def stored_by_id(record_id):
    """Any user's row by id, straight from the fake tables."""
    for row in FakeDB.current.tables["attendance_records"]:
        if row["id"] == record_id:
            return copy.deepcopy(row)
    return None


def attendance_writes():
    return [w for w in WRITES if w[0] == "attendance_records"
            and w[1] in ("insert", "update", "delete")]


class Base(unittest.TestCase):
    """A fresh fake database for user-a with two subjects."""
    legacy_rule = False

    def setUp(self):
        WRITES.clear()
        STATE["legacy_one_per_day"] = self.legacy_rule
        h.Query.execute = _execute
        self.db = new_db("user-a")
        self.s = mk_subject("Physics")
        self.t = mk_subject("Maths")

    def tearDown(self):
        h.Query.execute = _real_execute
        STATE["legacy_one_per_day"] = False

    def add(self, subject=None, day=D1, status="present", **kw):
        subject = subject or self.s
        return queries.add_attendance_class(subject["id"], day, status, **kw)

    def timed(self, subject=None, day=D1, start="09:00", end="10:00",
              status="present", **kw):
        return self.add(subject, day, status, start_time=start,
                        end_time=end, **kw)

    def other_user(self):
        """Create a subject and a timetable entry that belong to user-b."""
        self.db.user = "user-b"
        subject = mk_subject("B-Subject")
        entry = mk_entry(subject["id"])
        record = queries.add_attendance_class(
            subject["id"], D1, "present", start_time="09:00", end_time="10:00")
        self.db.user = "user-a"
        return subject, entry, record


# ======================================================================
# 1. Migration file: read as TEXT only (not a SQL test)
# ======================================================================
class MigrationFileText(unittest.TestCase):
    PATH = os.path.join(ROOT, "database", "migrations",
                        "003_attendance_class_periods.sql")

    @classmethod
    def setUpClass(cls):
        with open(cls.PATH, encoding="utf-8") as handle:
            cls.raw = handle.read()
        lines = [ln for ln in cls.raw.splitlines()
                 if not ln.strip().startswith("--")]
        cls.sql = re.sub(r"\s+", " ", " ".join(lines)).strip().lower()

    def test_runs_in_one_transaction(self):
        self.assertTrue(self.sql.startswith("begin;"))
        self.assertTrue(self.sql.endswith("commit;"))

    def test_adds_the_four_columns(self):
        self.assertIn("add column class_type text not null default 'regular'", self.sql)
        self.assertIn("add column start_time time,", self.sql)
        self.assertIn("add column end_time time,", self.sql)
        self.assertIn("add column timetable_entry_id uuid;", self.sql)

    def test_no_backfill_of_existing_rows(self):
        self.assertNotIn("update public.attendance_records", self.sql)
        self.assertNotIn("update ", self.sql.replace("on update", ""))

    def test_check_constraints_present(self):
        for name in ("attendance_class_type_valid", "attendance_times_together",
                     "attendance_time_order", "attendance_extra_has_times",
                     "attendance_entry_has_times"):
            self.assertIn(f"add constraint {name}", self.sql)
        self.assertIn("class_type in ('regular', 'extra')", self.sql)
        self.assertIn("(start_time is null) = (end_time is null)", self.sql)
        self.assertIn("end_time > start_time", self.sql)
        self.assertIn("class_type <> 'extra' or start_time is not null", self.sql)
        self.assertIn("timetable_entry_id is null or start_time is not null", self.sql)

    def test_three_partial_unique_indexes(self):
        indexes = re.findall(r"create unique index (\w+) on public\.attendance_records "
                             r"\(([^)]*)\) where ([^;]*);", self.sql)
        found = {name: (cols.replace(" ", ""), cond) for name, cols, cond in indexes}
        self.assertEqual(found["attendance_one_untimed_uq"],
                         ("user_id,subject_id,class_date", "start_time is null"))
        self.assertEqual(found["attendance_one_timed_uq"],
                         ("user_id,subject_id,class_date,start_time",
                          "start_time is not null"))
        self.assertEqual(found["attendance_one_per_entry_uq"],
                         ("user_id,timetable_entry_id,class_date",
                          "timetable_entry_id is not null"))
        self.assertEqual(len(indexes), 3)

    def test_old_one_per_day_rule_is_kept(self):
        self.assertNotIn("drop constraint", self.sql)
        self.assertNotIn("attendance_one_per_day", self.sql)
        self.assertNotIn("drop index", self.sql)

    def test_no_foreign_key_and_timetable_entries_untouched(self):
        self.assertNotIn("references", self.sql)
        self.assertNotIn("foreign key", self.sql)
        self.assertNotIn("alter table public.timetable_entries", self.sql)

    def test_security_objects_not_touched(self):
        for word in ("create policy", "drop policy", "alter policy", "grant ",
                     "revoke ", "row level security", "create trigger",
                     "drop trigger", "create function"):
            self.assertNotIn(word, self.sql)

    def test_only_attendance_records_is_altered(self):
        self.assertEqual(set(re.findall(r"alter table ([\w.]+)", self.sql)),
                         {"public.attendance_records"})

    def test_migrations_001_and_002_are_unchanged(self):
        expected = {
            "001_core_tables.sql":
                "e5fd693c0ba4aa54f554da8ffd465fb3c3da52a1458732b4577bd2ce810487d5",
            "002_rls_policies.sql":
                "ad5b320d1d265e8d04e6d4de05e7fc4c84e30129eb2331709d1c5a532dca7a49",
        }
        for name, digest in expected.items():
            path = os.path.join(ROOT, "database", "migrations", name)
            with open(path, "rb") as handle:
                self.assertEqual(hashlib.sha256(handle.read()).hexdigest(),
                                 digest, name)


# ======================================================================
# 2. Input checks that need no database
# ======================================================================
class InputChecks(Base):
    def test_times_must_come_as_a_pair(self):
        with self.assertRaises(ValueError):
            self.add(start_time="09:00")
        with self.assertRaises(ValueError):
            self.add(end_time="10:00")
        self.assertEqual(stored(), [])

    def test_end_must_be_after_start(self):
        for start, end in (("10:00", "10:00"), ("10:00", "09:00")):
            with self.assertRaises(ValueError):
                self.timed(start=start, end=end)
        self.assertEqual(stored(), [])

    def test_extra_class_needs_times(self):
        with self.assertRaises(ValueError):
            self.add(class_type="extra")
        self.assertEqual(stored(), [])

    def test_timetable_link_needs_times(self):
        entry = mk_entry(self.s["id"])
        with self.assertRaises(ValueError):
            self.add(timetable_entry_id=entry["id"])
        self.assertEqual(stored(), [])

    def test_bad_values_are_refused_before_any_request(self):
        before = len(WRITES)
        bad = [
            dict(status="late"), dict(class_type="bonus"),
            dict(day="2026-13-40"), dict(day=datetime(2026, 11, 10, 9, 0)),
            dict(day=None), dict(start="9am", end="10:00"),
            dict(start=time(9, 0, tzinfo=h.UTC), end="10:00"),
        ]
        for kw in bad:
            with self.subTest(kw=kw):
                day = kw.pop("day", D1)
                status = kw.pop("status", "present")
                start = kw.pop("start", None)
                end = kw.pop("end", None)
                with self.assertRaises(ValueError):
                    queries.add_attendance_class(
                        self.s["id"], day, status,
                        **({"class_type": kw["class_type"]} if "class_type" in kw else {}),
                        start_time=start, end_time=end)
        with self.assertRaises(ValueError):
            queries.add_attendance_class("not-a-uuid", D1, "present")
        self.assertEqual(len(WRITES), before)

    def test_accepts_time_objects_dates_and_drops_fractions(self):
        row = queries.add_attendance_class(
            self.s["id"], date(2026, 11, 10), "present",
            start_time=time(9, 0, 0, 500), end_time=time(10, 0))
        self.assertEqual((row["class_date"], row["start_time"], row["end_time"]),
                         (D1, "09:00:00", "10:00:00"))

    def test_user_id_can_never_be_sent(self):
        with self.assertRaises(ValueError):
            queries.insert_row("attendance_records", {
                "subject_id": self.s["id"], "class_date": D1,
                "status": "present", "user_id": "user-b"})
        with self.assertRaises(ValueError):
            queries.add_attendance_classes([{
                "subject_id": self.s["id"], "class_date": D1,
                "status": "present", "user_id": "user-b"}])
        with self.assertRaises(TypeError):
            queries.add_attendance_class(self.s["id"], D1, "present",
                                         user_id="user-b")
        self.assertEqual(stored(), [])

    def test_no_write_in_these_tests_ever_carries_user_id(self):
        entry = mk_entry(self.s["id"])
        rec = self.timed(timetable_entry_id=entry["id"])
        queries.edit_attendance_class(rec["id"], "absent", "regular",
                                      "09:00", "10:00", entry["id"])
        queries.set_attendance_class_status(rec["id"], "present")
        queries.set_attendance(self.t["id"], D1, "present")
        queries.add_attendance_classes([{
            "subject_id": self.t["id"], "class_date": D2, "status": "present",
            "start_time": "09:00", "end_time": "10:00"}])
        queries.delete_attendance_class(rec["id"])
        writes = attendance_writes()
        self.assertGreaterEqual(len(writes), 6)
        for table, op, _filters, payload in writes:
            if isinstance(payload, dict):
                self.assertNotIn("user_id", payload, (table, op))


# ======================================================================
# 3. Adding one class record
# ======================================================================
class AddClass(Base):
    def test_regular_timed_unscheduled(self):
        row = self.timed()
        self.assertEqual(row["class_type"], "regular")
        self.assertEqual((row["start_time"], row["end_time"]), ("09:00:00", "10:00:00"))
        self.assertIsNone(row["timetable_entry_id"])
        self.assertEqual(row["user_id"], "user-a")      # set by the database

    def test_extra_class(self):
        row = self.timed(class_type="extra", status="cancelled")
        self.assertEqual((row["class_type"], row["status"]), ("extra", "cancelled"))

    def test_regular_untimed_is_allowed_and_has_no_invented_times(self):
        row = self.add()
        self.assertEqual(row["class_type"], "regular")
        self.assertIsNone(row["start_time"])
        self.assertIsNone(row["end_time"])

    def test_scheduled_class_with_matching_entry(self):
        entry = mk_entry(self.s["id"])
        row = self.timed(timetable_entry_id=entry["id"])
        self.assertEqual(row["timetable_entry_id"], entry["id"])

    def test_entry_of_another_subject_is_refused(self):
        entry = mk_entry(self.t["id"])
        with self.assertRaises(ValueError) as ctx:
            self.timed(timetable_entry_id=entry["id"])
        self.assertIn("different subject", str(ctx.exception))
        self.assertEqual(stored(), [])

    def test_entry_of_another_user_is_refused(self):
        _subject, entry_b, _record = self.other_user()
        before = len(stored())
        with self.assertRaises(DatabaseError) as ctx:
            self.timed(timetable_entry_id=entry_b["id"])
        self.assertIn("does not exist, or it is not yours", str(ctx.exception))
        self.assertEqual(len(stored()), before)

    def test_missing_entry_is_refused(self):
        with self.assertRaises(DatabaseError):
            self.timed(timetable_entry_id="11111111-1111-4111-8111-111111111111")
        self.assertEqual(stored(), [])

    def test_entry_id_must_be_a_uuid(self):
        with self.assertRaises(ValueError):
            self.timed(timetable_entry_id="abc")

    def test_subject_of_another_user_is_refused(self):
        subject_b, _entry, _record = self.other_user()
        with self.assertRaises(DatabaseError):
            queries.add_attendance_class(subject_b["id"], D2, "present")
        self.assertEqual(stored(), [])

    def test_duplicate_timed_record_is_refused_with_a_clear_message(self):
        self.timed()
        with self.assertRaises(DatabaseError) as ctx:
            self.timed()
        self.assertEqual(ctx.exception.code, "23505")
        self.assertIn("already recorded", str(ctx.exception))
        self.assertEqual(len(stored()), 1)

    def test_same_entry_same_date_twice_is_refused(self):
        entry = mk_entry(self.s["id"])
        self.timed(timetable_entry_id=entry["id"])
        with self.assertRaises(DatabaseError) as ctx:
            self.timed(start="09:30", end="10:30", timetable_entry_id=entry["id"])
        self.assertEqual(ctx.exception.code, "23505")

    def test_same_entry_on_another_date_is_fine(self):
        entry = mk_entry(self.s["id"])
        self.timed(day=D1, timetable_entry_id=entry["id"])
        self.timed(day=D2, timetable_entry_id=entry["id"])
        self.assertEqual(len(stored()), 2)

    def test_several_periods_one_day_after_migration_004(self):
        self.timed(start="09:00", end="10:00")
        self.timed(start="10:00", end="11:00")
        self.timed(start="14:00", end="15:00", class_type="extra")
        self.assertEqual(len(stored()), 3)

    def test_untimed_and_timed_can_coexist_after_migration_004(self):
        self.add()
        self.timed()
        self.assertEqual(len(stored()), 2)

    def test_database_errors_are_not_swallowed(self):
        self.db.fail[("attendance_records", "insert")] = FakeAPIError(
            "42501", "permission denied")
        with self.assertRaises(DatabaseError) as ctx:
            self.timed()
        self.assertEqual(ctx.exception.code, "42501")

    def test_database_check_violation_is_reported(self):
        # Pretend the Python checks were bypassed: the database rule still stops it.
        with self.assertRaises(DatabaseError) as ctx:
            queries.insert_row("attendance_records", {
                "subject_id": self.s["id"], "class_date": D1, "status": "present",
                "class_type": "extra"})
        self.assertEqual(ctx.exception.code, "23514")

    def test_not_logged_in_is_not_hidden(self):
        self.db.user = None
        with self.assertRaises(DatabaseError) as ctx:
            self.timed()
        self.assertEqual(ctx.exception.code, "PGRST301")


class AddClassBeforeMigration004(Base):
    """Migration 003 keeps the old rule, so only one record per day fits."""
    legacy_rule = True

    def test_second_record_same_day_is_refused_and_says_why(self):
        self.timed(start="09:00", end="10:00")
        with self.assertRaises(DatabaseError) as ctx:
            self.timed(start="10:00", end="11:00")
        self.assertEqual(ctx.exception.code, "23505")
        self.assertIn("migration 004", str(ctx.exception))
        self.assertEqual(len(stored()), 1)

    def test_a_different_day_or_subject_still_works(self):
        self.timed(day=D1)
        self.timed(day=D2)
        self.timed(self.t, day=D1)
        self.assertEqual(len(stored()), 3)


# ======================================================================
# 4. Legacy whole-day functions never touch timed records
# ======================================================================
class LegacyFunctions(Base):
    def test_set_attendance_creates_untimed_regular_record(self):
        row = queries.set_attendance(self.s["id"], D1, "present")
        self.assertEqual(row["class_type"], "regular")
        self.assertIsNone(row["start_time"])
        self.assertIsNone(row["timetable_entry_id"])

    def test_set_attendance_updates_the_existing_untimed_record(self):
        first = queries.set_attendance(self.s["id"], D1, "present")
        second = queries.set_attendance(self.s["id"], D1, "absent")
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(second["status"], "absent")
        self.assertEqual(len(stored()), 1)

    def test_set_attendance_never_overwrites_a_timed_record(self):
        timed = self.timed(status="present")
        legacy = queries.set_attendance(self.s["id"], D1, "absent")
        self.assertNotEqual(legacy["id"], timed["id"])         # a NEW untimed row
        self.assertIsNone(legacy["start_time"])
        self.assertEqual(stored_by_id(timed["id"])["status"], "present")
        self.assertEqual(stored_by_id(timed["id"])["start_time"], "09:00:00")

    def test_lookup_asks_specifically_for_untimed_records(self):
        queries.set_attendance(self.s["id"], D1, "present")
        selects = [w for w in WRITES if w[0] == "attendance_records"
                   and w[1] == "select"]
        self.assertTrue(selects)
        self.assertIn(("is", "start_time", "null"), selects[-1][2])
        self.assertIn(("eq", "class_date", D1), selects[-1][2])

    def test_update_only_if_still_untimed(self):
        queries.set_attendance(self.s["id"], D1, "present")
        updates = [w for w in WRITES if w[1] == "update"
                   and w[0] == "attendance_records"]
        self.assertEqual(updates, [])
        queries.set_attendance(self.s["id"], D1, "absent")
        updates = [w for w in WRITES if w[1] == "update"
                   and w[0] == "attendance_records"]
        self.assertIn(("is", "start_time", "null"), updates[0][2])

    def test_finder_returns_untimed_only_and_only_for_that_date(self):
        timed = self.timed(day=D1)
        self.assertIsNone(queries._find_attendance(self.s["id"], D1))
        untimed = self.add(day=D1)
        self.add(day=D2)
        found = queries._find_attendance(self.s["id"], D1)
        self.assertEqual(found["id"], untimed["id"])
        self.assertNotEqual(found["id"], timed["id"])
        self.assertIsNone(queries._find_attendance(self.s["id"], D0))

    def test_race_record_becomes_timed_after_lookup(self):
        untimed = queries.set_attendance(self.s["id"], D1, "present")
        stale = dict(untimed)                       # what the lookup saw
        for row in FakeDB.current.tables["attendance_records"]:
            if row["id"] == untimed["id"]:          # another tab adds times
                row.update(start_time="09:00:00", end_time="10:00:00")
        with mock.patch.object(queries, "_find_attendance", return_value=stale):
            with self.assertRaises(DatabaseError):
                queries.set_attendance(self.s["id"], D1, "absent")
        self.assertEqual(stored_by_id(untimed["id"])["status"], "present")

    def test_delete_attendance_deletes_untimed(self):
        row = self.add()
        self.assertTrue(queries.delete_attendance(row["id"]))
        self.assertEqual(stored(), [])

    def test_delete_attendance_refuses_timed_records(self):
        row = self.timed()
        with self.assertRaises(DatabaseError) as ctx:
            queries.delete_attendance(row["id"])
        self.assertIn("timed class record", str(ctx.exception))
        self.assertEqual(len(stored()), 1)

    def test_delete_attendance_guard_if_record_becomes_timed_midway(self):
        row = self.add()
        real = queries.fetch_by_id

        def wrapper(table, row_id):
            found = real(table, row_id)             # reads it as untimed
            for stored_row in FakeDB.current.tables["attendance_records"]:
                stored_row.update(start_time="09:00:00", end_time="10:00:00")
            return found

        with mock.patch.object(queries, "fetch_by_id", wrapper):
            with self.assertRaises(DatabaseError):
                queries.delete_attendance(row["id"])
        self.assertEqual(len(stored()), 1)

    def test_delete_attendance_not_found_and_other_user(self):
        _s, _e, record_b = self.other_user()
        with self.assertRaises(DatabaseError):
            queries.delete_attendance(record_b["id"])
        with self.assertRaises(DatabaseError):
            queries.delete_attendance("11111111-1111-4111-8111-111111111111")
        with self.assertRaises(ValueError):
            queries.delete_attendance("nope")
        self.db.user = "user-b"
        self.assertEqual(len(queries.list_attendance()), 1)

    def test_list_attendance_still_returns_every_record_by_date(self):
        self.add(day=D2)
        self.timed(day=D1)
        self.add(self.t, day=D0)
        rows = queries.list_attendance()
        self.assertEqual([r["class_date"] for r in rows], [D0, D1, D2])
        self.assertEqual(len(queries.list_attendance(subject_id=self.s["id"])), 2)
        self.assertEqual(
            len(queries.list_attendance(date_from=D1, date_to=D1)), 1)

    def test_set_attendance_validates_status(self):
        with self.assertRaises(ValueError):
            queries.set_attendance(self.s["id"], D1, "late")


class LegacyFunctionsBeforeMigration004(Base):
    legacy_rule = True

    def test_set_attendance_does_not_overwrite_timed_and_explains(self):
        timed = self.timed(status="present")
        with self.assertRaises(DatabaseError) as ctx:
            queries.set_attendance(self.s["id"], D1, "absent")
        self.assertEqual(ctx.exception.code, "23505")
        self.assertIn("never changes timed records", str(ctx.exception))
        row = stored_by_id(timed["id"])
        self.assertEqual((row["status"], row["start_time"]), ("present", "09:00:00"))
        self.assertEqual(len(stored()), 1)

    def test_old_behaviour_for_untimed_is_unchanged(self):
        first = queries.set_attendance(self.s["id"], D1, "present")
        again = queries.set_attendance(self.s["id"], D1, "cancelled")
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["status"], "cancelled")

    def test_other_tab_saved_untimed_first(self):
        # insert hits the duplicate rule, then the lookup finds the untimed row
        first = self.add()
        with mock.patch.object(queries, "_find_attendance",
                               side_effect=[None, first]):
            row = queries.set_attendance(self.s["id"], D1, "absent")
        self.assertEqual(row["id"], first["id"])
        self.assertEqual(row["status"], "absent")


# ======================================================================
# 5. Listing, finding and date scoping
# ======================================================================
class ListingAndFinding(Base):
    def seed(self):
        self.u0 = self.add(day=D0)                                   # untimed
        self.a10 = self.timed(day=D1, start="10:00", end="11:00")
        self.a09 = self.timed(day=D1, start="09:00", end="10:00",
                              status="absent")
        self.ux = self.add(day=D1)                                   # untimed
        self.ex = self.timed(day=D2, start="15:00", end="16:00",
                             class_type="extra")
        self.m = self.timed(self.t, day=D1, start="09:00", end="10:00")

    def ids(self, rows):
        return [r["id"] for r in rows]

    def test_order_is_date_then_start_time_with_untimed_last(self):
        self.seed()
        rows = queries.list_attendance_classes(subject_id=self.s["id"])
        self.assertEqual(self.ids(rows),
                         [self.u0["id"], self.a09["id"], self.a10["id"],
                          self.ux["id"], self.ex["id"]])

    def test_filters(self):
        self.seed()
        s = self.s["id"]
        by = lambda **kw: set(self.ids(queries.list_attendance_classes(subject_id=s, **kw)))
        self.assertEqual(by(class_type="extra"), {self.ex["id"]})
        self.assertEqual(by(status="absent"), {self.a09["id"]})
        self.assertEqual(by(timed=False), {self.u0["id"], self.ux["id"]})
        self.assertEqual(by(timed=True),
                         {self.a09["id"], self.a10["id"], self.ex["id"]})
        self.assertEqual(by(date_from=D1, date_to=D1),
                         {self.a09["id"], self.a10["id"], self.ux["id"]})
        self.assertEqual(by(date_from=date(2026, 11, 11)), {self.ex["id"]})
        self.assertEqual(len(queries.list_attendance_classes()), 6)

    def test_bad_filter_values(self):
        for kw in ({"class_type": "x"}, {"status": "x"}, {"date_from": "soon"}):
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    queries.list_attendance_classes(**kw)

    def test_other_users_records_are_invisible(self):
        _s, _e, record_b = self.other_user()
        self.timed()
        self.assertEqual(len(queries.list_attendance_classes()), 1)
        self.assertIsNone(queries.get_attendance_class(record_b["id"]))

    def test_get_attendance_class(self):
        row = self.timed()
        self.assertEqual(queries.get_attendance_class(row["id"])["id"], row["id"])
        self.assertIsNone(queries.get_attendance_class(
            "11111111-1111-4111-8111-111111111111"))

    def test_find_untimed_is_public_scoped_and_never_returns_timed(self):
        self.assertIsNone(queries.find_untimed_attendance(self.s["id"], D1))
        timed = self.timed(day=D1)
        self.assertIsNone(queries.find_untimed_attendance(self.s["id"], D1))
        untimed = self.add(day=D1)
        self.add(day=D2)
        found = queries.find_untimed_attendance(self.s["id"], date(2026, 11, 10))
        self.assertEqual(found["id"], untimed["id"])
        self.assertNotEqual(found["id"], timed["id"])
        self.assertIsNone(queries.find_untimed_attendance(self.t["id"], D1))

    def test_find_for_timetable_entry_is_scoped_to_the_date(self):
        entry = mk_entry(self.s["id"])
        d1 = self.timed(day=D1, timetable_entry_id=entry["id"])
        d2 = self.timed(day=D2, timetable_entry_id=entry["id"])
        self.assertEqual(queries.find_attendance_for_timetable_entry(
            entry["id"], D1)["id"], d1["id"])
        self.assertEqual(queries.find_attendance_for_timetable_entry(
            entry["id"], D2)["id"], d2["id"])
        self.assertIsNone(queries.find_attendance_for_timetable_entry(
            entry["id"], D0))

    def test_a_record_is_found_only_for_its_own_entry(self):
        e1 = mk_entry(self.s["id"], start="09:00:00", end="10:00:00")
        e2 = mk_entry(self.s["id"], start="10:00:00", end="11:00:00")
        r1 = self.timed(start="09:00", end="10:00", timetable_entry_id=e1["id"])
        self.timed(start="10:00", end="11:00")           # unscheduled, no link
        self.assertEqual(queries.find_attendance_for_timetable_entry(
            e1["id"], D1)["id"], r1["id"])
        self.assertIsNone(queries.find_attendance_for_timetable_entry(
            e2["id"], D1))

    def test_two_records_for_one_entry_is_an_error_not_a_guess(self):
        entry = mk_entry(self.s["id"])
        first = self.timed(timetable_entry_id=entry["id"])
        clone = dict(FakeDB.current.tables["attendance_records"][0])
        clone.update(id="22222222-2222-4222-8222-222222222222",
                     start_time="11:00:00", end_time="12:00:00")
        FakeDB.current.tables["attendance_records"].append(clone)
        with self.assertRaises(DatabaseError):
            queries.find_attendance_for_timetable_entry(entry["id"], D1)
        self.assertEqual(first["timetable_entry_id"], entry["id"])

    def test_find_functions_validate_input(self):
        with self.assertRaises(ValueError):
            queries.find_untimed_attendance("x", D1)
        with self.assertRaises(ValueError):
            queries.find_untimed_attendance(self.s["id"], "tomorrow")
        with self.assertRaises(ValueError):
            queries.find_attendance_for_timetable_entry("x", D1)


# ======================================================================
# 6. Editing
# ======================================================================
class EditClass(Base):
    def test_change_times_and_status(self):
        row = self.timed()
        new = queries.edit_attendance_class(row["id"], "absent", "regular",
                                            "10:00", "11:00")
        self.assertEqual((new["status"], new["start_time"], new["end_time"]),
                         ("absent", "10:00:00", "11:00:00"))
        self.assertEqual((new["subject_id"], new["class_date"], new["id"]),
                         (row["subject_id"], row["class_date"], row["id"]))

    def test_make_it_extra_and_back(self):
        row = self.timed()
        extra = queries.edit_attendance_class(row["id"], "present", "extra",
                                              "09:00", "10:00")
        self.assertEqual(extra["class_type"], "extra")
        with self.assertRaises(ValueError):          # extra needs times
            queries.edit_attendance_class(row["id"], "present", "extra", None, None)
        self.assertEqual(stored_by_id(row["id"])["class_type"], "extra")

    def test_clear_times_and_link_values_replace_the_old_ones(self):
        entry = mk_entry(self.s["id"])
        row = self.timed(timetable_entry_id=entry["id"])
        new = queries.edit_attendance_class(row["id"], "present", "regular",
                                            None, None, None)
        self.assertIsNone(new["start_time"])
        self.assertIsNone(new["end_time"])
        self.assertIsNone(new["timetable_entry_id"])

    def test_add_times_to_an_old_untimed_record(self):
        old = queries.set_attendance(self.s["id"], D1, "present")
        new = queries.edit_attendance_class(old["id"], "present", "regular",
                                            "09:00", "10:00")
        self.assertEqual(new["id"], old["id"])
        self.assertEqual(new["start_time"], "09:00:00")

    def test_link_to_entry_of_same_subject(self):
        row = self.timed()
        entry = mk_entry(self.s["id"])
        new = queries.edit_attendance_class(row["id"], "present", "regular",
                                            "09:00", "10:00", entry["id"])
        self.assertEqual(new["timetable_entry_id"], entry["id"])

    def test_entry_of_other_subject_or_user_is_refused_and_nothing_changes(self):
        row = self.timed()
        before = stored_by_id(row["id"])
        wrong_subject = mk_entry(self.t["id"])
        with self.assertRaises(ValueError):
            queries.edit_attendance_class(row["id"], "present", "regular",
                                          "09:00", "10:00", wrong_subject["id"])
        _s, entry_b, _r = self.other_user()
        with self.assertRaises(DatabaseError):
            queries.edit_attendance_class(row["id"], "present", "regular",
                                          "09:00", "10:00", entry_b["id"])
        self.assertEqual(stored_by_id(row["id"]), before)

    def test_invalid_combinations_change_nothing(self):
        row = self.timed()
        before = stored_by_id(row["id"])
        bad = [("late", "regular", "09:00", "10:00"),
               ("present", "bonus", "09:00", "10:00"),
               ("present", "regular", "10:00", "09:00"),
               ("present", "regular", "09:00", None)]
        for args in bad:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    queries.edit_attendance_class(row["id"], *args)
        self.assertEqual(stored_by_id(row["id"]), before)

    def test_collision_with_another_record_is_refused_and_original_kept(self):
        self.timed(start="09:00", end="10:00")
        other = self.timed(start="10:00", end="11:00")
        with self.assertRaises(DatabaseError) as ctx:
            queries.edit_attendance_class(other["id"], "present", "regular",
                                          "09:00", "10:00")
        self.assertEqual(ctx.exception.code, "23505")
        self.assertEqual(stored_by_id(other["id"])["start_time"], "10:00:00")

    def test_editing_a_record_to_its_own_values_is_not_a_clash(self):
        row = self.timed()
        new = queries.edit_attendance_class(row["id"], "present", "regular",
                                            "09:00", "10:00")
        self.assertEqual(new["id"], row["id"])

    def test_other_users_and_missing_records(self):
        _s, _e, record_b = self.other_user()
        with self.assertRaises(DatabaseError):
            queries.edit_attendance_class(record_b["id"], "absent", "regular",
                                          "09:00", "10:00")
        with self.assertRaises(DatabaseError):
            queries.edit_attendance_class(
                "11111111-1111-4111-8111-111111111111", "present", "regular",
                None, None)
        with self.assertRaises(ValueError):
            queries.edit_attendance_class("nope", "present", "regular", None, None)
        self.assertEqual(stored_by_id(record_b["id"])["status"], "present")

    def test_edit_targets_one_record_by_id(self):
        keep = self.timed(start="09:00", end="10:00")
        row = self.timed(start="10:00", end="11:00")
        WRITES.clear()
        queries.edit_attendance_class(row["id"], "absent", "regular",
                                      "10:00", "11:00")
        update = [w for w in WRITES if w[1] == "update"][0]
        self.assertIn(("eq", "id", row["id"]), update[2])
        self.assertEqual(stored_by_id(keep["id"])["status"], "present")

    def test_database_error_is_not_swallowed(self):
        row = self.timed()
        self.db.fail[("attendance_records", "update")] = FakeAPIError(
            "42501", "denied")
        with self.assertRaises(DatabaseError) as ctx:
            queries.edit_attendance_class(row["id"], "absent", "regular",
                                          "09:00", "10:00")
        self.assertEqual(ctx.exception.code, "42501")

    def test_set_status_works_for_timed_and_untimed_only_changes_status(self):
        timed = self.timed()
        untimed = self.add(self.t)
        a = queries.set_attendance_class_status(timed["id"], "cancelled")
        b = queries.set_attendance_class_status(untimed["id"], "absent")
        self.assertEqual((a["status"], a["start_time"]), ("cancelled", "09:00:00"))
        self.assertEqual((b["status"], b["start_time"]), ("absent", None))
        with self.assertRaises(ValueError):
            queries.set_attendance_class_status(timed["id"], "late")
        with self.assertRaises(DatabaseError):
            queries.set_attendance_class_status(
                "11111111-1111-4111-8111-111111111111", "present")


# ======================================================================
# 7. Deleting
# ======================================================================
class DeleteClass(Base):
    def test_delete_timed_and_untimed(self):
        a, b = self.timed(), self.add(self.t)
        self.assertTrue(queries.delete_attendance_class(a["id"]))
        self.assertTrue(queries.delete_attendance_class(b["id"]))
        self.assertEqual(stored(), [])

    def test_delete_targets_only_that_record(self):
        keep = self.timed(start="09:00", end="10:00")
        gone = self.timed(start="10:00", end="11:00")
        WRITES.clear()
        queries.delete_attendance_class(gone["id"])
        delete = [w for w in WRITES if w[1] == "delete"][0]
        self.assertIn(("eq", "id", gone["id"]), delete[2])
        self.assertEqual([r["id"] for r in stored()], [keep["id"]])

    def test_other_users_missing_and_bad_ids(self):
        _s, _e, record_b = self.other_user()
        with self.assertRaises(DatabaseError):
            queries.delete_attendance_class(record_b["id"])
        with self.assertRaises(DatabaseError):
            queries.delete_attendance_class("11111111-1111-4111-8111-111111111111")
        with self.assertRaises(ValueError):
            queries.delete_attendance_class("nope")
        self.db.user = "user-b"
        self.assertEqual(len(queries.list_attendance_classes()), 1)

    def test_database_error_is_not_swallowed(self):
        row = self.timed()
        self.db.fail[("attendance_records", "delete")] = FakeAPIError(
            "42501", "denied")
        with self.assertRaises(DatabaseError):
            queries.delete_attendance_class(row["id"])
        self.assertEqual(len(stored()), 1)


# ======================================================================
# 8. Saving several records at once (NOT atomic)
# ======================================================================
class BatchSave(Base):
    def item(self, subject=None, day=D1, start="09:00", end="10:00", **kw):
        item = {"subject_id": (subject or self.s)["id"], "class_date": day,
                "status": "present"}
        if start is not None:
            item.update(start_time=start, end_time=end)
        item.update(kw)
        return item

    def test_all_saved(self):
        result = queries.add_attendance_classes([
            self.item(start="09:00", end="10:00"),
            self.item(start="10:00", end="11:00"),
            self.item(self.t, start="09:00", end="10:00")])
        self.assertTrue(result.ok)
        self.assertEqual([i for i, _ in result.saved], [0, 1, 2])
        self.assertEqual(result.failed, [])
        self.assertEqual(len(stored()), 3)

    def test_partial_failure_is_reported_and_saved_rows_stay(self):
        self.timed(start="10:00", end="11:00")                    # already there
        result = queries.add_attendance_classes([
            self.item(start="09:00", end="10:00"),
            self.item(start="10:00", end="11:00"),                # duplicate
            self.item(start="11:00", end="12:00")])
        self.assertFalse(result.ok)
        self.assertEqual([i for i, _ in result.saved], [0, 2])
        self.assertEqual([i for i, _ in result.failed], [1])
        error = result.failed[0][1]
        self.assertIsInstance(error, DatabaseError)
        self.assertEqual(error.code, "23505")
        self.assertEqual(len(stored()), 3)                        # no rollback

    def test_unexpected_error_midway_does_not_lose_saved_rows(self):
        real = queries.insert_row
        calls = {"n": 0}

        def flaky(table, values):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("network dropped")
            return real(table, values)

        with mock.patch.object(queries, "insert_row", flaky):
            result = queries.add_attendance_classes([
                self.item(start="09:00", end="10:00"),
                self.item(start="10:00", end="11:00"),
                self.item(start="11:00", end="12:00")])
        self.assertEqual([i for i, _ in result.saved], [0, 2])
        self.assertEqual([i for i, _ in result.failed], [1])
        self.assertIsInstance(result.failed[0][1], RuntimeError)
        self.assertFalse(result.ok)

    def test_bad_item_means_nothing_is_saved(self):
        with self.assertRaises(ValueError) as ctx:
            queries.add_attendance_classes([
                self.item(start="09:00", end="10:00"),
                self.item(start="11:00", end="10:00")])
        self.assertIn("Item 2", str(ctx.exception))
        self.assertEqual(stored(), [])

    def test_clash_inside_the_batch_means_nothing_is_saved(self):
        with self.assertRaises(ValueError) as ctx:
            queries.add_attendance_classes([
                self.item(start="09:00", end="10:00"),
                self.item(start="10:00", end="11:00"),
                self.item(start="09:00", end="09:30")])
        self.assertIn("Items 1 and 3", str(ctx.exception))
        self.assertEqual(stored(), [])
        with self.assertRaises(ValueError):                       # two untimed
            queries.add_attendance_classes([
                self.item(start=None), self.item(start=None)])
        self.assertEqual(stored(), [])

    def test_same_entry_same_date_inside_the_batch(self):
        entry = mk_entry(self.s["id"])
        with self.assertRaises(ValueError) as ctx:
            queries.add_attendance_classes([
                self.item(start="09:00", end="10:00", timetable_entry_id=entry["id"]),
                self.item(start="09:30", end="10:30", timetable_entry_id=entry["id"])])
        self.assertIn("same timetable entry", str(ctx.exception))
        self.assertEqual(stored(), [])
        result = queries.add_attendance_classes([                 # other date is fine
            self.item(day=D1, timetable_entry_id=entry["id"]),
            self.item(day=D2, timetable_entry_id=entry["id"])])
        self.assertTrue(result.ok)

    def test_database_checks_happen_before_any_write(self):
        _subject_b, entry_b, _record = self.other_user()
        wrong_entry = mk_entry(self.t["id"])
        with self.assertRaises(DatabaseError) as ctx:
            queries.add_attendance_classes([
                self.item(start="09:00", end="10:00"),
                self.item(start="10:00", end="11:00",
                          timetable_entry_id=entry_b["id"])])
        self.assertIn("Item 2", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            queries.add_attendance_classes([
                self.item(start="09:00", end="10:00"),
                self.item(start="10:00", end="11:00",
                          timetable_entry_id=wrong_entry["id"])])
        self.assertIn("Item 2", str(ctx.exception))
        self.assertEqual(stored(), [])

    def test_other_users_subject_in_the_batch_saves_nothing(self):
        subject_b, _e, _r = self.other_user()
        before = len(stored())
        with self.assertRaises(DatabaseError):
            queries.add_attendance_classes([
                self.item(), self.item(subject_b, start="09:00", end="10:00")])
        self.assertEqual(len(stored()), before)

    def test_input_shape_errors(self):
        for bad in ([], None, "x", [1], [{"subject_id": self.s["id"]}],
                    [dict(self.item(), colour="red")]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    queries.add_attendance_classes(bad)

    def test_the_docstring_says_it_is_not_atomic(self):
        self.assertIn("NOT ATOMIC", queries.add_attendance_classes.__doc__)
        self.assertIn("no rollback", queries.add_attendance_classes.__doc__.lower())


# ======================================================================
# 9. Labels (no invented times, no wrong "unscheduled")
# ======================================================================
class Labels(Base):
    def label(self, **row):
        return queries.describe_attendance_record(row)

    def test_extra(self):
        self.assertEqual(
            self.label(class_type="extra", start_time="14:00:00",
                       end_time="15:00:00"),
            {"class_label": "Extra", "time_label": "14:00–15:00"})

    def test_regular_scheduled(self):
        self.assertEqual(
            self.label(class_type="regular", start_time="09:00:00",
                       end_time="10:00:00", timetable_entry_id="abc"),
            {"class_label": "Regular – scheduled", "time_label": "09:00–10:00"})

    def test_regular_unscheduled(self):
        self.assertEqual(
            self.label(class_type="regular", start_time="09:00:00",
                       end_time="10:00:00", timetable_entry_id=None),
            {"class_label": "Regular – unscheduled", "time_label": "09:00–10:00"})

    def test_legacy_untimed_is_regular_and_time_not_recorded(self):
        for row in ({"class_type": "regular", "start_time": None,
                     "end_time": None, "timetable_entry_id": None},
                    {}):                      # a row from before migration 003
            with self.subTest(row=row):
                self.assertEqual(queries.describe_attendance_record(row),
                                 {"class_label": "Regular",
                                  "time_label": "Time not recorded"})

    def test_untimed_is_never_called_unscheduled(self):
        labels = self.label(class_type="regular", start_time=None,
                            end_time=None, timetable_entry_id=None)
        self.assertNotIn("unscheduled", labels["class_label"].lower())

    def test_extra_wins_even_if_it_has_a_link(self):
        self.assertEqual(self.label(class_type="extra", start_time="14:00:00",
                                    end_time="15:00:00",
                                    timetable_entry_id="abc")["class_label"],
                         "Extra")

    def test_real_rows_from_the_fake_database(self):
        entry = mk_entry(self.s["id"])
        legacy = queries.set_attendance(self.s["id"], D0, "present")
        sched = self.timed(day=D1, timetable_entry_id=entry["id"])
        unsched = self.timed(day=D2)
        extra = self.timed(day=D2, start="15:00", end="16:00", class_type="extra")
        got = [queries.describe_attendance_record(r)["class_label"]
               for r in (legacy, sched, unsched, extra)]
        self.assertEqual(got, ["Regular", "Regular – scheduled",
                               "Regular – unscheduled", "Extra"])


# =====================================================================
# 10. Existing behaviour that must keep working
# ======================================================================
  class Compatibility(Base):
    def test_subject_dependency_counts_include_timed_records(self):
        self.timed(start="09:00", end="10:00")
        self.timed(start="10:00", end="11:00")
        self.add(day=D0)
        counts = queries.count_subject_dependents(self.s["id"])
        self.assertEqual(counts["attendance_records"], 3)
        self.assertEqual(set(counts), set(h.CHILD_TABLES))
        self.assertEqual(queries.describe_dependents(counts),
                         ["3 attendance records"])

    def test_subject_with_timed_attendance_cannot_be_deleted(self):
        self.timed()
        with self.assertRaises(queries.SubjectInUseError) as ctx:
            queries.delete_subject(self.s["id"])
        self.assertEqual(ctx.exception.counts["attendance_records"], 1)
        self.assertEqual(len(stored()), 1)

    def test_subject_can_be_deleted_after_its_attendance_is_removed(self):
        row = self.timed()
        queries.delete_attendance_class(row["id"])
        self.assertTrue(queries.delete_subject(self.s["id"]))

    def test_table_columns_and_choices(self):
        self.assertEqual(
            queries.TABLE_COLUMNS["attendance_records"],
            {"subject_id", "class_date", "status", "class_type", "start_time",
             "end_time", "timetable_entry_id"})
        self.assertEqual(queries.CHOICES[("attendance_records", "class_type")],
                         {"regular", "extra"})
        self.assertEqual(queries.CHOICES[("attendance_records", "status")],
                         {"present", "absent", "cancelled"})
        for forbidden in ("user_id", "id", "created_at"):
            self.assertNotIn(forbidden, queries.TABLE_COLUMNS["attendance_records"])

    def test_every_name_other_code_imports_from_queries_still_exists(self):
        names = set()
        for folder in (".", "pages", "utils"):
            path = os.path.join(ROOT, folder)
            for file_name in sorted(os.listdir(path)):
                if not file_name.endswith(".py") or file_name.startswith("test_"):
                    continue
                tree = ast.parse(open(os.path.join(path, file_name),
                                      encoding="utf-8").read())
                for node in ast.walk(tree):
                    if (isinstance(node, ast.ImportFrom)
                            and node.module == "database.queries"):
                        names.update(a.name for a in node.names)
                    if (isinstance(node, ast.Attribute)
                            and isinstance(node.value, ast.Name)
                            and node.value.id == "queries"):
                        names.add(node.attr)
        self.assertTrue({"set_attendance", "delete_attendance",
                         "list_attendance"} <= names)
        missing = sorted(n for n in names if not hasattr(queries, n))
        self.assertEqual(missing, [])

    def test_legacy_attendance_functions_keep_their_signatures(self):
        import inspect
        self.assertEqual(list(inspect.signature(queries.set_attendance).parameters),
                         ["subject_id", "class_date", "status"])
        self.assertEqual(list(inspect.signature(queries.delete_attendance).parameters),
                         ["record_id"])
        self.assertEqual(list(inspect.signature(queries.list_attendance).parameters),
                         ["subject_id", "date_from", "date_to"])

    def test_other_tables_are_unaffected(self):
        row = queries.add_plan({"subject_id": self.s["id"], "title": "Revise",
                                "planned_date": D1, "start_time": "09:00:00",
                                "end_time": "10:00:00"})
        self.assertEqual(row["title"], "Revise")
        with self.assertRaises(ValueError):
            queries.add_plan({"subject_id": self.s["id"], "title": "x",
                              "planned_date": D1, "start_time": "09:00:00",
                              "end_time": "10:00:00", "class_type": "extra"})
        self.assertIn(
            "timetable_entry_id",
            queries.TABLE_COLUMNS["attendance_records"])
        self.assertNotIn(
            "timetable_entry_id", queries.TABLE_COLUMNS["study_plans"])


# ----------------------------------------------------------------------
# What the mock cannot prove
# ----------------------------------------------------------------------
# * That migration 003 is valid PostgreSQL, or that it runs without errors
#   on the real Supabase project. No SQL was executed or parsed. The
#   MigrationFileText tests only read the file as text.
# * That PostgreSQL enforces the CHECK rules and partial unique indexes
#   exactly like the hand-written simulation above. The simulation shows
#   the Python code reacts correctly to the DESIGNED errors (23505 for
#   duplicates, 23514 for rule violations).
# * That existing rows get the defaults and still satisfy the new rules
#   (the README lists read-only queries to check this after running 003).
# * How the real supabase-py / PostgREST library handles the chained
#   filters used here (for example .delete().eq().is_().select()), time
#   values coming back as "09:00:00", or ordering with NULL start times.
#   The fake mimics them; the real library may differ in small ways.
# * Row Level Security. The fake hides other users' rows by user_id; the
#   real policies from migration 002 are not exercised.
# * Real concurrency. Races are simulated by changing the fake data at a
#   chosen moment.
# ----------------------------------------------------------------------
if __name__ == "__main__":
    unittest.main(verbosity=1)
  
  

          
