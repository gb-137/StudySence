"""
Batch 5B tests: Attendance 2.0 in the Dashboard and in Analytics.

THESE ARE MOCK TESTS. They reuse the in-memory fake Supabase and fake
Streamlit from test_batch3a.py, the shared test world from
test_batch3b.py, the Analytics harness from test_batch3c.py and the
simulation of migration 003 from test_batch5a.py. They run the REAL
utils/analytics.py, app.py, pages/7_Analytics.py and database/queries.py.
No real Supabase, no real Streamlit, no real plotly and NO SQL.

The simulated database can behave like today (the old "one record per
subject per date" rule still on) or like it will after migration 004
(several records per subject per date). The "after 004" cases only show
that the Python code is right IF the database allows that; migration 004
is not created or run anywhere.

Rules under test (decided for Batch 5B):
  * every distinct attendance record is one class, timed or untimed;
  * present and absent are held; cancelled is shown but never held;
  * extra classes count; a legacy untimed record is NEVER ignored because
    timed records exist for the same subject and date;
  * only a repeated record id is dropped; nothing is modified or deleted.

Usage:  python3 test_batch5b.py
        (or: python3 -m pytest test_batch5b.py, if pytest is installed)
"""
import ast
import copy
import os
import unittest
from datetime import date, time

import test_batch3a as h
import test_batch3b as b
import test_batch3c as c
import test_batch5a as a5
from test_batch3a import FST, FakeAPIError, FakeDB, analytics, new_db, queries

DAY = "2026-12-02"                      # the shared test "today" (a Wednesday)
TODAY = b.TODAY
INFO = analytics.subject_info([
    {"id": "a", "name": "Maths", "target_attendance": 75},
    {"id": "b", "name": "Physics", "target_attendance": 75},
    {"id": "z", "name": "Old", "is_archived": True},
])
_counter = [0]


def R(subject="a", status="present", day=DAY, **kw):
    """A plain attendance row (no database) with a fresh id."""
    _counter[0] += 1
    row = {"id": "r%d" % _counter[0], "subject_id": subject,
           "class_date": day, "status": status}
    row.update(kw)
    return row


def timed(subject="a", status="present", start="09:00:00", end="10:00:00", **kw):
    return R(subject, status, start_time=start, end_time=end, **kw)


def E(entry_id, subject, start, end, day=2):
    return {"id": entry_id, "subject_id": subject, "day_of_week": day,
            "start_time": start, "end_time": end}


ENTRIES = [E("e1", "a", "09:00:00", "10:00:00"),
           E("e2", "a", "14:00:00", "16:00:00"),
           E("e3", "b", "11:00:00", "12:00:00"),
           E("e4", "z", "13:00:00", "14:00:00")]          # archived subject


def shown(items):
    """(hour, status, additional) for each listed class, in order."""
    return [(i["start"].hour if i["start"] else None, i["status"], i["additional"])
            for i in items]


