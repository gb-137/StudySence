"""
Batch 3A tests. These are MOCK tests: an in-memory fake of the Supabase
client (with simulated Row Level Security, the composite foreign keys
with ON DELETE NO ACTION, and the partial unique index on active
subject names) and a recording fake of Streamlit. They exercise the REAL
database/queries.py and the REAL page code, but NOT a real database.

Usage:  python3 test_batch3a.py          (all tests)
        python3 test_batch3a.py repro    (old-code repro)
The code under test is the repository this file sits in. To test another
copy of the repository, set TREE=/path/to/repo first.
"""
import copy
import os
import sys
import types
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from dateutil import parser as dparser

# The repository root is the folder that holds this file, wherever the tests
# are launched from. TREE overrides it (to test another copy of the code).
TREE = os.environ.get("TREE") or os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, TREE)

CHILD_TABLES = ["timetable_entries", "study_sessions", "study_plans",
                "attendance_records", "assignments"]
ALL_TABLES = ["user_settings", "subjects"] + CHILD_TABLES


# ----------------------------------------------------------------------
# Fake Supabase / PostgREST
# ----------------------------------------------------------------------
class FakeAPIError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class Resp:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _cmp_key(v):
    try:
        return dparser.isoparse(str(v))
    except Exception:
        return str(v)


class Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.op, self.filters, self.orders = "select", [], []
        self.rng = self.lim = self.count = self.payload = None

    def select(self, *cols, count=None):
       # When chained after update(), delete(), or insert(),
       # select() requests the affected rows; it must not
       # turn the operation into an ordinary SELECT.
       if self.op == "select":
         self.count = count
       return self
 
    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, row):
        self.op, self.payload = "update", row
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, c, v):
        self.filters.append(("eq", c, v))
        return self

    def is_(self, c, v):
        self.filters.append(("is", c, v))
        return self

    def gte(self, c, v):
        self.filters.append(("gte", c, v))
        return self

    def lte(self, c, v):
        self.filters.append(("lte", c, v))
        return self

    def order(self, col, desc=False):
        self.orders.append((col, desc))
        return self

    def range(self, a, b):
        self.rng = (a, b)
        return self

    def limit(self, n):
        self.lim = n
        return self

    # -- helpers
    def _match(self, row):
        for kind, c, v in self.filters:
            cur = row.get(c)
            if kind == "eq" and _val(cur) != _val(v):
                return False
            if kind == "is" and v == "null" and cur is not None:
                return False
            if kind == "gte" and not (cur is not None and _cmp_key(cur) >= _cmp_key(v)):
                return False
            if kind == "lte" and not (cur is not None and _cmp_key(cur) <= _cmp_key(v)):
                return False
        return True

    def _visible(self):
        # Row Level Security: only the logged-in user's rows.
        return [r for r in self.db.tables[self.name]
                if r["user_id"] == self.db.user and self._match(r)]

    def _check_unique_name(self, row, ignore_id=None):
        if self.name != "subjects" or row.get("is_archived"):
            return
        for r in self.db.tables["subjects"]:
            if (r["user_id"] == row["user_id"] and not r["is_archived"]
                    and r["id"] != ignore_id
                    and r["name"].lower() == row["name"].lower()):
                raise FakeAPIError("23505", "duplicate key value violates unique constraint")

    def execute(self):
        db = self.db
        err = db.fail.get((self.name, self.op))
        if err is not None:
            raise err
        if db.user is None:
            raise FakeAPIError("PGRST301", "JWT expired")
        if self.op == "select":
            rows = self._visible()
            for col, desc in reversed(self.orders):
                rows.sort(key=lambda r, c=col: (r.get(c) is None, _cmp_key(r.get(c))),
                          reverse=desc)
            count = len(rows) if (self.count == "exact" and not db.no_count) else None
            if self.rng:
                rows = rows[self.rng[0]:self.rng[1] + 1]
            if self.lim is not None:
                rows = rows[:self.lim]
            return Resp(copy.deepcopy(rows), count)
        if self.op == "insert":
            row = dict(self.payload)
            row.setdefault("id", str(uuid.uuid4()))
            row["user_id"] = db.user
            row.setdefault("created_at", "2026-11-01T00:00:00Z")
            if self.name == "subjects":
                row.setdefault("is_archived", False)
                self._check_unique_name(row)
            if self.name in CHILD_TABLES:
                ok = any(s["id"] == row["subject_id"] and s["user_id"] == db.user
                         for s in db.tables["subjects"])
                if not ok:
                    raise FakeAPIError("23503", "violates foreign key constraint")
            db.tables[self.name].append(row)
            return Resp([copy.deepcopy(row)])
        if self.op == "update":
            rows = self._visible()
            for r in rows:
                new = dict(r)
                new.update(self.payload)
                self._check_unique_name(new, ignore_id=r["id"])
                r.update(self.payload)
            return Resp(copy.deepcopy(rows))
        if self.op == "delete":
            if db.before_delete:
                db.before_delete()
            rows = self._visible()
            if self.name == "subjects":
                for r in rows:
                    for t in CHILD_TABLES:
                        if any(c["subject_id"] == r["id"] and c["user_id"] == r["user_id"]
                               for c in db.tables[t]):
                            raise FakeAPIError(
                                "23503",
                                'update or delete on table "subjects" violates '
                                "foreign key constraint")
            ids = {r["id"] for r in rows}
            db.tables[self.name] = [r for r in db.tables[self.name] if r["id"] not in ids]
            return Resp(copy.deepcopy(rows))
        raise AssertionError(self.op)


