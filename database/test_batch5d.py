"""
Batch 5D tests: migration 004 (remove the old one-record-per-day rule).

THESE ARE MOCK AND TEXT TESTS. NO SQL IS EXECUTED and no real Supabase
database, PostgreSQL server or Streamlit is used. They cannot show that
the SQL is valid or that the real database behaves as described.

What they do:
  1. READ the migration files as text and check the 004 file is exactly
     what was reviewed (one drop, a safety check, no data changes, no
     CASCADE / IF EXISTS, nothing touching policies, grants or triggers),
     that its safety check expects exactly the index definitions that
     migration 003 creates, and that migrations 001, 002 and 003 are
     unchanged (SHA-256).
  2. Work out which unique rules apply to attendance_records by READING
     the SQL text of 001 and 003 (before) and then applying the drop in
     004 (after). That small interpreter is hand-written and only knows
     the shapes used in these files; it fails loudly on anything else.
  3. Check the rule set only gets LOOSER after 004 (a random test), and
     that the remaining rules still reject duplicates.
  4. Run the REAL database/queries.py, utils/analytics.py and app.py
     (Dashboard) against the in-memory fake Supabase from test_batch3a.py,
     with that fake enforcing the derived rules, once as "before 004" and
     once as "after 004".
  5. Check database/schema.sql (a reference snapshot, never executed),
     the migrations README and the updated wording.

Usage: TREE=/path/to/repo python3 -m unittest test_batch5d
"""
import hashlib
import os
import random
import re
import unittest

import test_batch3a as h
import test_batch3b as b
import test_batch5a as a5
from test_batch3a import FST, FakeAPIError, FakeDB, analytics, mk_subject, new_db, queries

ROOT = h.TREE
DatabaseError = queries.DatabaseError
D1, D2 = "2026-11-10", "2026-11-11"
TODAY_ISO = "2026-12-02"          # the shared test "today" (a Wednesday)

MIGRATION_HASHES = {
    "001_core_tables.sql":
        "e5fd693c0ba4aa54f554da8ffd465fb3c3da52a1458732b4577bd2ce810487d5",
    "002_rls_policies.sql":
        "ad5b320d1d265e8d04e6d4de05e7fc4c84e30129eb2331709d1c5a532dca7a49",
    "003_attendance_class_periods.sql":
        "f7a17365d8a63538a05a00f8eb5fba498c2e50618b31e1fe7ddffcd2438fd4a2",
}
OLD_RULE = "attendance_one_per_day"
NEW_INDEXES = {"attendance_one_untimed_uq", "attendance_one_timed_uq",
               "attendance_one_per_entry_uq"}


# ----------------------------------------------------------------------
# Reading the files
# ----------------------------------------------------------------------
def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def migration(name):
    return read("database", "migrations", name)


def code_only(sql):
    """The SQL without -- comments, lower case, whitespace squashed."""
    lines = [line.split("--")[0] for line in sql.splitlines()]
    return re.sub(r"\s+", " ", " ".join(lines)).strip().lower()


MIGRATION_004 = "004_attendance_remove_one_per_day.sql"


# ----------------------------------------------------------------------
# A tiny interpreter for the unique rules in the SQL text
# ----------------------------------------------------------------------
CONDITIONS = {
    None: lambda row: True,
    "start_time is null": lambda row: row.get("start_time") is None,
    "start_time is not null": lambda row: row.get("start_time") is not None,
    "timetable_entry_id is not null":
        lambda row: row.get("timetable_entry_id") is not None,
}


def _columns(text):
    return tuple(part.strip() for part in text.split(","))


def rules_from_001():
    sql = code_only(migration("001_core_tables.sql"))
    body = re.search(r"create table public\.attendance_records \((.*?)\);", sql)
    assert body, "attendance_records table not found in 001"
    return [(name, _columns(cols), None) for name, cols in
            re.findall(r"constraint (\w+) unique \(([^)]*)\)", body.group(1))]


def rules_from_003():
    sql = code_only(migration("003_attendance_class_periods.sql"))
    found = re.findall(
        r"create unique index (\w+) on public\.attendance_records "
        r"\(([^)]*)\)(?: where ([^;]*))?;", sql)
    return [(name, _columns(cols), cond or None) for name, cols, cond in found]


def drops_in_004():
    sql = code_only(migration(MIGRATION_004))
    return re.findall(r"alter table public\.attendance_records "
                      r"drop constraint (\w+);", sql)