# ======================================================================
# 1. Counting rules (plain rows, no database)
# ======================================================================
class CountingRules(unittest.TestCase):
    def test_cancelled_classes_are_never_held(self):
        rows = [R(status="present"), R(status="present"), R(status="absent"),
                R(status="cancelled"), R(status="cancelled"), R(status="cancelled"),
                R("b", "cancelled")]
        stats = analytics.attendance_summary(rows)
        a = stats["a"]
        self.assertEqual((a["present"], a["absent"], a["cancelled"], a["held"]), (2, 1, 3, 3))
        self.assertAlmostEqual(a["percent"], 200 / 3)
        self.assertEqual(stats["b"]["held"], 0)
        self.assertIsNone(stats["b"]["percent"])           # only cancelled: no %
        self.assertAlmostEqual(analytics.attendance_overall(stats), 200 / 3)

    def test_extra_classes_are_included(self):
        rows = [timed(status="present"),
                timed(status="present", class_type="extra", start="17:00:00", end="18:00:00"),
                timed(status="absent", class_type="extra", start="18:00:00", end="19:00:00"),
                timed(status="cancelled", class_type="extra", start="19:00:00", end="20:00:00")]
        a = analytics.attendance_summary(rows)["a"]
        self.assertEqual((a["present"], a["absent"], a["cancelled"]), (2, 1, 1))
        self.assertEqual(a["held"], 3)
        self.assertEqual(a["extra_held"], 2)               # a cancelled extra is not held
        self.assertAlmostEqual(a["percent"], 200 / 3)

    def test_extra_classes_can_change_whether_a_subject_is_on_target(self):
        base = [R(status="present"), R("a", "absent", day="2026-12-01")]    # 50%
        self.assertEqual(analytics.below_target(analytics.attendance_summary(base), INFO),
                         ["Maths"])
        more = base + [timed(class_type="extra", start="17:00:00", end="18:00:00"),
                       timed(class_type="extra", start="18:00:00", end="19:00:00")]
        stats = analytics.attendance_summary(more)         # 3 of 4 = 75%: on target
        self.assertEqual(stats["a"]["percent"], 75.0)
        self.assertEqual(analytics.below_target(stats, INFO), [])

    def test_legacy_untimed_records_still_count(self):
        rows = [R(status="present"), R(status="absent", day="2026-12-01")]
        a = analytics.attendance_summary(rows)["a"]
        self.assertEqual((a["held"], a["untimed_held"], a["percent"]), (2, 2, 50.0))

    def test_untimed_record_is_not_ignored_when_timed_records_exist(self):
        # Decision: every distinct record is one class.
        rows = [R(status="present"),                                  # legacy, untimed
                timed(status="present", start="09:00:00", end="10:00:00"),
                timed(status="absent", start="10:00:00", end="11:00:00")]
        a = analytics.attendance_summary(rows)["a"]
        self.assertEqual((a["present"], a["absent"], a["held"]), (2, 1, 3))
        self.assertEqual(a["untimed_held"], 1)
        self.assertAlmostEqual(a["percent"], 200 / 3)

    def test_only_repeated_record_ids_are_dropped(self):
        first = timed(status="present")
        same_id_again = copy.deepcopy(first)
        same_content_new_id = copy.deepcopy(first)
        same_content_new_id["id"] = "different"
        no_id_1, no_id_2 = {"subject_id": "a", "status": "absent"}, {"subject_id": "a", "status": "absent"}
        kept = analytics.counted_attendance(
            [first, same_id_again, same_content_new_id, no_id_1, no_id_2])
        self.assertEqual(len(kept), 4)
        self.assertEqual(analytics.attendance_summary([first, same_id_again])["a"]["held"], 1)

    def test_unknown_statuses_are_ignored_and_missing_fields_are_safe(self):
        rows = [R(status="weird"), R(status=None), {"subject_id": "a"},
                {"subject_id": "a", "status": "present"}]       # no id, no class_type
        stats = analytics.attendance_summary(rows)
        self.assertEqual(stats["a"]["held"], 1)
        self.assertEqual(stats["a"]["extra_held"], 0)           # missing class_type = regular
        self.assertEqual(stats["a"]["untimed_held"], 1)         # missing start_time = untimed
        self.assertEqual(analytics.attendance_summary([]), {})
        self.assertIsNone(analytics.attendance_overall({}))

    def test_old_result_keys_and_values_are_unchanged(self):
        rows = [R(status="present"), R(status="absent"), R(status="cancelled")]
        a = analytics.attendance_summary(rows)["a"]
        for key, value in (("present", 1), ("absent", 1), ("cancelled", 1), ("percent", 50.0)):
            self.assertEqual(a[key], value)
        self.assertEqual(set(a), {"present", "absent", "cancelled", "percent",
                                  "held", "extra_held", "untimed_held"})

    def test_breakdown_totals(self):
        rows = [R(status="present"), timed("b", "absent", class_type="extra",
                                           start="17:00:00", end="18:00:00"),
                R("b", "cancelled", day="2026-12-01")]
        totals = analytics.attendance_breakdown(analytics.attendance_summary(rows))
        self.assertEqual(totals, {"held": 2, "cancelled": 1, "extra_held": 1, "untimed_held": 1})
        self.assertEqual(analytics.attendance_breakdown({}),
                         {"held": 0, "cancelled": 0, "extra_held": 0, "untimed_held": 0})

    def test_records_on_a_day(self):
        first = R(status="present")
        rows = [first, copy.deepcopy(first), R(status="absent", day="2026-12-03"),
                R(status="present", day="bad"), R(status="weird"),
                timed(status="absent")]
        on_day = analytics.attendance_records_on(rows, date(2026, 12, 2))
        self.assertEqual(len(on_day), 2)
        self.assertEqual(analytics.attendance_records_on([], TODAY), [])

    def test_calculations_never_change_the_records(self):
        rows = [R(), timed(), timed(class_type="extra", start="17:00:00", end="18:00:00")]
        before = copy.deepcopy(rows)
        analytics.attendance_summary(rows)
        analytics.counted_attendance(rows)
        analytics.attendance_records_on(rows, TODAY)
        analytics.classes_on_day(ENTRIES, INFO, {}, weekday=2, day_records=rows)
        self.assertEqual(rows, before)

    def test_analytics_module_stays_free_of_streamlit_and_database_code(self):
        path = os.path.join(h.TREE, "utils", "analytics.py")
        tree = ast.parse(open(path, encoding="utf-8").read())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules |= {n.name.split(".")[0] for n in node.names}
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module.split(".")[0])
        self.assertEqual(modules - {"re", "datetime", "utils"}, set())


