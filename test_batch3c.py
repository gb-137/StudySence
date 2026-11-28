"""
Batch 3C tests (Analytics page: archived subjects). MOCK tests again: they
reuse the fake Supabase and fake Streamlit from test_batch3a.py and the
test data from test_batch3b.py, and run the REAL pages/7_Analytics.py, the
REAL app.py (Dashboard), utils/analytics.py and database/queries.py.
plotly is replaced by a stand-in, because charts are not what is tested.
No real database, no real Streamlit, no real plotly.

Usage: TREE=/path/to/repo python3 test_batch3c.py
"""
import ast
import os
import sys
import types
import unittest
from unittest import mock

import test_batch3a as h          # sets up the fakes (needs TREE env var)
import test_batch3b as b          # shared world, CARDS recorder, fixed "today"
from test_batch3a import FST, FakeDB, load_page, new_db, queries

# Stand-in for plotly (not installed in the test environment).
_plotly = types.ModuleType("plotly")
_go = mock.MagicMock(name="plotly.graph_objects")
_plotly.graph_objects = _go
sys.modules.setdefault("plotly", _plotly)
sys.modules.setdefault("plotly.graph_objects", _go)

# The fake streamlit returns None for every widget; the page needs a period.
FST.radio = lambda *args, **kwargs: 30


class AnalyticsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = load_page("pages/7_Analytics.py", "analytics_page")
        cls.app = load_page("app.py", "app_page")

    def setUp(self):
        FST.reset()
        b.CARDS.clear()

    def run_analytics(self):
        self.page.main()
        flat = [item for row in b.CARDS for item in row]
        return {item[0]: item for item in flat}

    def run_dashboard(self):
        b.CARDS.clear()
        self.app.show_dashboard()
        flat = [item for row in b.CARDS for item in row]
        return {item[0]: item for item in flat}

    def md(self):
        return "\n".join(t for k, t in FST.log if k == "markdown")


class AssignmentsExcludeArchived(AnalyticsCase):
    """World: 4 active assignments, 2 of an archived subject (Old)."""

    def test_counts_use_active_subjects_only(self):
        b.build_world()
        cards = self.run_analytics()
        self.assertEqual(cards["Overdue"][1], "1")        # not 2 (Old overdue)
        self.assertEqual(cards["Due in 7 days"][1], "2")  # not 3 (Old soon)
        self.assertEqual(cards["Submitted"][1], "1")
        self.assertEqual(cards["Pending"][1], "2")        # not 4
        self.assertEqual(cards["In progress"][1], "1")

    def test_priority_line_and_next_list_exclude_archived(self):
        b.build_world()
        # The fake database does not apply column defaults, so set priorities.
        priorities = {"Maths due today": "high", "Maths overdue": "medium",
                      "Maths done": "high", "Physics soon": "low",
                      "Old overdue": "high", "Old soon": "high"}
        for row in FakeDB.current.tables["assignments"]:
            row["priority"] = priorities[row["title"]]
        self.run_analytics()
        md = self.md()
        # open + active: due today (high), overdue (medium), Physics (low).
        # Counting Old's two high-priority tasks would give High 3.
        self.assertIn("High 1 · Medium 1 · Low 1", md)
        for title in ("Maths overdue", "Maths due today", "Physics soon"):
            self.assertIn(title, md)
        self.assertNotIn("Old overdue", md)
        self.assertNotIn("Old soon", md)
        self.assertNotIn("Maths done", md)                # submitted

    def test_next_list_is_earliest_first(self):
        b.build_world()
        self.run_analytics()
        md = self.md()
        order = sorted(
            ("Maths overdue", "Maths due today", "Physics soon"),
            key=md.index,
        )
        self.assertEqual(
            order, ["Maths overdue", "Maths due today", "Physics soon"]
        )

    def test_highlight_overdue_count_is_active_only(self):
        b.build_world()
        self.run_analytics()
        md = self.md()
        self.assertIn("1 assignment overdue", md)
        self.assertNotIn("2 assignments overdue", md)

    def test_page_says_archived_subjects_are_not_counted(self):
        b.build_world()
        self.run_analytics()
        captions = [t for k, t in FST.log if k == "caption"]
        self.assertIn(
            "Active subjects only. Archived subjects are not counted.",
            captions,
        )

    def test_only_archived_subject_has_assignments(self):
        db = new_db()
        db.tables["user_settings"].append(
            {"user_id": "user-a", "timezone": b.TZ, "weekly_goal_minutes": 600})
        queries.add_subject({"name": "Active, no work"})
        old = queries.add_subject({"name": "Old"})
        queries.add_assignment({"subject_id": old["id"], "title": "Old task",
                                "due_date": "2026-11-01", "status": "pending",
                                "priority": "high"})
        queries.archive_subject(old["id"])
        cards = self.run_analytics()
        self.assertNotIn("Overdue", cards)
        self.assertIn(
            ("empty", "No assignments for your active subjects."), FST.log)
        self.assertNotIn("Old task", self.md())