def rules_before():
    return rules_from_001() + rules_from_003()


def rules_after():
    dropped = set(drops_in_004())
    return [rule for rule in rules_before() if rule[0] not in dropped]


def broken_rule(row, others, rules):
    """Name of the first unique rule the row breaks, or None."""
    for name, columns, cond in rules:
        test = CONDITIONS[cond]            # an unknown condition fails loudly
        if not test(row):
            continue
        key = tuple(row.get(column) for column in columns)
        if any(value is None for value in key):
            continue                        # NULLs never clash in a unique rule
        for other in others:
            if test(other) and tuple(other.get(c) for c in columns) == key:
                return name
    return None


def valid_in_order(rows, rules):
    kept = []
    for row in rows:
        if broken_rule(row, kept, rules):
            return False
        kept.append(row)
    return True


def _plain(condition):
    """A condition as the guard compares it: no brackets or spaces, lower case."""
    return re.sub(r"[()\s]", "", condition or "").lower()


def guard_expected():
    """
    The index definitions the safety check in the 004 file expects, read
    from its text: {name: (columns tuple, plain predicate)}.
    """
    sql = code_only(migration(MIGRATION_004))
    found = re.findall(r"\('(\w+)', array\[([^\]]*)\], '(\w+)'\)", sql)
    return {name: (tuple(re.findall(r"'(\w+)'", cols)), predicate)
            for name, cols, predicate in found}


def definitions_in_003():
    """The same shape, read from the CREATE UNIQUE INDEX lines of 003."""
    return {name: (cols, _plain(cond)) for name, cols, cond in rules_from_003()}


def guard_matches(catalog):
    """
    Python mirror of the comparison the safety check makes. `catalog` is a
    list of dicts: name, columns, predicate (as PostgreSQL would print it),
    unique, valid, ready. Returns how many expected indexes are matched.
    The real check needs the count to be 3.
    """
    count = 0
    for name, (columns, predicate) in guard_expected().items():
        for actual in catalog:
            if (actual["unique"] and actual["valid"] and actual["ready"]
                    and actual["name"] == name
                    and tuple(actual["columns"]) == columns
                    and _plain(actual["predicate"]) == predicate):
                count += 1
    return count


def catalog_as_postgres_shows_it():
    """What the catalog should hold after migration 003 (predicates in PG style)."""
    shown = {"start_time is null": "(start_time IS NULL)",
             "start_time is not null": "(start_time IS NOT NULL)",
             "timetable_entry_id is not null": "(timetable_entry_id IS NOT NULL)"}
    return [{"name": name, "columns": list(cols), "predicate": shown[cond],
             "unique": True, "valid": True, "ready": True}
            for name, cols, cond in rules_from_003()]


def row(user="a", subject="s1", day=D1, start=None, entry=None):
    return {"user_id": user, "subject_id": subject, "class_date": day,
            "start_time": start, "timetable_entry_id": entry}