# ======================================================================
# 2. Matching records to today's classes (plain rows, no database)
# ======================================================================
class ClassMatching(unittest.TestCase):
    def classes(self, records, entries=ENTRIES):
        return analytics.classes_on_day(entries, INFO, {}, weekday=2, day_records=records)

    def test_each_class_gets_its_own_status(self):
        items = self.classes([timed(status="present", timetable_entry_id="e1"),
                              timed("a", "cancelled", "14:00:00", "16:00:00", timetable_entry_id="e2")])
        self.assertEqual(shown(items), [(9, "present", False), (11, None, False),
                                        (14, "cancelled", False)])
        self.assertEqual(analytics.class_summary(items),
                         {"scheduled": 2, "cancelled": 1, "subjects": 2, "marked": 1})

    def test_untimed_record_applies_to_every_class_of_the_subject_like_before(self):
        old = analytics.classes_on_day(ENTRIES, INFO, {"a": "cancelled"}, weekday=2)
        new = self.classes([R(status="cancelled")])
        keys = ("subject_id", "start", "end", "status", "cancelled", "marked")
        self.assertEqual([{k: i[k] for k in keys} for i in old],
                         [{k: i[k] for k in keys} for i in new])
        self.assertTrue(all(i["cancelled"] for i in new if i["subject_id"] == "a"))

    def test_a_linked_record_beats_the_untimed_one(self):
        items = self.classes([R(status="absent"),
                              timed(status="present", timetable_entry_id="e1")])
        by_start = {i["start"].hour: i["status"] for i in items}
        self.assertEqual(by_start[9], "present")           # its own record
        self.assertEqual(by_start[14], "absent")           # no link: whole-day record

    def test_times_are_never_used_to_guess_a_match(self):
        unlinked = timed(status="present", start="09:00:00", end="10:00:00")   # same time as e1
        items = self.classes([unlinked])
        self.assertEqual(shown(items)[0], (9, None, False))                   # e1 stays unmarked
        extra = [i for i in items if i["additional"]]
        self.assertEqual(len(extra), 1)
        self.assertIs(extra[0]["record"], unlinked)
        self.assertEqual(analytics.class_summary(items)["scheduled"], 4)

    def test_extra_and_unscheduled_classes_are_listed_in_time_order(self):
        items = self.classes([
            timed("b", "present", "10:00:00", "11:00:00", class_type="extra"),
            timed("a", "absent", "12:00:00", "13:00:00")])        # regular, no link
        self.assertEqual(shown(items), [(9, None, False), (10, "present", True),
                                        (11, None, False), (12, "absent", True),
                                        (14, None, False)])
        self.assertEqual(items[1]["type"], "extra")
        self.assertEqual(items[3]["type"], "class")

    def test_present_and_absent_extras_count_as_held_cancelled_does_not(self):
        extras = [timed("a", "present", "17:00:00", "18:00:00", class_type="extra"),
                  timed("a", "absent", "18:00:00", "19:00:00", class_type="extra"),
                  timed("a", "cancelled", "19:00:00", "20:00:00", class_type="extra")]
        items = self.classes(extras, entries=[])
        self.assertEqual(analytics.class_summary(items),
                         {"scheduled": 2, "cancelled": 1, "subjects": 1, "marked": 1})
        self.assertEqual(analytics.class_summary(self.classes(extras[2:], entries=[])),
                         {"scheduled": 0, "cancelled": 1, "subjects": 0, "marked": 0})

    def test_archived_and_unknown_subjects_are_left_out(self):
        items = self.classes([timed("z", "present", class_type="extra"),
                              timed("nope", "present", class_type="extra")], entries=[])
        self.assertEqual(items, [])

    def test_a_regular_class_moved_from_another_day_is_listed(self):
        moved = timed("a", "present", "16:00:00", "17:00:00", timetable_entry_id="e9")
        items = self.classes([moved], entries=[ENTRIES[0]])        # e9 is not today's
        self.assertEqual(shown(items), [(9, None, False), (16, "present", True)])

    def test_untimed_record_of_a_subject_with_no_class_today_is_not_listed(self):
        self.assertEqual(self.classes([R("b", "present")], entries=[ENTRIES[0]])[0]["status"], None)
        self.assertEqual(len(self.classes([R("b", "present")], entries=[ENTRIES[0]])), 1)

    def test_entries_of_other_weekdays_are_skipped(self):
        other = E("e7", "a", "08:00:00", "09:00:00", day=3)
        self.assertEqual(len(self.classes([], entries=[other, ENTRIES[0]])), 1)

    def test_entries_without_an_id_only_use_the_untimed_record(self):
        entry = {"subject_id": "a", "day_of_week": 2, "start_time": "09:00:00", "end_time": "10:00:00"}
        items = self.classes([R(status="present")], entries=[entry])
        self.assertEqual(shown(items), [(9, "present", False)])

    def test_original_call_style_still_works(self):
        items = analytics.classes_on_day(ENTRIES, INFO, {"a": "present"}, weekday=2)
        self.assertEqual(len(items), 3)
        self.assertTrue(all(i["record"] is None and i["additional"] is False for i in items))
        self.assertEqual(analytics.class_summary(items),
                         {"scheduled": 3, "cancelled": 0, "subjects": 2, "marked": 1})


