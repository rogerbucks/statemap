"""Regression tests for the leftovers of the second live run."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import gold_out, machine, model, run
from smlib import checks, delta, inventory, shard, util
from smlib.checks import analyse, run_checks
from smlib.util import StatemapError


def ids(findings, check):
    return [f for f in findings if f["check"] == check]


def read(p):
    return json.loads(Path(p).read_text())


def write(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


def dead_end_model():
    return model(machine("m", [{"id": "a", "kind": "initial"}, "b"], [{"from": "a", "event": "go", "to": "b"}]))


class Lifecycle(unittest.TestCase):
    def test_an_uncertain_finding_that_goes_away_is_removed_and_returns_as_a_candidate(self):
        mdl = dead_end_model()
        analyse(mdl)
        ids(mdl["findings"], "dead-end-state")[0]["status"] = "uncertain"
        mdl["machines"][0]["states"][1]["kind"] = "terminal"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state"), [])  # never confirmed, so not "resolved"
        mdl["machines"][0]["states"][1]["kind"] = "normal"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "candidate")

    def test_a_resolved_finding_stays_and_reopens_when_it_comes_back(self):
        mdl = dead_end_model()
        analyse(mdl)
        ids(mdl["findings"], "dead-end-state")[0]["status"] = "confirmed"
        mdl["machines"][0]["states"][1]["kind"] = "terminal"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "resolved")
        analyse(mdl)  # a second run does not drop it
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "resolved")
        mdl["machines"][0]["states"][1]["kind"] = "normal"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "reopened")

    def test_reopened_and_needs_decision_go_back_to_candidate_when_the_code_changes(self):
        for status in ("reopened", "needs_decision"):
            mdl = dead_end_model()
            mdl["file_hashes"] = {"a.py": "old"}
            analyse(mdl)
            f = ids(mdl["findings"], "dead-end-state")[0]
            f.update(status=status, verdict_hashes={"a.py": "old"}, verdict_reason="r")
            mdl["file_hashes"] = {"a.py": "new"}
            analyse(mdl)
            f = ids(mdl["findings"], "dead-end-state")[0]
            self.assertEqual(f["status"], "candidate", status)
            self.assertEqual(f["previous_verdict"]["status"], status)

    def test_a_finding_reopened_by_a_rerun_re_verifies_when_its_code_changes_and_keeps_its_fix_count(self):
        mdl = dead_end_model()
        mdl["file_hashes"] = {"a.py": "v1"}
        analyse(mdl)
        f = ids(mdl["findings"], "dead-end-state")[0]
        f.update(status="fixed", verdict_hashes={"a.py": "v1"}, fix_rejections=2, fix_rounds=3)
        mdl["file_hashes"] = {"a.py": "v2"}  # the fix edited the file, the defect is still there
        analyse(mdl)
        f = ids(mdl["findings"], "dead-end-state")[0]
        self.assertEqual((f["status"], f["verdict_hashes"]), ("reopened", {"a.py": "v2"}))
        mdl["file_hashes"] = {"a.py": "v3"}
        analyse(mdl)
        f = ids(mdl["findings"], "dead-end-state")[0]
        self.assertEqual((f["status"], f["fix_rejections"], f["fix_rounds"]), ("candidate", 2, 3))  # the cap is not wiped

    def test_a_raised_severity_still_gets_the_second_opinion(self):
        f = {"severity": "critical", "found_severity": "medium", "category": "security"}
        self.assertTrue(shard.needs_second_opinion(f))

    def test_a_never_confirmed_finding_is_never_handed_to_a_fixer(self):
        mdl = dead_end_model()
        analyse(mdl)
        ids(mdl["findings"], "dead-end-state")[0]["status"] = "uncertain"
        mdl["machines"][0]["states"][1]["kind"] = "terminal"
        analyse(mdl)
        mdl["machines"][0]["states"][1]["kind"] = "normal"
        analyse(mdl)
        self.assertEqual(shard.fix_batches(mdl), [])

    def test_an_unknown_severity_sorts_last_instead_of_raising(self):
        self.assertEqual(util.sev_rank("bogus"), len(util.SEVERITY_ORDER))
        self.assertEqual(util.sev_rank(None), len(util.SEVERITY_ORDER))
        f = [{"severity": "bogus", "id": "F-1", "category": "x", "check": "c"},
             {"severity": "high", "id": "F-2", "category": "x", "check": "c", "evidence": [{"file": "a", "line": 1}]}]
        batches = shard.fix_batches({"findings": [dict(x, status="confirmed") for x in f]})
        self.assertEqual(batches[0][0]["id"], "F-2")


class FixAndVerdictRecords(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()
        self.fid = next(f for f in read(self.out / "shop.statemap.json")["findings"] if f["check"] == "auth-bypass-path")["id"]
        write(self.out / "verdicts" / f"{self.fid}.json", {
            "schema": "statemap.verdict/1", "finding": self.fid, "verdict": "confirmed", "reason": "because", "severity": "high",
            "evidence": [{"file": "shop/api/routes.py", "line": 24}], "verifier": "test"})
        assert run(self.out, "verdicts") == 0

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def get(self):
        return next(x for x in read(self.out / "shop.statemap.json")["findings"] if x["id"] == self.fid)

    def fix(self, **kw):
        write(self.out / "fixes" / f"{self.fid}.json", dict({
            "schema": "statemap.fix/1", "finding": self.fid, "status": "fixed", "summary": "x",
            "files_changed": ["shop/api/routes.py"]}, **kw))

    def test_a_fix_record_whose_archive_failed_is_not_applied_twice(self):
        self.fix()
        self.assertEqual(run(self.out, "fixes"), 0)
        self.assertEqual(self.get()["fix_rounds"], 1)
        # Put the record back as if the move into applied/ had failed.
        applied = next((self.out / "fixes" / "applied").glob("*.json"))
        os.replace(applied, self.out / "fixes" / applied.name)
        # Reset the review the way the double application would have.
        self.assertEqual(run(self.out, "fixes"), 0)
        self.assertEqual(self.get()["fix_rounds"], 1)  # skipped, and archived again
        self.assertFalse((self.out / "fixes" / f"{self.fid}.json").exists())

    def test_a_build_between_runs_keeps_the_applied_record_list(self):
        self.fix()
        self.assertEqual(run(self.out, "fixes"), 0)
        applied = next((self.out / "fixes" / "applied").glob("*.json"))
        os.replace(applied, self.out / "fixes" / applied.name)
        self.assertEqual(run(self.out, "build"), 0)
        self.assertEqual(run(self.out, "analyse"), 0)
        self.assertEqual(run(self.out, "fixes"), 0)
        self.assertEqual(self.get()["fix_rounds"], 1)

    def test_a_new_identical_record_is_a_new_fix(self):
        self.fix()
        run(self.out, "fixes")
        self.fix()
        os.utime(self.out / "fixes" / f"{self.fid}.json", ns=(1, 1))
        self.assertEqual(run(self.out, "fixes"), 0)
        self.assertEqual(self.get()["fix_rounds"], 2)  # a fresh file is a fresh fix, even with the same content

    def test_a_fixer_who_needs_a_decision_stops_the_finding_there(self):
        self.fix(status="needs_decision", decision_needed="which behaviour is wanted?", files_changed=[])
        self.assertEqual(run(self.out, "fixes"), 0)
        self.assertEqual(self.get()["status"], "needs_decision")
        self.assertEqual(run(self.out, "brief", "fix", "1", "--workdir", "/tmp/elsewhere-wt"), 2)  # nothing left to brief

    def test_a_lowered_severity_does_not_skip_the_second_opinion(self):
        crit = next(f for f in read(self.out / "shop.statemap.json")["findings"] if f["severity"] == "critical")
        self.assertTrue(shard.needs_second_opinion(crit))
        lowered = dict(crit, severity="low", found_severity="critical")
        self.assertTrue(shard.needs_second_opinion(lowered))
        self.assertTrue(self.get().get("found_severity") in ("critical", None))


class WorkdirInsideTheRepo(unittest.TestCase):
    def test_a_path_inside_or_around_the_repo_is_refused(self):
        repo = Path(tempfile.mkdtemp(prefix="statemap-repo-")).resolve()
        (repo / "sub").mkdir()
        cfg = {"repo": str(repo)}
        try:
            for wd in (repo, repo / "sub", repo.parent):
                with self.assertRaises(StatemapError, msg=str(wd)):
                    shard._workdir(str(wd), cfg, "fix")
            other = Path(tempfile.mkdtemp(prefix="statemap-wd-")).resolve()
            self.assertEqual(shard._workdir(str(other), cfg, "fix"), str(other))
            shutil.rmtree(other)
        finally:
            shutil.rmtree(repo, ignore_errors=True)


class LockAndSnapshots(unittest.TestCase):
    def test_the_lock_is_exclusive_and_a_dead_holders_lock_is_taken_over(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-lock-"))
        try:
            with util.out_lock(out):
                self.assertTrue((out / util.LOCK_NAME).exists())
                with self.assertRaises(StatemapError):
                    with util.out_lock(out, wait=0.3):
                        pass
            self.assertFalse((out / util.LOCK_NAME).exists())
            (out / util.LOCK_NAME).write_text("99999999")  # no such process
            with util.out_lock(out, wait=0.3):
                pass
            (out / util.LOCK_NAME).write_text(str(os.getpid()))  # a live holder is never taken from, however old
            os.utime(out / util.LOCK_NAME, (1, 1))
            with self.assertRaises(StatemapError):
                with util.out_lock(out, wait=0.3):
                    pass
            (out / util.LOCK_NAME).unlink()
            (out / util.LOCK_NAME).write_text("")  # a writer that died before filling it in
            os.utime(out / util.LOCK_NAME, (1, 1))
            with util.out_lock(out, wait=0.3):
                pass
            self.assertFalse((out / util.LOCK_NAME).exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_a_takeover_never_removes_a_live_lock_that_replaced_the_stale_one(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-lock-"))
        lock = out / util.LOCK_NAME
        try:
            lock.write_text("99999999")
            stale = util._stale_owner(lock)  # contender A judges the lock stale ...
            self.assertEqual(stale, "99999999")
            lock.unlink()  # ... contender B takes it over and writes its own live lock ...
            lock.write_text(str(os.getpid()))
            util._take_over(lock, stale, "A")  # ... then A acts on its old judgement
            self.assertEqual(lock.read_text(), str(os.getpid()))
            self.assertEqual([p.name for p in out.iterdir()], [util.LOCK_NAME])  # nothing left behind
            lock.write_text("99999999")  # a lock still stale is removed
            util._take_over(lock, "99999999", "A")
            self.assertFalse(lock.exists())
            lock.write_text("")  # a fresh, still-empty lock is a run about to fill it in: not stale
            util._take_over(lock, "", "A")
            self.assertTrue(lock.exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_release_only_removes_a_lock_that_still_holds_our_token(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-lock-"))
        lock = out / util.LOCK_NAME
        try:
            lock.write_text("someone-else")
            util._release(lock, str(os.getpid()))
            self.assertEqual(lock.read_text(), "someone-else")
            util._release(lock, "someone-else")
            self.assertFalse(lock.exists())
            self.assertEqual(list(out.iterdir()), [])
            with util.out_lock(out):
                lock.write_text("intruder")  # replaced while we ran: our release leaves it alone
            self.assertEqual(lock.read_text(), "intruder")
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_two_snapshots_in_one_second_get_two_names(self):
        out = gold_out()
        try:
            cfg = util.load_config(out)
            m = read(out / "shop.statemap.json")
            a, b = delta.save_snapshot(m, out, cfg), delta.save_snapshot(m, out, cfg)
            self.assertNotEqual(a, b)
            self.assertTrue(a.exists() and b.exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_write_json_failing_before_the_temp_file_is_a_statemap_error(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-wj-"))
        try:
            (out / "blocked").write_text("a file where a folder is needed")
            with self.assertRaises(StatemapError):
                util.write_json(out / "blocked" / "x.json", {})
        finally:
            shutil.rmtree(out, ignore_errors=True)


class Robustness(unittest.TestCase):
    def test_a_check_and_the_report_survive_an_unknown_severity(self):
        mdl = dead_end_model()
        analyse(mdl)
        f = ids(mdl["findings"], "dead-end-state")[0]
        f["severity"] = "bogus"
        self.assertTrue(run_checks(mdl))  # no ValueError
        out = gold_out()
        try:
            m = read(out / "shop.statemap.json")
            m["findings"][0]["severity"] = "bogus"
            write(out / "shop.statemap.json", m)
            self.assertEqual(run(out, "render"), 0)
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_a_simplify_record_with_a_non_string_component_does_not_crash(self):
        from smlib import simplify
        out = Path(tempfile.mkdtemp(prefix="statemap-simp-"))
        try:
            write(out / "simplify" / "x.json", {"schema": "statemap.simplify/1", "component": ["a"], "proposals": []})
            props, unusable = simplify.load_proposals(out)
            self.assertEqual(props, [])
            self.assertTrue(all(isinstance(c, str) for c in unusable))
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_file_hash_survives_an_unreadable_file(self):
        from smlib import simplify
        repo = Path(tempfile.mkdtemp(prefix="statemap-fh-"))
        try:
            (repo / "a.py").write_text("x")
            (repo / "a.py").chmod(0)
            if os.getuid() != 0:
                self.assertIsNone(simplify.file_hash({"repo": str(repo), "file_hashes": {}}, "a.py"))
        finally:
            (repo / "a.py").chmod(0o644)
            shutil.rmtree(repo, ignore_errors=True)

    def test_unreadable_inventory_and_shards_are_statemap_errors(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-inv-"))
        try:
            (out / "inventory.json").write_text("{not json")
            (out / "shards.json").write_text("{not json")
            with self.assertRaises(StatemapError):
                shard.wave_shards(out, "W1")
            with self.assertRaises(StatemapError):
                shard._read_inventory(out)
            (out / "shards.json").write_text('{"shards": [], "waves": []}')
            with self.assertRaises(StatemapError):
                shard.wave_shards(out, "Wx")
            with self.assertRaises(StatemapError):
                shard.wave_shards(out, "W3")
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_a_corrupt_previous_model_is_kept_and_warned_about(self):
        out = gold_out()
        try:
            (out / "shop.statemap.json").write_text("{broken")
            self.assertEqual(run(out, "build"), 0)
            self.assertTrue((out / "shop.statemap.json.corrupt").exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_brief_mission_refuses_a_bad_kind_before_writing_anything(self):
        out = gold_out()
        try:
            cfg = util.load_config(out)
            with self.assertRaises(StatemapError):
                shard.brief_mission(out, cfg, "nonsense")
            self.assertFalse((out / "mission-digest.md").exists())
            with self.assertRaises(StatemapError):
                shard.brief_mission(out, cfg, "bind")
            self.assertFalse((out / "mission-digest.md").exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_an_empty_evidence_list_does_not_crash_gaps_or_proposals(self):
        from smlib import cli
        model_ = {"gaps": []}
        self.assertEqual(cli._add_gaps(model_, {"finding": "F-1", "missed": [{"summary": "s", "evidence": []}]}), 0)


class BoundedSearches(unittest.TestCase):
    def chain(self, n):
        states = [{"id": "s0", "kind": "initial"}] + [f"s{i}" for i in range(1, n)]
        trans = [{"from": f"s{i}", "event": "e", "to": f"s{i + 1}", "id": f"t{i}"} for i in range(n - 1)]
        return machine("m", states, trans)

    def test_a_cut_short_search_says_so(self):
        mdl = model(self.chain(12))
        index, succ = checks._successors(mdl)
        goal = lambda m, t: t["id"] == "t10"  # noqa: E731
        path = checks._bfs_path(mdl, ("m", "t0"), succ, index, lambda t: True, goal, limit=4)
        self.assertIsNone(path)
        self.assertTrue(any("path search" in w for w in mdl["search_cut_short"]))
        mdl2 = model(self.chain(12))
        index, succ = checks._successors(mdl2)
        self.assertIsNotNone(checks._bfs_path(mdl2, ("m", "t0"), succ, index, lambda t: True, goal, limit=500))
        self.assertNotIn("search_cut_short", mdl2)

    def test_run_checks_resets_the_note(self):
        mdl = model(self.chain(3))
        mdl["search_cut_short"] = ["stale note"]
        run_checks(mdl)
        self.assertEqual(mdl["search_cut_short"], [])


class Inventory(unittest.TestCase):
    def git(self, repo, *a):
        subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)

    def test_since_does_not_list_deleted_paths_and_tells_a_bad_ref_from_git_failing(self):
        repo = Path(tempfile.mkdtemp(prefix="statemap-git-"))
        try:
            self.git(repo, "init", "-q")
            self.git(repo, "config", "user.email", "t@example.invalid")
            self.git(repo, "config", "user.name", "t")
            (repo / "a.py").write_text("x = 1\n")
            (repo / "b.py").write_text("y = 1\n")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-q", "-m", "one")
            (repo / "b.py").unlink()
            (repo / "a.py").write_text("x = 2\n")
            sha, changed = inventory.changed_since(repo, "HEAD")
            self.assertEqual(changed, ["a.py"])
            with self.assertRaises(StatemapError) as cm:
                inventory.changed_since(repo, "no-such-ref")
            self.assertIn("does not know the ref", str(cm.exception))
        finally:
            shutil.rmtree(repo, ignore_errors=True)


class Markings(unittest.TestCase):
    def test_a_state_marked_terminal_is_not_a_dead_end_or_a_loop_with_no_exit(self):
        m2 = machine("m", [{"id": "a", "kind": "initial"}, "held"], [{"from": "a", "event": "go", "to": "held"}])
        self.assertEqual(len(ids(run_checks(model(m2)), "dead-end-state")), 1)
        m3 = machine("m", [{"id": "a", "kind": "initial"}, {"id": "held", "kind": "terminal"}],
                     [{"from": "a", "event": "go", "to": "held"}])
        f = run_checks(model(m3))
        self.assertEqual(ids(f, "dead-end-state"), [])
        self.assertEqual(ids(f, "cannot-finish"), [])


if __name__ == "__main__":
    unittest.main()