class DashboardAndAnalyticsAgree(AnalyticsCase):
    def test_overdue_and_due_soon_match_the_dashboard(self):
        b.build_world()
        dash = self.run_dashboard()
        FST.reset()
        ana = self.run_analytics()
        # Dashboard card: value = due in 7 days, caption = "N overdue"
        self.assertEqual(dash["Assignments due"][1], ana["Due in 7 days"][1])
        self.assertEqual(dash["Assignments due"][2],
                         ana["Overdue"][1] + " overdue")

    def test_agree_when_nothing_is_archived(self):
        db = new_db()
        db.tables["user_settings"].append(
            {"user_id": "user-a", "timezone": b.TZ, "weekly_goal_minutes": 600})
        maths = queries.add_subject({"name": "Maths"})
        queries.add_assignment({"subject_id": maths["id"], "title": "Late",
                                "due_date": "2026-11-30", "status": "pending"})
        queries.add_assignment({"subject_id": maths["id"], "title": "Soon",
                                "due_date": "2026-12-04", "status": "pending"})
        dash = self.run_dashboard()
        FST.reset()
        ana = self.run_analytics()
        self.assertEqual(ana["Overdue"][1], "1")
        self.assertEqual(ana["Due in 7 days"][1], "1")
        self.assertEqual(dash["Assignments due"][1], "1")
        self.assertEqual(dash["Assignments due"][2], "1 overdue")


class HistoryIsPreserved(AnalyticsCase):
    """Study time and attendance must still include archived subjects."""

    def test_attendance_includes_archived_history(self):
        b.build_world()
        cards = self.run_analytics()
        # present 5 / absent 3 (Maths 4+1, Physics 1, Old 0+2) = 62.5%
        self.assertEqual(cards["Overall"][1], "62.5%")
        self.assertEqual(cards["Records"][1], "9")        # incl. Old's 2
        self.assertEqual(cards["Below target"][1], "1")   # Maths only; Old is
        #                                                   archived, not listed

    def test_study_time_includes_archived_history(self):
        b.build_world()
        cards = self.run_analytics()
        # last 30 days: 105 (today, incl. Old 15) + 60 (Monday) + 600 = 765 min
        self.assertEqual(cards["Total"][1], "12h 45m")    # 12h 30m w/o Old


class NoticeFunctionLocation(unittest.TestCase):
    """Part 2: get_notice() lives in auth.py with its NOTICE_KEY; ui.py has none."""

    @staticmethod
    def _tree(relpath):
        path = os.path.join(h.TREE, relpath)
        with open(path, encoding="utf-8") as handle:
            return ast.parse(handle.read())

    def test_auth_defines_get_notice_and_its_key(self):
        tree = self._tree("utils/auth.py")
        functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        assigned = {t.id for n in tree.body if isinstance(n, ast.Assign)
                    for t in n.targets if isinstance(t, ast.Name)}
        self.assertIn("get_notice", functions)
        self.assertIn("NOTICE_KEY", assigned)

    def test_ui_has_no_get_notice_and_no_undefined_notice_key(self):
        tree = self._tree("utils/ui.py")
        functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        names_used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertNotIn("get_notice", functions)
        self.assertNotIn("NOTICE_KEY", names_used)

    def test_app_calls_the_auth_version(self):
        with open(os.path.join(h.TREE, "app.py"), encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("auth.get_notice()", source)
        self.assertNotIn("ui.get_notice", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
      