# ======================================================================
# 1. The 004 file (text only)
# ======================================================================
class MigrationFileText(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = migration(MIGRATION_004)
        cls.sql = code_only(cls.raw)

    def test_whole_file_is_one_transaction(self):
        self.assertTrue(self.sql.startswith("begin;"))
        self.assertTrue(self.sql.endswith("commit;"))
        self.assertEqual(self.sql.count("begin;"), 1)
        self.assertEqual(self.sql.count("commit;"), 1)

    def test_exactly_one_drop_and_it_is_the_old_rule(self):
        self.assertEqual(self.sql.count("drop "), 1)
        self.assertEqual(self.sql.count("drop constraint"), 1)
        self.assertIn("alter table public.attendance_records "
                      "drop constraint attendance_one_per_day;", self.sql)
        self.assertEqual(drops_in_004(), [OLD_RULE])

    def test_the_dropped_rule_is_the_one_001_created(self):
        self.assertEqual(
            [(n, c) for n, c, _ in rules_from_001()],
            [(OLD_RULE, ("user_id", "subject_id", "class_date"))])

    def test_no_cascade_and_no_if_exists(self):
        self.assertNotIn("cascade", self.sql)
        self.assertNotIn("if exists", self.sql)
        self.assertNotIn("if not exists", self.sql)

    def test_no_data_or_other_structure_changes(self):
        for word in (r"\bupdate\b", r"\binsert\b", r"\bdelete\b",
                     r"\btruncate\b", r"\bdrop index\b", r"\bdrop table\b",
                     r"\bdrop column\b", r"\badd column\b", r"\badd constraint\b",
                     r"\balter column\b", r"\brename\b", r"\bcreate\b"):
            self.assertIsNone(re.search(word, self.sql), word)

    def test_security_objects_not_touched(self):
        for word in ("policy", "grant ", "revoke ", "row level security",
                     "trigger", "function", "security definer"):
            self.assertNotIn(word, self.sql)

    def test_only_attendance_records_is_altered(self):
        self.assertEqual(set(re.findall(r"alter table ([\w.]+)", self.sql)),
                         {"public.attendance_records"})
        self.assertNotIn("public.timetable_entries", self.sql)
        self.assertNotIn("public.subjects", self.sql)

    def test_safety_check_reads_the_real_definitions_of_the_indexes(self):
        for name in NEW_INDEXES:
            self.assertIn("'%s'" % name, self.sql)
        for piece in ("i.indrelid = 'public.attendance_records'::regclass",
                      "i.indisunique", "i.indisvalid", "i.indisready",
                      "c.oid = i.indexrelid",
                      "pg_get_indexdef(i.indexrelid, key_pos.n, true)::text",
                      "order by key_pos.n",
                      "from generate_series(1, i.indnkeyatts) as key_pos(n)",
                      "pg_get_expr(i.indpred, i.indrelid)",
                      "actual.index_name = expected.index_name",
                      "actual.key_columns = expected.key_columns",
                      "actual.predicate = expected.predicate",
                      "matching_indexes <> 3", "raise exception"):
            self.assertIn(piece, self.sql)

    def test_generate_series_is_aliased_and_the_alias_is_used_everywhere(self):
        self.assertEqual(self.sql.count("key_pos.n"), 2)       # indexdef and order by
        self.assertEqual(self.sql.count("as key_pos(n)"), 1)
        # the old unaliased forms are gone
        self.assertNotIn("pg_get_indexdef(i.indexrelid, n, true)", self.sql)
        self.assertNotIn("order by n", self.sql)
        self.assertNotIn(") as n", self.sql)

    def test_the_catalog_filter_requires_unique_valid_and_ready(self):
        where = self.sql[self.sql.index("where i.indrelid"):self.sql.index(") as actual")]
        for condition in ("i.indrelid = 'public.attendance_records'::regclass",
                          "and i.indisunique", "and i.indisvalid", "and i.indisready"):
            self.assertIn(condition, where)

    def test_plpgsql_block_ends_with_end_semicolon_before_the_closing_quote(self):
        self.assertRegex(self.sql, r"end if; end; \$\$;")
        self.assertNotRegex(self.sql, r"\bend \$\$")
        self.assertEqual(self.sql.count("$$"), 2)          # opened once, closed once
        self.assertTrue(self.sql.count("do $$"), 1)

    def test_safety_check_runs_before_the_drop(self):
        self.assertLess(self.sql.index("raise exception"),
                        self.sql.index("drop constraint"))
        self.assertLess(self.sql.index("begin;"), self.sql.index("do $$"))
        self.assertLess(self.sql.index("drop constraint"), self.sql.index("commit;"))

    def test_the_guarded_indexes_are_the_ones_003_creates(self):
        self.assertEqual({name for name, _, _ in rules_from_003()}, NEW_INDEXES)

    def test_expected_columns_and_conditions_equal_the_ones_in_003(self):
        self.assertEqual(set(guard_expected()), NEW_INDEXES)
        self.assertEqual(guard_expected(), definitions_in_003())
        # spot check the three, written out
        self.assertEqual(guard_expected()["attendance_one_timed_uq"], (
            ("user_id", "subject_id", "class_date", "start_time"),
            "start_timeisnotnull"))
        self.assertEqual(guard_expected()["attendance_one_per_entry_uq"], (
            ("user_id", "timetable_entry_id", "class_date"),
            "timetable_entry_idisnotnull"))

    def test_the_file_says_run_once_and_after_5c(self):
        self.assertIn("Run ONCE", self.raw)
        self.assertIn("batch 5C", self.raw)


class SafetyCheckLogic(unittest.TestCase):
    """
    The guard's comparison, mirrored in Python and fed catalog rows built
    from migration 003. This tests WHAT the guard expects, not PostgreSQL.
    """

    def test_the_catalog_after_003_passes(self):
        self.assertEqual(guard_matches(catalog_as_postgres_shows_it()), 3)

    def test_harmless_formatting_differences_still_pass(self):
        catalog = catalog_as_postgres_shows_it()
        catalog[0]["predicate"] = "  ( START_TIME   is NULL ) "
        catalog[1]["predicate"] = "((start_time IS NOT NULL))"
        self.assertEqual(guard_matches(catalog), 3)

    def test_each_kind_of_difference_is_caught(self):
        def changed(index, **change):
            catalog = catalog_as_postgres_shows_it()
            catalog[index].update(change)
            return catalog
        cases = {
            "missing index": catalog_as_postgres_shows_it()[:2],
            "columns in another order": changed(0, columns=["subject_id", "user_id", "class_date"]),
            "an extra column": changed(1, columns=["user_id", "subject_id", "class_date",
                                                   "start_time", "end_time"]),
            "a missing column": changed(0, columns=["user_id", "class_date"]),
            "wrong condition": changed(1, predicate="(start_time IS NULL)"),
            "no condition (full index)": changed(2, predicate=None),
            "other column in the condition": changed(2, predicate="(start_time IS NOT NULL)"),
            "not unique": changed(0, unique=False),
            "not valid": changed(2, valid=False),
            "not ready": changed(1, ready=False),
            "other name": changed(0, name="attendance_one_untimed_uq2"),
        }
        for label, catalog in cases.items():
            with self.subTest(label):
                self.assertLess(guard_matches(catalog), 3)

    def test_unrelated_extra_indexes_are_ignored(self):
        catalog = catalog_as_postgres_shows_it() + [
            {"name": "attendance_user_date_idx", "columns": ["user_id", "class_date"],
             "predicate": None, "unique": False, "valid": True, "ready": True}]
        self.assertEqual(guard_matches(catalog), 3)


class EarlierMigrationsAreUntouched(unittest.TestCase):
    def test_001_002_and_003_hashes(self):
        for name, digest in MIGRATION_HASHES.items():
            path = os.path.join(ROOT, "database", "migrations", name)
            with open(path, "rb") as handle:
                self.assertEqual(hashlib.sha256(handle.read()).hexdigest(),
                                 digest, name)

    def test_migrations_folder_holds_exactly_the_expected_files(self):
        names = sorted(os.listdir(os.path.join(ROOT, "database", "migrations")))
        self.assertEqual(names, ["001_core_tables.sql", "002_rls_policies.sql",
                                 "003_attendance_class_periods.sql", MIGRATION_004,
                                 "README.md"])


# ======================================================================
# 2. The rules the SQL text defines, before and after 004
# ======================================================================
class DerivedRules(unittest.TestCase):
    def test_before_004_has_the_old_rule_and_the_three_indexes(self):
        self.assertEqual({n for n, _, _ in rules_before()}, {OLD_RULE} | NEW_INDEXES)

    def test_after_004_only_the_old_rule_is_gone(self):
        self.assertEqual({n for n, _, _ in rules_after()}, NEW_INDEXES)
        self.assertEqual([r for r in rules_before() if r not in rules_after()],
                         [(OLD_RULE, ("user_id", "subject_id", "class_date"), None)])

    def test_interpreter_knows_every_condition_in_use(self):
        for _, _, cond in rules_before():
            self.assertIn(cond, CONDITIONS)

    def test_several_periods_of_one_subject_one_day(self):
        first = row(start="09:00:00")
        second = row(start="10:00:00")
        self.assertEqual(broken_rule(second, [first], rules_before()), OLD_RULE)
        self.assertIsNone(broken_rule(second, [first], rules_after()))

    def test_untimed_and_timed_may_share_a_day_after_004(self):
        untimed, timed = row(), row(start="09:00:00")
        self.assertEqual(broken_rule(timed, [untimed], rules_before()), OLD_RULE)
        self.assertIsNone(broken_rule(timed, [untimed], rules_after()))

    def test_duplicates_are_still_refused_after_004(self):
        same_start = broken_rule(row(start="09:00:00"), [row(start="09:00:00")],
                                 rules_after())
        self.assertEqual(same_start, "attendance_one_timed_uq")
        second_untimed = broken_rule(row(), [row()], rules_after())
        self.assertEqual(second_untimed, "attendance_one_untimed_uq")
        same_entry = broken_rule(row(start="10:00:00", entry="e1"),
                                 [row(start="09:00:00", entry="e1")], rules_after())
        self.assertEqual(same_entry, "attendance_one_per_entry_uq")

    def test_other_subjects_dates_and_users_never_clash(self):
        base = row(start="09:00:00", entry="e1")
        for other in (row(subject="s2", start="09:00:00", entry="e2"),
                      row(day=D2, start="09:00:00", entry="e1"),
                      row(user="b", start="09:00:00", entry="e1")):
            self.assertIsNone(broken_rule(other, [base], rules_after()))

    def test_unlinked_records_are_not_limited_by_the_entry_rule(self):
        a = row(start="09:00:00", entry=None)
        b2 = row(start="10:00:00", entry=None)
        self.assertIsNone(broken_rule(b2, [a], rules_after()))

    def test_after_004_is_never_stricter_than_before(self):
        rng = random.Random(5)
        loosened = 0
        for _ in range(4000):
            rows = []
            for _ in range(rng.randint(1, 5)):
                start = rng.choice([None, "09:00:00", "10:00:00"])
                entry = rng.choice([None, "e1", "e2"]) if start else None
                rows.append(row(user=rng.choice("ab"), subject=rng.choice(["s1", "s2"]),
                                day=rng.choice([D1, D2]), start=start, entry=entry))
            before = valid_in_order(rows, rules_before())
            after = valid_in_order(rows, rules_after())
            if before:
                self.assertTrue(after, rows)        # existing data stays valid
            if after and not before:
                loosened += 1
        self.assertGreater(loosened, 100)           # and it really is looser


# ======================================================================
# 3. The real queries.py under the derived rules (fake database)
# ======================================================================
class Derived:
    """Installs a fake insert/update check that applies the SQL-derived rules."""
    rules = staticmethod(rules_after)

    def install(self):
        rules = self.rules()
        real = a5._real_execute

        def execute(query):
            if query.name == "attendance_records" and query.db.user is not None:
                table = query.db.tables["attendance_records"]
                if query.op == "insert":
                    new = a5._with_defaults(query.payload)
                    new["user_id"] = query.db.user
                    if a5._breaks_check(new):
                        raise FakeAPIError("23514", "violates check constraint")
                    if broken_rule(new, table, rules):
                        raise FakeAPIError("23505", "duplicate key value")
                    query.payload = new
                elif query.op == "update":
                    for old in query._visible():
                        merged = {**old, **query.payload}
                        if a5._breaks_check(merged):
                            raise FakeAPIError("23514", "violates check constraint")
                        others = [r for r in table if r["id"] != old["id"]]
                        if broken_rule(merged, others, rules):
                            raise FakeAPIError("23505", "duplicate key value")
            return real(query)
        h.Query.execute = execute
        self.addCleanup(setattr, h.Query, "execute", real)


class EndToEnd(Derived, unittest.TestCase):
    after = True

    def setUp(self):
        self.install()
        self.db = new_db("user-a")
        self.maths = mk_subject("Maths")
        self.phys = mk_subject("Physics")

    def add(self, subject=None, day=D1, status="present", **kw):
        return queries.add_attendance_class((subject or self.maths)["id"], day,
                                            status, **kw)

    def timed(self, start="09:00", end="10:00", **kw):
        return self.add(start_time=start, end_time=end, **kw)

    def rows(self):
        return list(self.db.tables["attendance_records"])

    def test_two_periods_of_one_subject_on_one_day(self):
        self.timed("09:00", "10:00")
        if self.after:
            second = self.timed("10:00", "11:00")
            self.assertEqual(second["start_time"], "10:00:00")
            self.assertEqual(len(self.rows()), 2)
        else:
            with self.assertRaises(DatabaseError) as ctx:
                self.timed("10:00", "11:00")
            self.assertEqual(ctx.exception.code, "23505")
            self.assertIn("already recorded", str(ctx.exception))
            self.assertEqual(len(self.rows()), 1)

    def test_batch_of_three_periods(self):
        items = [{"subject_id": self.maths["id"], "class_date": D1, "status": "present",
                  "start_time": s, "end_time": e}
                 for s, e in (("09:00", "10:00"), ("11:00", "12:00"), ("14:00", "15:00"))]
        result = queries.add_attendance_classes(items)
        if self.after:
            self.assertTrue(result.ok)
            self.assertEqual((len(result.saved), len(result.failed)), (3, 0))
        else:
            self.assertEqual((len(result.saved), len(result.failed)), (1, 2))
            self.assertTrue(all(e.code == "23505" for _, e in result.failed))
        self.assertEqual(len(self.rows()), len(result.saved))

    def test_same_start_time_is_refused_either_way(self):
        self.timed("09:00", "10:00")
        with self.assertRaises(DatabaseError) as ctx:
            self.timed("09:00", "11:00")
        self.assertEqual(ctx.exception.code, "23505")
        self.assertEqual(len(self.rows()), 1)

    def test_same_timetable_entry_and_date_is_refused_either_way(self):
        entry = queries.add_timetable_entry({
            "subject_id": self.maths["id"], "day_of_week": 1,
            "start_time": "09:00:00", "end_time": "10:00:00"})
        self.timed("09:00", "10:00", timetable_entry_id=entry["id"])
        with self.assertRaises(DatabaseError) as ctx:
            self.timed("14:00", "15:00", timetable_entry_id=entry["id"])
        self.assertEqual(ctx.exception.code, "23505")
        self.assertEqual(len(self.rows()), 1)

    def test_second_untimed_record_is_refused_either_way(self):
        self.add()
        with self.assertRaises(DatabaseError) as ctx:
            self.add(status="absent")
        self.assertEqual(ctx.exception.code, "23505")

    def test_whole_day_function_still_updates_instead_of_duplicating(self):
        first = queries.set_attendance(self.maths["id"], D1, "present")
        again = queries.set_attendance(self.maths["id"], D1, "absent")
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["status"], "absent")
        self.assertEqual(len(self.rows()), 1)

    def test_untimed_and_timed_on_the_same_day(self):
        legacy = self.add()
        if self.after:
            timed = self.timed("09:00", "10:00")
            self.assertNotEqual(timed["id"], legacy["id"])
            found = queries.find_untimed_attendance(self.maths["id"], D1)
            self.assertEqual(found["id"], legacy["id"])
        else:
            with self.assertRaises(DatabaseError):
                self.timed("09:00", "10:00")

    def test_whole_day_function_never_touches_a_timed_record(self):
        timed = self.timed("09:00", "10:00", status="present")
        if self.after:
            created = queries.set_attendance(self.maths["id"], D1, "absent")
            self.assertIsNone(created["start_time"])
            self.assertEqual(len(self.rows()), 2)
        else:
            with self.assertRaises(DatabaseError) as ctx:
                queries.set_attendance(self.maths["id"], D1, "absent")
            self.assertIn("never changes timed records", str(ctx.exception))
        kept = [r for r in self.rows() if r["id"] == timed["id"]][0]
        self.assertEqual((kept["status"], kept["start_time"]), ("present", "09:00:00"))

    def test_other_subjects_dates_and_users_are_unaffected(self):
        self.timed("09:00", "10:00")
        self.timed("09:00", "10:00", day=D2)
        self.add(subject=self.phys, start_time="09:00", end_time="10:00")
        self.db.user = "user-b"
        mine = mk_subject("Maths")
        queries.add_attendance_class(mine["id"], D1, "present",
                                     start_time="09:00", end_time="10:00")
        self.assertEqual(len(self.rows()), 4)

    def test_edit_to_a_taken_start_time_is_refused_either_way(self):
        first = self.timed("09:00", "10:00")
        if self.after:
            second = self.timed("11:00", "12:00")
            with self.assertRaises(DatabaseError) as ctx:
                queries.edit_attendance_class(second["id"], "present", "regular",
                                              "09:00", "10:30")
            self.assertEqual(ctx.exception.code, "23505")
            moved = queries.edit_attendance_class(second["id"], "absent", "regular",
                                                  "12:00", "13:00")
            self.assertEqual(moved["start_time"], "12:00:00")
        self.assertEqual(first["start_time"], "09:00:00")

    def test_deleting_one_period_keeps_the_others(self):
        if not self.after:
            self.skipTest("needs several periods in one day")
        first, second = self.timed("09:00", "10:00"), self.timed("11:00", "12:00")
        queries.delete_attendance_class(first["id"])
        self.assertEqual([r["id"] for r in self.rows()], [second["id"]])

    def test_existing_records_are_not_changed_by_the_rule_change(self):
        legacy = self.add(status="present")             # like the real old record
        before = [dict(r) for r in self.rows()]
        self.assertEqual(before[0]["class_type"], "regular")
        self.assertIsNone(before[0]["start_time"])
        listed = queries.list_attendance()
        self.assertEqual([r["id"] for r in listed], [legacy["id"]])
        self.assertEqual([dict(r) for r in self.rows()], before)


