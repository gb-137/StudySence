"""
Batch 3B tests (dashboard). MOCK tests again: they reuse the fake Supabase
and fake Streamlit from test_batch3a.py and run the REAL app.py,
utils/analytics.py and database/queries.py. No real database, no real
Streamlit.

Usage: TREE=/path/to/repo python3 test_batch3b.py
"""
import sys
import unittest
from datetime import date, datetime, time, timezone

import test_batch3a as h          # sets up the fakes (needs TREE env var)
from test_batch3a import (FST, FakeAPIError, FakeDB, RerunSignal, analytics,
                          helpers, load_page, mk_subject, new_db, queries)

TODAY = date(2026, 12, 2)         # a Wednesday, weekday() == 2
NOW = datetime(2026, 12, 2, 4, 15, tzinfo=timezone.utc)   # 9:45 AM in IST
TZ = "Asia/Kolkata"

helpers.today_in_zone = lambda tz=None: TODAY
helpers.now_in_zone = lambda tz=None: NOW.astimezone(helpers.get_zone(tz))

# recording ui stub (the harness one ignores metric_row)
CARDS = []
h.ui_stub.metric_row = lambda items: CARDS.append(list(items))
h.ui_stub.page_header = lambda *a, **k: None
h.auth_stub.require_login = lambda: "user"
h.auth_stub.get_user_email = lambda: "me@example.com"


def sess(sid, start_utc, minutes):
    """A finished session row written straight into the fake table."""
    start = datetime.fromisoformat(start_utc).replace(tzinfo=timezone.utc)
    end = start.timestamp() + minutes * 60
    FakeDB.current.tables["study_sessions"].append({
        "id": "s-" + start_utc + sid, "user_id": FakeDB.current.user,
        "subject_id": sid, "started_at": start_utc + "Z",
        "ended_at": datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z"),
        "duration_seconds": minutes * 60, "source": "manual"})


def attendance(sid, day, status):
    queries.set_attendance(sid, day, status)


def build_world():
    """Maths(target 90), Physics, Chem (no classes), Old (archived)."""
    db = new_db()
    db.tables["user_settings"].append(
        {"user_id": "user-a", "timezone": TZ, "weekly_goal_minutes": 600})
    maths = queries.add_subject({"name": "Maths", "target_attendance": 90})
    phys = queries.add_subject({"name": "Physics"})
    chem = queries.add_subject({"name": "Chem"})
    old = queries.add_subject({"name": "Old"})
    queries.archive_subject(old["id"])

    # timetable: Wednesday = 2
    def tt(sid, day, start, end, room=None):
        values = {"subject_id": sid, "day_of_week": day,
                  "start_time": start, "end_time": end}
        if room:
            values["room"] = room
        queries.add_timetable_entry(values)
    tt(maths["id"], 2, "14:00:00", "16:00:00", "Lab 2")     # shown second
    tt(maths["id"], 2, "09:00:00", "10:00:00", "A101")      # shown first
    tt(phys["id"], 2, "11:00:00", "12:00:00")               # cancelled today
    tt(old["id"], 2, "13:00:00", "14:00:00")                # archived: hidden
    tt(maths["id"], 3, "09:00:00", "10:00:00")              # Thursday: ignored

    # attendance
    attendance(maths["id"], "2026-12-02", "present")
    attendance(phys["id"], "2026-12-02", "cancelled")
    for d in ("2026-11-20", "2026-11-21", "2026-11-22"):
        attendance(maths["id"], d, "present")
    attendance(maths["id"], "2026-11-23", "absent")
    attendance(phys["id"], "2026-11-20", "present")
    attendance(old["id"], "2026-11-20", "absent")
    attendance(old["id"], "2026-11-21", "absent")

    # study sessions (UTC). Today starts 2026-12-01T18:30Z in IST.
    sess(maths["id"], "2026-12-02T03:30:00", 30)    # today
    sess(maths["id"], "2026-12-02T03:45:00", 60)    # today
    sess(old["id"], "2026-12-02T02:00:00", 15)      # today, archived subject
    sess(maths["id"], "2026-11-30T05:00:00", 60)    # Monday (this week)
    sess(maths["id"], "2026-11-25T05:00:00", 600)   # last week: excluded

    # assignments
    def asg(sid, title, due, status="pending"):
        queries.add_assignment({"subject_id": sid, "title": title,
                                "due_date": due, "status": status})
    asg(maths["id"], "Maths due today", "2026-12-02")
    asg(maths["id"], "Maths overdue", "2026-12-01")
    asg(maths["id"], "Maths done", "2026-12-03", "submitted")
    asg(phys["id"], "Physics soon", "2026-12-05", "in_progress")
    asg(old["id"], "Old overdue", "2026-11-30")      # archived
    asg(old["id"], "Old soon", "2026-12-03")         # archived
    return db, {"maths": maths, "phys": phys, "chem": chem, "old": old}