class FakeDB:
    current = None

    def __init__(self):
        self.tables = {t: [] for t in ALL_TABLES}
        self.user = None
        self.fail = {}
        self.no_count = False
        self.before_delete = None
        FakeDB.current = self

    def table(self, name):
        return Query(self, name)


class NotLoggedInError(Exception):
    pass


# stub database.connection BEFORE importing queries
conn = types.ModuleType("database.connection")
conn.get_client = lambda: FakeDB.current
conn.get_current_user_id = lambda: FakeDB.current.user
conn.NotLoggedInError = NotLoggedInError
sys.modules["database.connection"] = conn

from database import queries  # noqa: E402  (real queries.py from TREE)


# ----------------------------------------------------------------------
# Fake Streamlit + stub utils.ui / utils.auth, and a page loader
# ----------------------------------------------------------------------
class RerunSignal(Exception):
    pass


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSt:
    def __init__(self):
        self.reset()

    def reset(self, pressed=()):
        self.session_state = {}
        self.pressed = set(pressed)
        self.log = []          # (kind, text)
        self.buttons = []      # labels of buttons drawn

    def button(self, label, key=None, type=None, **kw):
        self.buttons.append(label)
        return key in self.pressed

    def columns(self, n):
        n = n if isinstance(n, int) else len(n)
        return [_Ctx() for _ in range(n)]

    def rerun(self):
        raise RerunSignal()

    def stop(self):
        raise RerunSignal()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def record(*args, **kw):
            self.log.append((name, str(args[0]) if args else ""))
        return record

    def text(self, kinds=("warning", "info", "error", "success", "caption", "markdown")):
        return "\n".join(t for k, t in self.log if k in kinds)


FST = FakeSt()
sys.modules["streamlit"] = FST

ui_stub = types.ModuleType("utils.ui")
ui_stub.section_title = lambda t: FST.log.append(("section", t))
ui_stub.empty_state = lambda m, icon=None: FST.log.append(("empty", m))
ui_stub.metric_row = lambda items: None
ui_stub.page_setup = lambda *a, **k: None
ui_stub.page_header = lambda *a, **k: None
auth_stub = types.ModuleType("utils.auth")
auth_stub.logout = lambda: None
sys.modules["utils.ui"] = ui_stub
sys.modules["utils.auth"] = auth_stub
import utils  # noqa: E402
utils.ui, utils.auth = ui_stub, auth_stub
from utils import helpers  # noqa: E402,F401
from utils import analytics  # noqa: E402