class EndToEndBefore004(EndToEnd):
    """The same checks against the rules as they are TODAY (003 only)."""
    after = False
    rules = staticmethod(rules_before)


# ======================================================================
# 4. Analytics and Dashboard with several records per subject per date
# ======================================================================
class AnalyticsAndDashboard(Derived, b.DashboardCase):
    rules = staticmethod(rules_after)

    def setUp(self):
        super().setUp()
        self.install()

    def world(self):
        db = new_db("user-a")
        db.tables["user_settings"].append(
            {"user_id": "user-a", "timezone": b.TZ, "weekly_goal_minutes": 600})
        maths = queries.add_subject({"name": "Maths", "target_attendance": 75})
        old = queries.add_subject({"name": "Old"})
        queries.archive_subject(old["id"])
        e1 = queries.add_timetable_entry({"subject_id": maths["id"], "day_of_week": 2,
                                          "start_time": "09:00:00", "end_time": "10:00:00"})
        e2 = queries.add_timetable_entry({"subject_id": maths["id"], "day_of_week": 2,
                                          "start_time": "14:00:00", "end_time": "16:00:00"})
        return maths, old, e1, e2

    def test_analytics_counts_every_record_once(self):
        maths, _, e1, e2 = self.world()
        queries.add_attendance_class(maths["id"], TODAY_ISO, "present",
                                     start_time="09:00", end_time="10:00",
                                     timetable_entry_id=e1["id"])
        queries.add_attendance_class(maths["id"], TODAY_ISO, "absent",
                                     start_time="14:00", end_time="16:00",
                                     timetable_entry_id=e2["id"])
        queries.add_attendance_class(maths["id"], TODAY_ISO, "present")   # whole day
        records = queries.list_attendance()
        self.assertEqual(len(records), 3)
        stats = analytics.attendance_summary(records)[maths["id"]]
        self.assertEqual((stats["present"], stats["absent"], stats["held"]), (2, 1, 3))
        self.assertAlmostEqual(stats["percent"], 66.7, places=1)
        self.assertEqual(len(analytics.attendance_records_on(
            records, b.TODAY)), 3)
        self.assertEqual(analytics.attendance_overall(
            analytics.attendance_summary(records)), stats["percent"])

    def test_each_class_gets_its_own_status(self):
        maths, _, e1, e2 = self.world()
        queries.add_attendance_class(maths["id"], TODAY_ISO, "present",
                                     start_time="09:00", end_time="10:00",
                                     timetable_entry_id=e1["id"])
        queries.add_attendance_class(maths["id"], TODAY_ISO, "cancelled",
                                     start_time="14:00", end_time="16:00",
                                     timetable_entry_id=e2["id"])
        info = analytics.subject_info(queries.list_subjects(include_archived=True))
        entries = queries.list_timetable_entries(day_of_week=2)
        records = queries.list_attendance()
        classes = analytics.classes_on_day(
            entries, info, analytics.attendance_on(records, b.TODAY), weekday=2,
            day_records=analytics.attendance_records_on(records, b.TODAY))
        statuses = {c["start"].hour: c["status"] for c in classes}
        self.assertEqual(statuses, {9: "present", 14: "cancelled"})
        summary = analytics.class_summary(classes)
        self.assertEqual((summary["scheduled"], summary["cancelled"]), (1, 1))

    def test_dashboard_shows_two_periods_of_one_subject(self):
        maths, _, e1, e2 = self.world()
        queries.add_attendance_class(maths["id"], TODAY_ISO, "present",
                                     start_time="09:00", end_time="10:00",
                                     timetable_entry_id=e1["id"])
        queries.add_attendance_class(maths["id"], TODAY_ISO, "absent",
                                     start_time="14:00", end_time="16:00",
                                     timetable_entry_id=e2["id"])
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1], "2")
        self.assertEqual(cards["Attendance"][1], "50.0%")
        shown = self.md()
        self.assertIn("✅ Present", shown)
        self.assertIn("❌ Absent", shown)

    def test_dashboard_with_no_attendance_still_works(self):
        self.world()
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1], "2")
        self.assertEqual(cards["Attendance"][1], "–")