# ======================================================================
# 3. Dashboard and Analytics pages (fake database, real pages)
# ======================================================================
class Pages(c.AnalyticsCase):
    legacy_rule = False                    # True = like today, before migration 004

    def setUp(self):
        super().setUp()
        a5.WRITES.clear()
        a5.STATE["legacy_one_per_day"] = self.legacy_rule
        h.Query.execute = a5._execute
        self.addCleanup(self._restore)

    @staticmethod
    def _restore():
        h.Query.execute = a5._real_execute
        a5.STATE["legacy_one_per_day"] = False

    def world(self):
        db = new_db()
        db.tables["user_settings"].append(
            {"user_id": "user-a", "timezone": b.TZ, "weekly_goal_minutes": 600})
        s = {"maths": queries.add_subject({"name": "Maths", "target_attendance": 75}),
             "phys": queries.add_subject({"name": "Physics", "target_attendance": 75}),
             "old": queries.add_subject({"name": "Old"})}
        queries.archive_subject(s["old"]["id"])

        def entry(key, start, end):
            return queries.add_timetable_entry({
                "subject_id": s[key]["id"], "day_of_week": 2,
                "start_time": start, "end_time": end})
        s["e1"] = entry("maths", "09:00:00", "10:00:00")
        s["e2"] = entry("maths", "14:00:00", "16:00:00")
        s["e3"] = entry("phys", "11:00:00", "12:00:00")
        entry("old", "13:00:00", "14:00:00")
        return s

    def add(self, subject, status, start=None, end=None, **kw):
        return queries.add_attendance_class(
            subject["id"], DAY, status, start_time=start, end_time=end, **kw)

    def attendance_world(self):
        s = self.world()
        self.add(s["maths"], "present", "09:00", "10:00", timetable_entry_id=s["e1"]["id"])
        self.add(s["maths"], "cancelled", "14:00", "16:00", timetable_entry_id=s["e2"]["id"])
        self.add(s["maths"], "absent", "12:00", "13:00")                  # unscheduled
        self.add(s["phys"], "present", "17:00", "18:00", class_type="extra")
        self.add(s["old"], "absent", "15:00", "16:00", class_type="extra")  # archived
        return s

    
    def test_dashboard_counts_each_class_on_its_own(self):
        self.attendance_world()
        cards = self.run_dashboard()

        # Listed: e1 present, Maths 12:00 absent, e3 unmarked,
        # Physics extra present. One class is cancelled.
        self.assertEqual(cards["Classes today"][1], "4")
        self.assertEqual(
            cards["Classes today"][2],
            "Attendance marked for 1 of 2 subjects · 1 cancelled",
        )

        # Maths: 1 present + 1 absent; Physics: 1 present;
        # Old: 1 absent (archived history).
        self.assertEqual(cards["Attendance"][1], "50.0%")
        self.assertEqual(cards["Attendance"][2], "1 subject below target")
    def test_class_list_labels_extra_and_unscheduled_classes(self):
        self.attendance_world()
        self.run_dashboard()
        text = self.md()
        self.assertIn("Extra", text)
        self.assertIn("Regular – unscheduled", text)
        self.assertIn("🚫 Cancelled", text)
        self.assertIn("✅ Present", text)
        self.assertIn("❌ Absent", text)
        self.assertNotIn("Old", text)                      # archived subject hidden

    def test_analytics_shows_the_same_overall_and_the_breakdown(self):
        self.attendance_world()
        dash = self.run_dashboard()
        FST.reset()
        ana = self.run_analytics()
        self.assertEqual(ana["Overall"][1], dash["Attendance"][1])
        self.assertEqual(ana["Records"][1], "5")           # every record, cancelled too
        self.assertEqual(ana["Held classes"][1], "4")
        self.assertEqual(ana["Extra classes"][1], "2")     # Physics + Old (history)
        self.assertEqual(ana["Cancelled classes"][1], "1")
        self.assertEqual(ana["Below target"][1], "1")
        self.assertNotIn("without class times", self.md())

    def test_legacy_record_plus_timed_records_all_count(self):
        s = self.world()
        queries.set_attendance(s["maths"]["id"], DAY, "present")                  # legacy
        self.add(s["maths"], "absent", "09:00", "10:00", timetable_entry_id=s["e1"]["id"])
        self.add(s["maths"], "present", "18:00", "19:00", class_type="extra")
        dash = self.run_dashboard()
        # Maths: present, absent, present = 3 held classes, 2 of 3
        self.assertEqual(dash["Attendance"][1], "66.7%")
        # e1 own record (absent), e2 whole-day record (present), extra present, e3 unmarked
        self.assertEqual(dash["Classes today"][1], "4")
        self.assertEqual(dash["Classes today"][2], "Attendance marked for 1 of 2 subjects")
        FST.reset()
        ana = self.run_analytics()
        self.assertEqual(ana["Held classes"][1], "3")
        self.assertIn("1 held record without class times", self.md())

    def test_a_cancelled_class_is_shown_but_not_held(self):
        s = self.world()
        self.add(s["maths"], "cancelled", "09:00", "10:00", timetable_entry_id=s["e1"]["id"])
        dash = self.run_dashboard()
        self.assertEqual(dash["Classes today"][1], "2")                       # e2 and e3
        self.assertEqual(dash["Classes today"][2],
                         "Attendance marked for 0 of 2 subjects · 1 cancelled")
        self.assertEqual(dash["Attendance"][1:], ("–", "No classes counted yet"))

    def test_attendance_that_cannot_be_loaded_leaves_the_class_list_working(self):
        self.world()
        FakeDB.current.fail[("attendance_records", "select")] = FakeAPIError("42501", "denied")
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1], "3")
        self.assertEqual(cards["Attendance"][1:], ("–", "Could not load"))

    def test_viewing_never_writes_to_attendance_records(self):
        self.attendance_world()
        before = copy.deepcopy(FakeDB.current.tables["attendance_records"])
        a5.WRITES.clear()
        self.run_dashboard()
        FST.reset()
        self.run_analytics()
        self.assertEqual(a5.attendance_writes(), [])
        self.assertEqual(FakeDB.current.tables["attendance_records"], before)