def load_page(relpath, name):
    path = os.path.join(TREE, relpath)
    src = open(path, encoding="utf-8").read().rstrip()
    assert src.endswith("main()")
    src = src[: -len("main()")]       # do not run the page itself
    mod = types.ModuleType(name)
    exec(compile(src, path, "exec"), mod.__dict__)
    return mod


# ----------------------------------------------------------------------
# Seed helpers (all go through the REAL queries.py)
# ----------------------------------------------------------------------
UTC = timezone.utc


def new_db(user="user-a"):
    db = FakeDB()
    db.user = user
    return db


def mk_subject(name, archived=False):
    row = queries.add_subject({"name": name})
    if archived:
        queries.archive_subject(row["id"])
    return row


def mk_session(sid, minutes_ago=60, minutes=30, source="manual"):
    start = datetime(2026, 11, 20, 4, 0, tzinfo=UTC) - timedelta(minutes=minutes_ago)
    return queries.add_manual_session(
        sid, start, start + timedelta(minutes=minutes), minutes * 60)


def mk_plan(sid):
    return queries.add_plan({"subject_id": sid, "title": "Revise",
                             "planned_date": "2026-12-01",
                             "start_time": "09:00:00", "end_time": "10:00:00"})


def mk_attendance(sid, day="2026-11-10"):
    return queries.set_attendance(sid, day, "present")


def mk_assignment(sid):
    return queries.add_assignment({"subject_id": sid, "title": "HW",
                                   "due_date": "2026-12-05"})


def mk_timetable(sid):
    return queries.add_timetable_entry({"subject_id": sid, "day_of_week": 1,
                                        "start_time": "09:00:00",
                                        "end_time": "10:00:00"})