def timer_row(sid, started="2026-12-02T03:30:00Z"):
    FakeDB.current.tables["study_sessions"].append({
        "id": "run", "user_id": FakeDB.current.user, "subject_id": sid,
        "started_at": started, "ended_at": None, "duration_seconds": None,
        "source": "timer"})


class DashboardCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = load_page("app.py", "app_page")

    def setUp(self):
        FST.reset()
        CARDS.clear()
        self.tables_hit = []
        real_table = FakeDB.table

        def counting(db, name):
            self.tables_hit.append(name)
            return real_table(db, name)
        FakeDB.table = counting
        self.addCleanup(setattr, FakeDB, "table", real_table)

    def run_dashboard(self):
        self.app.show_dashboard()
        flat = [item for row in CARDS for item in row]
        return {item[0]: item for item in flat}

    def md(self):
        return "\n".join(t for k, t in FST.log if k == "markdown")


class DashboardFull(DashboardCase):
    def test_all_four_cards(self):
        build_world()
        cards = self.run_dashboard()
        # study: today 30+60+15 = 105m (archived time counts); week +60 = 165m
        self.assertEqual(cards["Study time today"][1], "1h 45m")
        self.assertEqual(cards["Study time today"][2], "This week: 2h 45m (27% of goal)")
        # classes: Maths x2 scheduled; Physics cancelled; Old (archived) hidden
        self.assertEqual(cards["Classes today"][1], "2")
        self.assertEqual(cards["Classes today"][2],
                         "Attendance marked for 1 of 1 subject · 1 cancelled")
        # attendance overall: present 5 (M4+P1) / absent 3 (M1+Old2) = 62.5%
        self.assertEqual(cards["Attendance"][1], "62.5%")
        self.assertEqual(cards["Attendance"][2], "1 subject below target")  # Maths 80<90
        # assignments: active only. due soon: today + physics = 2; overdue 1
        self.assertEqual(cards["Assignments due"][1], "2")
        self.assertEqual(cards["Assignments due"][2], "1 overdue")

    def test_cancelled_class_not_counted_but_shown(self):
        build_world()
        self.run_dashboard()
        md = self.md()
        self.assertIn("Physics", md)
        self.assertIn("🚫 Cancelled", md)
        self.assertIn("✅ Present", md)

    def test_class_list_order_and_archived_hidden(self):
        build_world()
        self.run_dashboard()
        cards = [t for k, t in FST.log if k == "markdown" and "ss-card" in t]
        names = [c for c in cards if "Maths" in c or "Physics" in c]
        pos = lambda s: next(i for i, c in enumerate(cards) if s in c)
        self.assertLess(pos("9:00 AM – 10:00 AM"), pos("11:00 AM – 12:00 PM"))
        self.assertLess(pos("11:00 AM – 12:00 PM"), pos("2:00 PM – 4:00 PM"))
        joined = self.md()
        self.assertNotIn("1:00 PM – 2:00 PM", joined)       # archived class
        self.assertIn("Room: A101", joined)

    def test_archived_assignments_excluded_everywhere_actionable(self):
        build_world()
        cards = self.run_dashboard()
        md = self.md()
        self.assertNotIn("Old overdue", md)
        self.assertNotIn("Old soon", md)
        self.assertEqual(cards["Assignments due"][2], "1 overdue")   # not 2
        # next assignments: earliest first, max 3, submitted excluded
        order = [m for m in ("Maths overdue", "Maths due today", "Physics soon")
                 if m in md]
        self.assertEqual(order, ["Maths overdue", "Maths due today", "Physics soon"])
        self.assertNotIn("Maths done", md)

    def test_archived_history_still_counts_in_totals(self):
        _, w = build_world()
        cards = self.run_dashboard()
        self.assertEqual(cards["Study time today"][1], "1h 45m")   # incl. Old 15m
        self.assertEqual(cards["Attendance"][1], "62.5%")           # incl. Old absences

    def test_running_timer_shown_with_archived_name(self):
        _, w = build_world()
        timer_row(w["old"]["id"], "2026-12-02T03:30:00Z")
        self.run_dashboard()
        md = self.md()
        self.assertIn("Timer running", md)
        self.assertIn("Old (archived)", md)
        self.assertIn("9:00 AM", md)
        self.assertIn("45m so far", md)
        # a running session adds no study time
        self.assertEqual(CARDS[0][0][1], "1h 45m")

    def test_no_timer_means_no_timer_card(self):
        build_world()
        self.run_dashboard()
        self.assertNotIn("Timer running", self.md())

    def test_query_budget(self):
        build_world()
        self.tables_hit.clear()          # count only the dashboard's own calls
        self.run_dashboard()
        hits = {t: self.tables_hit.count(t) for t in set(self.tables_hit)}
        self.assertEqual(hits, {"user_settings": 1, "subjects": 1,
                                "study_sessions": 2, "timetable_entries": 1,
                                "attendance_records": 1, "assignments": 1})