class PagesBeforeMigration004(Pages):
    """Today's database: one record per subject per date. Legacy data only."""
    legacy_rule = True

    def test_legacy_only_results_are_exactly_the_old_ones(self):
        b.build_world()                         # whole-day records from Batch 3B
        dash = self.run_dashboard()
        self.assertEqual(dash["Attendance"][1:], ("62.5%", "1 subject below target"))
        self.assertEqual(dash["Classes today"][1], "2")
        self.assertEqual(dash["Classes today"][2],
                         "Attendance marked for 1 of 1 subject · 1 cancelled")
        FST.reset()
        ana = self.run_analytics()
        self.assertEqual(ana["Overall"][1], "62.5%")
        self.assertEqual(ana["Records"][1], "9")
        self.assertEqual(ana["Held classes"][1], "8")
        self.assertEqual(ana["Extra classes"][1], "0")
        self.assertEqual(ana["Cancelled classes"][1], "1")
        self.assertIn("8 held records without class times", self.md())

    def test_one_timed_extra_class_on_its_own_day_is_counted(self):
        b.build_world()
        phys = [r for r in FakeDB.current.tables["subjects"] if r["name"] == "Physics"][0]
        queries.add_attendance_class(phys["id"], "2026-12-03", "present", class_type="extra",
                                     start_time="17:00", end_time="18:00")
        ana = self.run_analytics()
        self.assertEqual(ana["Overall"][1], "66.7%")        # 6 present of 9 held
        self.assertEqual(ana["Extra classes"][1], "1")

    # The inherited "after 004" cases need several records per date, which
    # today's database refuses, so they do not run in this variant.
    test_dashboard_counts_each_class_on_its_own = None
    test_class_list_labels_extra_and_unscheduled_classes = None
    test_analytics_shows_the_same_overall_and_the_breakdown = None
    test_legacy_record_plus_timed_records_all_count = None
    test_a_cancelled_class_is_shown_but_not_held = None
    test_attendance_that_cannot_be_loaded_leaves_the_class_list_working = None
    test_viewing_never_writes_to_attendance_records = None


# ======================================================================
# What the mock cannot prove (also listed in the batch report)
# ======================================================================
#  * That the real Supabase database contains the migration 003 columns
#    and behaves like the simulation in test_batch5a.py.
#  * Anything about migration 004, which does not exist yet: the "after
#    004" cases only check the Python code against the simulated rule.
#  * How the pages look in a real browser (cards, colours, mobile layout).
if __name__ == "__main__":
    unittest.main(verbosity=2)