def subject_exists(db, sid):
    return any(r["id"] == sid for r in db.tables["subjects"])


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------
class DependencyCounts(unittest.TestCase):
    def test_no_dependents(self):
        db = new_db()
        s = mk_subject("Empty")
        counts = queries.count_subject_dependents(s["id"])
        self.assertEqual(counts, {t: 0 for t in CHILD_TABLES})
        self.assertEqual(queries.describe_dependents(counts), [])

    def test_each_single_type(self):
        makers = {"timetable_entries": mk_timetable, "study_sessions": mk_session,
                  "study_plans": mk_plan, "attendance_records": mk_attendance,
                  "assignments": mk_assignment}
        for table, maker in makers.items():
            with self.subTest(table=table):
                db = new_db()
                s = mk_subject("S")
                maker(s["id"])
                counts = queries.count_subject_dependents(s["id"])
                expected = {t: 0 for t in CHILD_TABLES}
                expected[table] = 1
                self.assertEqual(counts, expected)

    def test_multiple_types_and_plurals(self):
        db = new_db()
        s = mk_subject("Multi")
        for i in range(12):
            mk_session(s["id"], minutes_ago=i * 100)
        mk_plan(s["id"])
        mk_assignment(s["id"])
        mk_assignment(s["id"])
        counts = queries.count_subject_dependents(s["id"])
        self.assertEqual(counts["study_sessions"], 12)
        self.assertEqual(queries.describe_dependents(counts),
                         ["12 study sessions", "1 study plan", "2 assignments"])

    def test_counts_only_this_subject(self):
        db = new_db()
        a, b = mk_subject("A"), mk_subject("B")
        mk_session(a["id"])
        mk_session(b["id"])
        mk_session(b["id"], minutes_ago=500)
        self.assertEqual(queries.count_subject_dependents(a["id"])["study_sessions"], 1)
        self.assertEqual(queries.count_subject_dependents(b["id"])["study_sessions"], 2)

    def test_more_than_1000_rows_counted_exactly(self):
        db = new_db()
        s = mk_subject("Big")
        for i in range(1100):
            db.tables["study_sessions"].append({
                "id": str(uuid.uuid4()), "user_id": "user-a", "subject_id": s["id"],
                "started_at": "2026-11-01T00:00:00Z", "ended_at": "2026-11-01T00:10:00Z",
                "duration_seconds": 600})
        self.assertEqual(queries.count_subject_dependents(s["id"])["study_sessions"], 1100)

    def test_other_user_cannot_see_counts(self):
        db = new_db("user-a")
        s = mk_subject("Private")
        mk_session(s["id"])
        mk_plan(s["id"])
        db.user = "user-b"
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.count_subject_dependents(s["id"])
        self.assertIn("not yours", str(ctx.exception))
        self.assertNotIn("session", str(ctx.exception))
        # user B's own subject never counts user A's rows
        mine = mk_subject("Mine")
        self.assertEqual(sum(queries.count_subject_dependents(mine["id"]).values()), 0)

    def test_bad_id_and_missing_subject(self):
        new_db()
        with self.assertRaises(ValueError):
            queries.count_subject_dependents("not-a-uuid")
        with self.assertRaises(queries.DatabaseError):
            queries.count_subject_dependents(str(uuid.uuid4()))

    def test_missing_count_is_an_error_not_zero(self):
        db = new_db()
        s = mk_subject("S")
        db.no_count = True
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.count_subject_dependents(s["id"])
        self.assertIn("did not return a number", str(ctx.exception))
        
    def test_count_query_failure_is_an_error(self):
        db = new_db()
        s = mk_subject("S")
        db.fail[("study_plans", "select")] = FakeAPIError("42501", "permission denied")
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.count_subject_dependents(s["id"])
        self.assertIn("count study plans", str(ctx.exception))


class SafeDelete(unittest.TestCase):
    def test_delete_with_no_dependents(self):
        db = new_db()
        s = mk_subject("Gone")
        other = mk_subject("Stays")
        self.assertTrue(queries.delete_subject(s["id"]))
        self.assertFalse(subject_exists(db, s["id"]))
        self.assertTrue(subject_exists(db, other["id"]))

    def test_blocked_by_each_type_and_nothing_deleted(self):
        makers = {"timetable_entries": mk_timetable, "study_sessions": mk_session,
                  "study_plans": mk_plan, "attendance_records": mk_attendance,
                  "assignments": mk_assignment}
        for table, maker in makers.items():
            with self.subTest(table=table):
                db = new_db()
                s = mk_subject("Used")
                maker(s["id"])
                before = {t: len(db.tables[t]) for t in ALL_TABLES}
                with self.assertRaises(queries.SubjectInUseError) as ctx:
                    queries.delete_subject(s["id"])
                self.assertIsInstance(ctx.exception, queries.DatabaseError)
                self.assertEqual(ctx.exception.counts[table], 1)
                self.assertIn("Archive it instead", str(ctx.exception))
                self.assertEqual(before, {t: len(db.tables[t]) for t in ALL_TABLES})
                self.assertTrue(subject_exists(db, s["id"]))

    def test_message_lists_all_blocking_categories(self):
        db = new_db()
        s = mk_subject("Used")
        mk_session(s["id"])
        mk_plan(s["id"])
        mk_plan(s["id"])
        with self.assertRaises(queries.SubjectInUseError) as ctx:
            queries.delete_subject(s["id"])
        msg = str(ctx.exception)
        self.assertIn("1 study session", msg)
        self.assertIn("2 study plans", msg)
        self.assertNotIn("assignment", msg)
  
    def test_delete_succeeds_once_dependents_are_gone(self):
        db = new_db()
        s = mk_subject("Used")
        mk_plan(s["id"])
        with self.assertRaises(queries.SubjectInUseError):
            queries.delete_subject(s["id"])
        # the user removes the plan through the app's own plan delete
        plan = db.tables["study_plans"][0]
        queries.delete_plan(plan["id"])
        self.assertTrue(queries.delete_subject(s["id"]))

    def test_race_row_added_between_check_and_delete(self):
        db = new_db()
        s = mk_subject("Race")

        def sneak():
            db.before_delete = None
            mk_session(s["id"])   # another tab saves a session just now
        db.before_delete = sneak
        with self.assertRaises(queries.SubjectInUseError) as ctx:
            queries.delete_subject(s["id"])
        self.assertEqual(ctx.exception.counts["study_sessions"], 1)
        self.assertTrue(subject_exists(db, s["id"]))

    def test_unrelated_database_error_keeps_its_own_message(self):
        db = new_db()
        s = mk_subject("S")
        db.fail[("subjects", "delete")] = FakeAPIError("42501", "permission denied")
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.delete_subject(s["id"])
        self.assertNotIsInstance(ctx.exception, queries.SubjectInUseError)
        self.assertIn("Permission denied", str(ctx.exception))
        self.assertEqual(ctx.exception.code, "42501")

    def test_other_user_cannot_delete_or_probe(self):
        db = new_db("user-a")
        s = mk_subject("Mine")
        mk_session(s["id"])
        db.user = "user-b"
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.delete_subject(s["id"])
        self.assertNotIsInstance(ctx.exception, queries.SubjectInUseError)
        self.assertIn("not yours", str(ctx.exception))
        self.assertTrue(subject_exists(db, s["id"]))
        self.assertEqual(len(db.tables["study_sessions"]), 1)