class DashboardEdges(DashboardCase):
    def test_new_user_gets_getting_started_and_minimal_queries(self):
        db = new_db()
        db.tables["user_settings"].append({"user_id": "user-a", "timezone": TZ,
                                           "weekly_goal_minutes": 600})
        self.app.show_dashboard()
        self.assertEqual(CARDS, [])
        self.assertTrue(any(k == "empty" for k, _ in FST.log))
        self.assertEqual(sorted(set(self.tables_hit)), ["subjects", "user_settings"])

    def test_subjects_but_no_activity(self):
        db = new_db()
        db.tables["user_settings"].append({"user_id": "user-a", "timezone": TZ,
                                           "weekly_goal_minutes": 600})
        mk_subject("Maths")
        cards = self.run_dashboard()
        self.assertEqual(cards["Study time today"][1:], ("0m", "This week: 0m (0% of goal)"))
        self.assertEqual(cards["Classes today"][1:], ("0", "No classes scheduled"))
        self.assertEqual(cards["Attendance"][1:], ("–", "No classes counted yet"))
        self.assertEqual(cards["Assignments due"][1:], ("0", "None overdue"))
        self.assertIn("No classes today.", [t for k, t in FST.log if k == "empty"])

    def test_all_classes_cancelled(self):
        db = new_db()
        db.tables["user_settings"].append({"user_id": "user-a", "timezone": TZ,
                                           "weekly_goal_minutes": 600})
        m = mk_subject("Maths")
        queries.add_timetable_entry({"subject_id": m["id"], "day_of_week": 2,
                                     "start_time": "09:00:00", "end_time": "10:00:00"})
        attendance(m["id"], "2026-12-02", "cancelled")
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1], "0")
        self.assertEqual(cards["Classes today"][2], "1 cancelled")

    def test_two_classes_same_subject_marked_per_subject(self):
        db = new_db()
        db.tables["user_settings"].append({"user_id": "user-a", "timezone": TZ})
        m = mk_subject("Maths")
        for start, end in (("09:00:00", "10:00:00"), ("11:00:00", "12:00:00")):
            queries.add_timetable_entry({"subject_id": m["id"], "day_of_week": 2,
                                         "start_time": start, "end_time": end})
        attendance(m["id"], "2026-12-02", "present")
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1], "2")
        self.assertEqual(cards["Classes today"][2], "Attendance marked for 1 of 1 subject")

    def test_missing_settings_row_falls_back(self):
        db = new_db()                      # no user_settings row: it is created
        mk_subject("Maths")
        cards = self.run_dashboard()
        self.assertEqual(cards["Study time today"][1], "0m")
        self.assertNotIn("of goal", cards["Study time today"][2])   # fake row has no goal

    def test_settings_failure_falls_back_to_default_zone(self):
        db = new_db()
        mk_subject("Maths")
        db.fail[("user_settings", "select")] = FakeAPIError("42501", "denied")
        cards = self.run_dashboard()
        self.assertEqual(cards["Study time today"][1], "0m")

    def test_one_failed_source_does_not_break_the_rest(self):
        db, w = build_world()
        db.fail[("attendance_records", "select")] = FakeAPIError("42501", "denied")
        cards = self.run_dashboard()
        self.assertEqual(cards["Attendance"][1:], ("–", "Could not load"))
        self.assertEqual(cards["Study time today"][1], "1h 45m")
        self.assertEqual(cards["Assignments due"][1], "2")
        self.assertTrue(any("attendance records" in t for k, t in FST.log if k == "error"))
        self.assertIn("cancelled classes may be counted", FST.text(("caption",)))

    def test_subjects_failure_blanks_dependent_cards_only(self):
        db, w = build_world()
        db.fail[("subjects", "select")] = FakeAPIError("42501", "denied")
        cards = self.run_dashboard()
        self.assertEqual(cards["Classes today"][1:], ("–", "Could not load"))
        self.assertEqual(cards["Assignments due"][1:], ("–", "Could not load"))
        self.assertEqual(cards["Study time today"][1], "1h 45m")
        self.assertEqual(cards["Attendance"][1], "62.5%")

    def test_other_users_data_never_shown(self):
        db, w = build_world()
        db.user = "user-b"
        db.tables["user_settings"].append({"user_id": "user-b", "timezone": TZ})
        self.app.show_dashboard()                 # B has no subjects
        self.assertEqual(CARDS, [])
        self.assertNotIn("Maths", self.md())

    def test_expired_login_logs_out_and_reruns(self):
        db, w = build_world()
        logged = []
        h.auth_stub.logout = lambda: logged.append(1)
        real = queries.list_subjects
        queries.list_subjects = lambda **k: (_ for _ in ()).throw(h.NotLoggedInError())
        try:
            with self.assertRaises(RerunSignal):
                self.app.show_dashboard()
        finally:
            queries.list_subjects = real
        self.assertEqual(logged, [1])

    def test_user_text_is_escaped(self):
        db = new_db()
        db.tables["user_settings"].append({"user_id": "user-a", "timezone": TZ})
        m = queries.add_subject({"name": "<b>X</b>"})
        queries.add_timetable_entry({"subject_id": m["id"], "day_of_week": 2,
                                     "start_time": "09:00:00", "end_time": "10:00:00",
                                     "room": "<script>"})
        queries.add_assignment({"subject_id": m["id"], "title": "<i>t</i>",
                                "due_date": "2026-12-03"})
        self.run_dashboard()
        md = self.md()
        self.assertNotIn("<script>", md)
        self.assertNotIn("<b>X</b>", md)
        self.assertNotIn("<i>t</i>", md)
        self.assertIn("&lt;b&gt;X&lt;/b&gt;", md)