# ======================================================================
# 5. schema.sql, the README and the wording updates (text only)
# ======================================================================
class SchemaSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = read("database", "schema.sql")
        cls.sql = code_only(cls.raw)

    def test_marked_do_not_execute_at_the_top(self):
        head = "\n".join(self.raw.splitlines()[:12])
        self.assertIn("DO NOT EXECUTE", head)
        self.assertIn("REFERENCE SNAPSHOT ONLY", head)
        self.assertIn("Included migrations: 001, 002, 003, 004", head)

    def test_old_rule_is_not_in_the_final_structure(self):
        self.assertNotIn(OLD_RULE, self.sql)              # only in comments
        self.assertIn(OLD_RULE, self.raw)                 # ...where it is explained
        table = re.search(r"create table public\.attendance_records \((.*?)\);", self.sql)
        self.assertIsNotNone(table)
        self.assertNotIn("unique", table.group(1))

    def test_it_is_a_snapshot_not_a_sequence_with_a_drop(self):
        self.assertNotIn("drop ", self.sql)

    def test_the_indexes_and_checks_of_migration_003_are_present(self):
        found = re.findall(r"create unique index (\w+) on public\.attendance_records",
                           self.sql)
        self.assertEqual(set(found), NEW_INDEXES)
        for name in ("attendance_class_type_valid", "attendance_times_together",
                     "attendance_time_order", "attendance_extra_has_times",
                     "attendance_entry_has_times", "attendance_subject_fk"):
            self.assertIn(name, self.sql)

    def test_the_unique_rules_match_the_final_rules_from_the_migrations(self):
        indexes = re.findall(
            r"create unique index (\w+) on public\.attendance_records "
            r"\(([^)]*)\)(?: where ([^;]*))?;", self.sql)
        from_schema = {(n, _columns(c), w or None) for n, c, w in indexes}
        self.assertEqual(from_schema, set(rules_after()))

    def test_security_objects_are_still_there(self):
        for name in ("attendance_records_select_own", "attendance_records_insert_own",
                     "attendance_records_update_own", "attendance_records_delete_own",
                     "attendance_records_lock_user_id"):
            self.assertIn(name, self.sql)
        self.assertIn("alter table public.attendance_records enable row level security;",
                      self.sql)

    def test_a_part_explains_migration_004(self):
        self.assertIn("PART 4 (migration 004)", self.raw)