class Archiving(unittest.TestCase):
    def test_archive_hides_but_keeps_history(self):
        db = new_db()
        s = mk_subject("Maths")
        mk_session(s["id"])
        queries.archive_subject(s["id"])
        self.assertEqual([r["id"] for r in queries.list_subjects()], [])
        self.assertEqual([r["id"] for r in queries.list_subjects(include_archived=True)],
                         [s["id"]])
        self.assertEqual(len(db.tables["study_sessions"]), 1)

    def test_archived_name_can_be_reused(self):
        db = new_db()
        old = mk_subject("Maths", archived=True)
        new = mk_subject("Maths")          # allowed: archived name is free
        self.assertNotEqual(old["id"], new["id"])
        with self.assertRaises(queries.DatabaseError) as ctx:   # two ACTIVE: refused
            mk_subject("MATHS")
        self.assertEqual(ctx.exception.code, "23505")

    def test_restore_conflicts_get_a_clear_message(self):
        db = new_db()
        old = mk_subject("Maths", archived=True)
        mk_subject("maths")
        with self.assertRaises(queries.DatabaseError) as ctx:
            queries.unarchive_subject(old["id"])
        self.assertIn("same name already exists", str(ctx.exception))
        self.assertEqual(ctx.exception.code, "23505")

    def test_restore_works_when_name_is_free(self):
        db = new_db()
        old = mk_subject("Maths", archived=True)
        row = queries.unarchive_subject(old["id"])
        self.assertFalse(row["is_archived"])

    def test_archived_subject_history_still_in_analytics(self):
        db = new_db()
        s = mk_subject("Old Course")
        start = datetime(2026, 11, 27, 4, 0, tzinfo=UTC)
        queries.add_manual_session(s["id"], start, start + timedelta(hours=1), 3600)
        queries.archive_subject(s["id"])
        subjects = queries.list_subjects(include_archived=True)
        info = analytics.subject_info(subjects)
        sessions = queries.list_sessions()
        from datetime import date
        per_subject = analytics.study_per_subject(
            sessions, "Asia/Kolkata", date(2026, 11, 20), date(2026, 11, 28))
        self.assertEqual(per_subject, {s["id"]: 3600})
        self.assertEqual(analytics.subject_name(info, s["id"]), "Old Course (archived)")
