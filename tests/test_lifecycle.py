"""The finding lifecycle: one table in checks.py, the three-round fix cap, and the --workdir refusal."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import FIXTURE, ROOT, gold_out, run  # noqa: F401  (helpers puts smlib on the path)
from smlib import checks, mission, render
from smlib.util import StatemapError

SKILL = ROOT / "skill" / "statemap"


def read(p):
    return json.loads(Path(p).read_text())


def write(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


class TheTable(unittest.TestCase):
    def test_every_move_goes_to_a_known_status_and_every_row_has_the_flags(self):
        flags = {"real", "open", "shown", "locked", "fixable", "reviewable", "done", "moves"}
        for name, row in checks.LIFECYCLE.items():
            self.assertEqual(set(row), flags, name)
            self.assertTrue(set(row["moves"]) <= set(checks.LIFECYCLE), name)

    def test_the_other_modules_read_the_table(self):
        self.assertEqual(set(mission.OPEN), set(checks.statuses("open")))
        self.assertEqual(render.OPEN, set(checks.statuses("shown")))
        self.assertIn("needs_decision", mission.OPEN)
        self.assertNotIn("fixed", mission.OPEN)  # a fixed finding is not a defect to chase until a re-run says it is back

    def test_the_style_file_and_both_docs_name_every_status(self):
        style = read(SKILL / "style" / "statemap.style.json")
        self.assertEqual(set(style["status"]), set(checks.LIFECYCLE))
        for doc in ("SKILL.md", "references/checks.md"):
            text = (SKILL / doc).read_text()
            for name in checks.LIFECYCLE:
                self.assertTrue(f"`{name}`" in text, f"{doc} does not list `{name}`")

    def test_an_illegal_move_is_refused_with_where_it_may_go(self):
        f = {"id": "F-1", "status": "candidate"}
        with self.assertRaises(StatemapError) as cm:
            checks.move(f, "fixed")
        self.assertIn("cannot move from candidate to fixed", str(cm.exception))
        self.assertIn("confirmed", str(cm.exception))
        self.assertEqual(f["status"], "candidate")
        with self.assertRaises(StatemapError):
            checks.move({"id": "F-2", "status": "resolved"}, "confirmed")
        with self.assertRaises(StatemapError):
            checks.move({"id": "F-3", "status": "confirmed"}, "nonsense")
        self.assertEqual(checks.move({"id": "F-4"}, "confirmed")["status"], "confirmed")  # no status means candidate


class FixLoop(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()
        self.fid = next(f for f in read(self.out / "shop.statemap.json")["findings"] if f["check"] == "auth-bypass-path")["id"]
        write(self.out / "verdicts" / f"{self.fid}.json", {
            "schema": "statemap.verdict/1", "finding": self.fid, "verdict": "confirmed", "reason": "because",
            "evidence": [{"file": "shop/api/routes.py", "line": 24}], "verifier": "test"})
        assert run(self.out, "verdicts") == 0

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def get(self):
        return next(x for x in read(self.out / "shop.statemap.json")["findings"] if x["id"] == self.fid)

    def round(self, verdict="rejected"):
        write(self.out / "fixes" / f"{self.fid}.json", {
            "schema": "statemap.fix/1", "finding": self.fid, "status": "fixed", "summary": "x", "files_changed": ["shop/api/routes.py"]})
        self.assertEqual(run(self.out, "fixes"), 0)
        write(self.out / "reviews" / f"{self.fid}.json", {
            "schema": "statemap.review/1", "finding": self.fid, "verdict": verdict, "fixes_defect": verdict == "accepted",
            "reason": "still bypassable", "fragility": []})
        self.assertEqual(run(self.out, "reviews"), 0)

    def test_the_third_rejection_needs_a_decision_and_stops_the_briefs(self):
        self.round()
        self.assertEqual((self.get()["status"], self.get()["fix_rejections"]), ("confirmed", 1))
        self.round()
        self.assertEqual(self.get()["status"], "confirmed")
        self.assertEqual(run(self.out, "brief", "fix", "1", "--workdir", "/tmp/wt"), 0)  # rounds 1 and 2 still brief
        self.round()
        f = self.get()
        self.assertEqual((f["status"], f["fix_rejections"], f["fix_rounds"]), ("needs_decision", 3, 3))
        self.assertEqual(run(self.out, "brief", "fix", "1", "--workdir", "/tmp/wt"), 2)  # nothing left to brief
        self.assertEqual(run(self.out, "brief", "review", "1", "--workdir", "/tmp/wt"), 2)

    def test_plan_tasks_and_report_show_it(self):
        for _ in range(3):
            self.round()
        import contextlib
        import io

        from smlib import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["--out", str(self.out), "plan"])
        self.assertIn("needs a decision from a person", buf.getvalue())
        self.assertIn(self.fid, buf.getvalue())
        self.assertEqual(run(self.out, "tasks"), 0)
        tasks = next(self.out.glob("*.tasks.md")).read_text()
        self.assertIn("Needs a decision from a person", tasks)
        self.assertIn("rejected 3 times", tasks)
        self.assertEqual(run(self.out, "render"), 0)
        html = next(self.out.glob("*.report.html")).read_text()
        self.assertIn("A person must decide", html)

    def test_it_survives_a_rerun_and_locks_out_verdicts_and_fixes(self):
        for _ in range(3):
            self.round()
        self.assertEqual(run(self.out, "analyse"), 0)
        self.assertEqual(self.get()["status"], "needs_decision")
        self.assertEqual(self.get()["fix_rejections"], 3)
        write(self.out / "verdicts" / f"{self.fid}.json", {
            "schema": "statemap.verdict/1", "finding": self.fid, "verdict": "rejected", "reason": "x",
            "evidence": [{"file": "shop/api/routes.py", "line": 24}], "verifier": "test"})
        run(self.out, "verdicts")
        self.assertEqual(self.get()["status"], "needs_decision")
        write(self.out / "fixes" / f"{self.fid}.json", {
            "schema": "statemap.fix/1", "finding": self.fid, "status": "fixed", "summary": "x", "files_changed": ["a.py"]})
        self.assertEqual(run(self.out, "fixes"), 1)  # a fourth round is not applied either

    def test_a_person_can_allow_one_more_round(self):
        for _ in range(3):
            self.round()
        self.assertEqual(run(self.out, "retry", self.fid), 0)
        self.assertEqual(self.get()["status"], "confirmed")
        self.assertEqual(run(self.out, "retry", self.fid), 2)  # no longer waiting for a decision
        self.round()  # the fourth rejection hits the raised cap
        self.assertEqual(self.get()["status"], "needs_decision")
        self.assertEqual(run(self.out, "retry", "F-nope"), 2)

    def test_accepted_reviews_do_not_count_against_the_cap(self):
        self.round("accepted")
        self.assertEqual(self.get()["status"], "fixed")
        self.assertEqual(self.get().get("fix_rejections", 0), 0)

    def test_a_gap_cannot_be_reopened_unless_dismissed(self):
        m = read(self.out / "shop.statemap.json")
        m["gaps"] = [{"id": "G-1", "status": "open", "summary": "s", "evidence": [{"file": "a.py", "line": 1}]}]
        write(self.out / "shop.statemap.json", m)
        self.assertEqual(run(self.out, "gap", "reopen", "G-1"), 2)
        self.assertEqual(run(self.out, "gap", "dismiss", "G-1", "--reason", "not real"), 0)
        self.assertEqual(run(self.out, "gap", "dismiss", "G-1", "--reason", "again"), 2)
        self.assertEqual(run(self.out, "gap", "reopen", "G-1"), 0)

    def test_render_does_not_crash_on_a_status_it_does_not_know(self):
        m = read(self.out / "shop.statemap.json")
        m["findings"][0]["status"] = "from_the_future"
        write(self.out / "shop.statemap.json", m)
        self.assertEqual(run(self.out, "render"), 0)
        self.assertIn("From the future", next(self.out.glob("*.report.html")).read_text())


class WorkdirNotTheReviewedRepo(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()
        self.repo = Path(read(self.out / "config.json")["repo"]) if (self.out / "config.json").exists() else FIXTURE / "repo"
        fid = next(f for f in read(self.out / "shop.statemap.json")["findings"] if f["check"] == "auth-bypass-path")["id"]
        write(self.out / "verdicts" / f"{fid}.json", {
            "schema": "statemap.verdict/1", "finding": fid, "verdict": "confirmed", "reason": "r",
            "evidence": [{"file": "shop/api/routes.py", "line": 24}], "verifier": "test"})
        run(self.out, "verdicts")
        write(self.out / "fixes" / f"{fid}.json", {
            "schema": "statemap.fix/1", "finding": fid, "status": "partial", "summary": "x", "files_changed": ["shop/api/routes.py"]})
        run(self.out, "fixes")
        self.tmp = Path(tempfile.mkdtemp(prefix="statemap-wd-"))

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_both_briefs_refuse_the_repo_itself_by_any_spelling(self):
        link = self.tmp / "alias"
        os.symlink(self.repo, link)
        spellings = [str(self.repo), str(self.repo) + "/", str(link), str(self.repo / "shop" / "..")]
        for kind in ("fix", "review"):
            for wd in spellings:
                self.assertEqual(run(self.out, "brief", kind, "1", "--workdir", wd), 2, (kind, wd))
                self.assertFalse((self.out / "briefs" / f"{kind}-01.md").exists())

    def test_another_path_is_fine_even_inside_a_git_worktree_layout(self):
        wt = self.tmp / "worktree"
        wt.mkdir()
        for kind in ("fix", "review"):
            self.assertEqual(run(self.out, "brief", kind, "1", "--workdir", str(wt)), 0, kind)
        self.assertIn(str(wt.resolve()), (self.out / "briefs" / "fix-01.md").read_text())


if __name__ == "__main__":
    unittest.main()