class AnalyticsAdditions(unittest.TestCase):
    def info(self):
        return analytics.subject_info([
            {"id": "a", "name": "A", "is_archived": False, "color": "#112233"},
            {"id": "z", "name": "Z", "is_archived": True},
        ])

    def test_parse_clock(self):
        self.assertEqual(analytics.parse_clock("09:30:15"), time(9, 30))
        self.assertEqual(analytics.parse_clock(time(9, 30, 5)), time(9, 30))
        for bad in (None, "", "nope", 5):
            self.assertIsNone(analytics.parse_clock(bad))

    def test_active_only(self):
        rows = [{"subject_id": "a"}, {"subject_id": "z"}, {"subject_id": "q"},
                {"subject_id": None}]
        self.assertEqual(analytics.active_only(rows, self.info()), [{"subject_id": "a"}])
        self.assertEqual(analytics.active_only([], self.info()), [])

    def test_attendance_on(self):
        recs = [{"subject_id": "a", "class_date": "2026-12-02", "status": "cancelled"},
                {"subject_id": "b", "class_date": "2026-12-01", "status": "present"},
                {"subject_id": "c", "class_date": "bad", "status": "present"},
                {"subject_id": "d", "class_date": "2026-12-02", "status": "weird"}]
        self.assertEqual(analytics.attendance_on(recs, date(2026, 12, 2)), {"a": "cancelled"})
        self.assertEqual(analytics.attendance_on([], date(2026, 12, 2)), {})

    def test_classes_on_day_and_summary(self):
        entries = [
            {"subject_id": "a", "day_of_week": 2, "start_time": None, "end_time": None},
            {"subject_id": "a", "day_of_week": 2, "start_time": "10:00:00", "end_time": "11:00:00"},
            {"subject_id": "z", "day_of_week": 2, "start_time": "08:00:00", "end_time": "09:00:00"},
            {"subject_id": "a", "day_of_week": 3, "start_time": "08:00:00", "end_time": "09:00:00"},
        ]
        items = analytics.classes_on_day(entries, self.info(), {"a": "cancelled"}, weekday=2)
        self.assertEqual([i["start"] for i in items], [time(10, 0), None])   # no time last
        self.assertTrue(all(i["cancelled"] for i in items))
        self.assertEqual(analytics.class_summary(items),
                         {"scheduled": 0, "cancelled": 2, "subjects": 0, "marked": 0})
        items = analytics.classes_on_day(entries, self.info(), {"a": "present"}, weekday=2)
        self.assertEqual(analytics.class_summary(items),
                         {"scheduled": 2, "cancelled": 0, "subjects": 1, "marked": 1})
        self.assertEqual(analytics.class_summary([]),
                         {"scheduled": 0, "cancelled": 0, "subjects": 0, "marked": 0})


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
  