# ---------------------------- pages -----------------------------------
class SubjectsPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = load_page("pages/1_Subjects.py", "subjects_page")

    def setUp(self):
        FST.reset()

    def test_no_dependents_offers_delete_and_deletes(self):
        db = new_db()
        s = mk_subject("Empty")
        FST.reset(pressed={"yes_delete_" + s["id"]})
        FST.session_state[self.page.CONFIRM_KEY] = s["id"]
        with self.assertRaises(RerunSignal):
            self.page.render_delete_confirmation(s)
        self.assertIn("Yes, delete", FST.buttons)
        self.assertFalse(subject_exists(db, s["id"]))
        kind, msg = FST.session_state[self.page.FLASH_KEY]
        self.assertEqual(kind, "success")
        self.assertNotIn(self.page.CONFIRM_KEY, FST.session_state)

    def test_no_dependents_cancel_keeps_subject(self):
        db = new_db()
        s = mk_subject("Empty")
        FST.reset(pressed={"no_delete_" + s["id"]})
        with self.assertRaises(RerunSignal):
            self.page.render_delete_confirmation(s)
        self.assertTrue(subject_exists(db, s["id"]))

    def test_with_dependents_blocks_and_shows_counts(self):
        db = new_db()
        s = mk_subject("eg")
        mk_session(s["id"])
        mk_session(s["id"], minutes_ago=300)
        mk_plan(s["id"])
        FST.reset()
        self.page.render_delete_confirmation(s)
        shown = FST.text()
        self.assertIn("cannot be deleted", shown)
        self.assertIn("- 2 study sessions", shown)
        self.assertIn("- 1 study plan", shown)
        self.assertIn("Archive it instead", shown)
        self.assertNotIn("Yes, delete", FST.buttons)       # delete not offered
        self.assertIn("📦 Archive instead", FST.buttons)
        self.assertEqual(len(db.tables["study_sessions"]), 2)  # nothing touched

    def test_forced_delete_press_is_still_refused_by_queries(self):
        # even if a stale button press arrived, the query layer refuses
        db = new_db()
        s = mk_subject("eg")
        mk_plan(s["id"])
        with self.assertRaises(queries.SubjectInUseError):
            queries.delete_subject(s["id"])
        self.assertTrue(subject_exists(db, s["id"]))

    def test_archive_instead_button(self):
        db = new_db()
        s = mk_subject("eg")
        mk_session(s["id"])
        FST.reset(pressed={"archive_instead_" + s["id"]})
        with self.assertRaises(RerunSignal):
            self.page.render_delete_confirmation(s)
        self.assertTrue(db.tables["subjects"][0]["is_archived"])
        self.assertEqual(FST.session_state[self.page.FLASH_KEY][0], "success")
        self.assertEqual(len(db.tables["study_sessions"]), 1)

    def test_already_archived_has_no_archive_button(self):
        db = new_db()
        s = mk_subject("eg", archived=True)
        s = queries.get_subject(s["id"])
        mk_session(s["id"])
        FST.reset()
        self.page.render_delete_confirmation(s)
        self.assertNotIn("📦 Archive instead", FST.buttons)
        self.assertIn("already archived", FST.text())

    def test_count_failure_offers_no_delete(self):
        db = new_db()
        s = mk_subject("S")
        db.fail[("study_sessions", "select")] = FakeAPIError("42501", "denied")
        FST.reset()
        self.page.render_delete_confirmation(s)
        self.assertNotIn("Yes, delete", FST.buttons)
        self.assertIn("Could not count", FST.text(("error",)))


class TimerHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = load_page("pages/3_Study_Timer.py", "timer_page")

    def setUp(self):
        FST.reset()

    def _seed(self, n, running=False):
        db = new_db()
        s = mk_subject("Maths")
        for i in range(n):
            mk_session(s["id"], minutes_ago=i * 100)
        if running:
            queries.start_session(s["id"])
        return db, s

    def _render(self, pressed=()):
        FST.log.clear()
        FST.buttons.clear()
        FST.pressed = set(pressed)
        # Like main(): the page also receives the ids of the active subjects.
        active_ids = [str(s["id"]) for s in queries.list_subjects()]
        self.page.render_history({}, {}, active_ids, "Asia/Kolkata")

    def _cards(self):
        return sum(1 for k, t in FST.log if k == "markdown" and "ss-card" in t)

    def test_55_sessions_expand_20_40_55(self):
        self._seed(55)
        self._render()
        self.assertEqual(self._cards(), 20)
        self.assertIn("Show 20 more", FST.buttons)
        self.assertNotIn("Show fewer", FST.buttons)

        with self.assertRaises(RerunSignal):
            self._render(pressed={"st_history_more"})
        self.assertEqual(FST.session_state[self.page.HISTORY_LIMIT_KEY], 40)
        self._render()
        self.assertEqual(self._cards(), 40)
        self.assertIn("Show 20 more", FST.buttons)
        self.assertIn("Show fewer", FST.buttons)

        with self.assertRaises(RerunSignal):
            self._render(pressed={"st_history_more"})
        self._render()
        self.assertEqual(self._cards(), 55)             # all, no more button
        self.assertNotIn("Show 20 more", FST.buttons)
        self.assertIn("Showing your latest 55 sessions.", FST.text())

        with self.assertRaises(RerunSignal):
            self._render(pressed={"st_history_fewer"})
        self.assertNotIn(self.page.HISTORY_LIMIT_KEY, FST.session_state)
        self._render()
        self.assertEqual(self._cards(), 20)

    def test_exactly_20_has_no_more_button_and_21_has(self):
        self._seed(20)
        self._render()
        self.assertEqual(self._cards(), 20)
        self.assertNotIn("Show 20 more", FST.buttons)
        FST.reset()
        self._seed(21)
        self._render()
        self.assertEqual(self._cards(), 20)
        self.assertIn("Show 20 more", FST.buttons)

    def test_running_session_does_not_hide_or_fake_more(self):
        self._seed(20, running=True)       # 20 finished + 1 running
        self._render()
        self.assertEqual(self._cards(), 20)
        self.assertNotIn("Show 20 more", FST.buttons)
        FST.reset()
        self._seed(21, running=True)       # 21 finished + 1 running
        self._render()
        self.assertEqual(self._cards(), 20)
        self.assertIn("Show 20 more", FST.buttons)

    def test_newest_first_and_timezone(self):
        self._seed(3)
        self._render()
        cards = [t for k, t in FST.log if k == "markdown" and "ss-card" in t]
        # first session: 2026-11-20 04:00Z = 9:30 AM IST, newest first
        self.assertIn("20 Nov 2026", cards[0])
        self.assertIn("9:30 AM", cards[0])
        self.assertIn("7:50 AM", cards[1])      # 100 minutes earlier

    def test_empty_history(self):
        new_db()
        self._render()
        self.assertTrue(any(k == "empty" for k, _ in FST.log))
        self.assertEqual(FST.buttons, [])

    def test_history_still_reads_archived_subject_sessions(self):
        db, s = self._seed(2)
        queries.archive_subject(s["id"])
        self._render()
        self.assertEqual(self._cards(), 2)


def repro():
    """Show the ORIGINAL delete_subject behaviour when a session exists."""
    db = new_db()
    s = mk_subject("eg")
    mk_session(s["id"])
    try:
        queries.delete_subject(s["id"])
    except Exception as error:
        print("ORIGINAL delete_subject ->", type(error).__name__ + ":", error)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "repro":
        repro()
    else:
        unittest.main(argv=[sys.argv[0]], verbosity=2)

                                    