class ReadmeAndWording(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = read("database", "migrations", "README.md")

    def test_004_is_listed_as_not_executed(self):
        index = self.readme.index(MIGRATION_004)
        block = self.readme[index:index + 400]
        self.assertIn("No. Prepared only. NOT executed yet", block)
        self.assertIn("has NOT been executed", self.readme)

    def test_003_record_is_unchanged(self):
        self.assertIn("Migration 003 was executed successfully in the StudySense "
                      "Supabase project on 28 November 2026. Do not execute it again.",
                      self.readme)

    def test_readme_makes_no_claim_of_live_verification_of_004(self):
        lowered = self.readme.lower()
        self.assertNotIn("migration 004 was executed", lowered)
        self.assertNotIn("migration 004 has been executed", lowered)
        self.assertNotIn("004 was verified", lowered)

    def test_readme_keeps_schema_as_do_not_execute(self):
        self.assertIn("DO NOT EXECUTE IT.", self.readme)
        self.assertIn("migrations 001, 002, 003 and 004", self.readme)

    def test_readme_has_read_only_checks_for_004(self):
        self.assertIn("Checking migration 004 (manual, read-only)", self.readme)
        self.assertIn("attendance_one_per_day is NOT listed", self.readme)
        self.assertIn("indexdef", self.readme)

    def test_readme_describes_the_definition_check(self):
        self.assertIn("have exactly the expected key columns (in order) and partial "
                      "condition", self.readme)

    def test_stale_migration_004_warnings_are_gone(self):
        stale = ("Until migration 004", "until migration 004", "SHOW_LIMIT_NOTE",
                 "ONE class per subject per day", "ONE attendance record")
        for path in (("database", "queries.py"), ("pages", "5_Attendance.py"),
                     ("utils", "analytics.py")):
            text = read(*path)
            for phrase in stale:
                self.assertNotIn(phrase, text, (path, phrase))

    def test_conflict_message_describes_the_remaining_rules(self):
        message = queries.ATTENDANCE_CONFLICT_MESSAGE
        self.assertIn("same subject, date and start time", message)
        self.assertIn("same timetable entry", message)
        self.assertIn("whole-day", message)
        self.assertNotIn("004", message)

    def test_attendance_on_documents_that_it_is_per_subject(self):
        doc = analytics.attendance_on.__doc__
        self.assertIn("LAST record", doc)
        self.assertIn("attendance_records_on", doc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
