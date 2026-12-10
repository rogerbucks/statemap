"""Faster reviews: test data is left out by default, and only findings that matter go to verifiers."""

import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import machine, model, run
from smlib import checks, shard, util
from smlib import model as model_mod
from smlib.util import StatemapError


def finding(fid, severity, status="candidate", found=None, category="workflow"):
    f = {"id": fid, "check": "dead-end-state", "category": category, "severity": severity, "status": status}
    if found:
        f["found_severity"] = found
    return f


class TestData(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="statemap-speed-"))
        self.repo = self.dir / "repo"
        for rel in ("app/main.py", "tests/test_main.py", "tests/fixtures/shop/api.py", "tests/__snapshots__/x.py",
                    "src/payments/fixtures/handler.py", "evals/testdata/bad.py", "fixtures_tool/real.py"):
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("def f():\n    return 1\n", encoding="utf-8")
        self.out = self.dir / "out"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def statuses(self):
        inv = util.read_json(self.out / "inventory.json")
        return {f["path"]: f.get("status") for f in inv["files"]}

    def test_test_data_folders_are_left_out_by_default_and_tests_themselves_are_kept(self):
        self.assertEqual(run(self.out, "init", str(self.repo)), 0)
        self.assertEqual(run(self.out, "inventory"), 0)
        st = self.statuses()
        for rel in ("tests/fixtures/shop/api.py", "tests/__snapshots__/x.py"):
            self.assertEqual(st[rel], "ignored", rel)
        self.assertEqual(util.read_json(self.out / "inventory.json")["test_data_skipped"], 2)
        # A folder merely named like one stays, and so does one outside any test root (the repo is untrusted).
        for rel in ("app/main.py", "tests/test_main.py", "fixtures_tool/real.py", "src/payments/fixtures/handler.py",
                    "evals/testdata/bad.py"):
            self.assertNotEqual(st[rel], "ignored", rel)
        reason = next(f["reason"] for f in util.read_json(self.out / "inventory.json")["files"] if f["path"] == "tests/fixtures/shop/api.py")
        self.assertIn("test_data", reason, "the reason says how to bring it back")

    def test_go_testdata_is_skipped_anywhere_below_a_go_mod(self):
        (self.repo / "go.mod").write_text("module x\n", encoding="utf-8")
        p = self.repo / "svc" / "testdata" / "sample.py"
        p.parent.mkdir(parents=True)
        p.write_text("x = 1\n", encoding="utf-8")
        self.assertEqual(run(self.out, "init", str(self.repo)), 0)
        self.assertEqual(run(self.out, "inventory"), 0)
        st = self.statuses()
        self.assertEqual(st["svc/testdata/sample.py"], "ignored")
        self.assertEqual(st["evals/testdata/bad.py"], "ignored")

    def test_an_upgraded_review_ignores_fragments_of_files_now_left_out(self):
        self.assertEqual(run(self.out, "init", str(self.repo)), 0)
        cfg = util.read_json(self.out / "config.json")
        cfg["test_data"] = "include"
        util.write_json(self.out / "config.json", cfg)
        self.assertEqual(run(self.out, "inventory"), 0)
        inv = {f["path"]: f for f in util.read_json(self.out / "inventory.json")["files"]}
        rel = "tests/fixtures/shop/api.py"
        frag = {"schema": "statemap.fragment/1", "file": rel, "sha256": inv[rel]["sha256"], "language": "python",
                "extractor": "test", "machines": [], "skipped": "test"}
        (self.out / "fragments").mkdir(exist_ok=True)
        path = self.out / "fragments" / util.fragment_name(rel)
        util.write_json(path, frag)
        cfg["test_data"] = "skip"  # the upgrade: the default now leaves it out
        util.write_json(self.out / "config.json", cfg)
        self.assertEqual(run(self.out, "inventory"), 0)
        self.assertTrue(path.exists(), "the fragment stays on disk, so reverting the setting reuses it")
        frags, problems = model_mod.load_fragments(self.out)
        self.assertNotIn(rel, [f["file"] for f in frags])
        self.assertEqual([p for p in problems if p["type"] == "fragment-stale"], [])

    def test_include_reviews_test_data_like_any_other_code(self):
        self.assertEqual(run(self.out, "init", str(self.repo)), 0)
        cfg = util.read_json(self.out / "config.json")
        cfg["test_data"] = "include"
        util.write_json(self.out / "config.json", cfg)
        self.assertEqual(run(self.out, "inventory"), 0)
        self.assertNotEqual(self.statuses()["tests/fixtures/shop/api.py"], "ignored")

    def test_a_bad_setting_is_refused_by_name(self):
        cfg = dict(util.DEFAULT_CONFIG, repo="/r", name="n", test_data="maybe", verify_min="urgent")
        errors = " ".join(util.config_errors(cfg))
        self.assertIn("test_data", errors)
        self.assertIn("verify_min", errors)

    def test_an_existing_review_without_the_setting_gets_the_default(self):
        self.assertEqual(run(self.out, "init", str(self.repo)), 0)
        cfg = util.read_json(self.out / "config.json")
        cfg.pop("test_data", None)
        cfg.pop("verify_min", None)
        util.write_json(self.out / "config.json", cfg)
        loaded = util.load_config(self.out)
        self.assertEqual((loaded["test_data"], loaded["verify_min"]), ("skip", "medium"))


class Verifying(unittest.TestCase):
    MODEL = {"findings": [finding("F-1", "critical"), finding("F-2", "high"), finding("F-3", "medium"),
                          finding("F-4", "low"), finding("F-5", "info"),
                          finding("F-6", "low", found="high"),  # a verifier lowered it: still checked
                          finding("F-7", "medium", status="confirmed")]}

    def ids(self, batches):
        return {f["id"] for b in batches for f in b}

    def test_only_medium_and_worse_go_to_verifiers_by_default(self):
        self.assertEqual(self.ids(shard.verify_batches(self.MODEL, verify_min="medium")), {"F-1", "F-2", "F-3", "F-6"})
        self.assertEqual(shard.unchecked_below(self.MODEL, "medium"), 2)

    def test_info_checks_everything_as_before(self):
        self.assertEqual(self.ids(shard.verify_batches(self.MODEL, verify_min="info")), {"F-1", "F-2", "F-3", "F-4", "F-5", "F-6"})
        self.assertEqual(self.ids(shard.verify_batches(self.MODEL)), {"F-1", "F-2", "F-3", "F-4", "F-5", "F-6"})
        self.assertEqual(shard.unchecked_below(self.MODEL, "info"), 0)

    def test_second_opinions_are_unchanged(self):
        crit = {"findings": [finding("F-1", "critical"), finding("F-2", "low", category="security")]}
        self.assertEqual(self.ids(shard.verify_batches(crit, second=True, verify_min="critical")), {"F-1"})

    def test_a_brief_for_a_batch_past_the_end_says_there_is_nothing_left(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-speed-"))
        try:
            model = {"findings": [finding("F-4", "low")], "machines": []}
            with self.assertRaises(StatemapError):
                shard._check_batch(1, shard.verify_batches(model, verify_min="medium"))
        finally:
            shutil.rmtree(out, ignore_errors=True)


class SeverityAndGaps(unittest.TestCase):
    def one(self, **extra):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b"], [{"from": "a", "event": "go", "to": "b"}])
        mdl = model(m, file_hashes={"x.py": "new"}, **extra)
        checks.analyse(mdl)
        dead = next(f for f in mdl["findings"] if f["check"] == "dead-end-state")
        return mdl, dead

    def test_a_raised_severity_survives_a_code_change_and_is_checked_again(self):
        mdl, dead = self.one()
        dead.update(status="confirmed", severity="critical", found_severity="low", verdict_severity="critical",
                    verdict_hashes={"x.py": "old"})  # the file has changed since the verdict
        checks.analyse(mdl, verify_min="critical")
        again = next(f for f in mdl["findings"] if f["id"] == dead["id"])
        self.assertEqual(again["status"], "candidate")
        self.assertEqual(again["found_severity"], "critical", "the verifier's raised severity is kept")
        self.assertEqual(again["previous_verdict"]["status"], "confirmed")
        self.assertTrue(shard.worth_verifying(again, "critical"))
        low = dict(again, severity="low", found_severity="low")
        self.assertTrue(shard.worth_verifying(low, "critical"), "a previous confirmed verdict always goes back to verifiers")

    def test_a_rejected_low_finding_is_not_sent_again(self):
        f = dict(finding("F-1", "low"), previous_verdict={"status": "rejected"})
        self.assertFalse(shard.worth_verifying(f, "medium"))

    def test_an_unverified_low_candidate_does_not_close_a_gap(self):
        low = dict(finding("F-1", "low"), evidence=[{"file": "a.py", "line": 12}])
        gap = {"id": "G-1", "status": "open", "evidence": [{"file": "a.py", "line": 10}]}
        mdl = {"findings": [low], "gaps": [gap]}
        checks.match_gaps(mdl, "medium")
        self.assertEqual(gap["status"], "open")
        low["status"] = "confirmed"
        checks.match_gaps(mdl, "medium")
        self.assertEqual((gap["status"], gap["covered_by"]), ("covered", "F-1"))
        low["status"] = "candidate"
        checks.match_gaps(mdl, "info")  # it would be verified under info, so it covers the gap
        self.assertEqual(gap["status"], "covered")

    def test_a_finding_that_moved_on_still_covers_its_gap(self):
        for st in ("fixed", "resolved", "reopened", "needs_decision"):
            hi = dict(finding("F-1", "high"), status=st, evidence=[{"file": "a.py", "line": 10}])
            gap = {"id": "G-1", "status": "open", "evidence": [{"file": "a.py", "line": 12}]}
            checks.match_gaps({"findings": [hi], "gaps": [gap]}, "medium")
            self.assertEqual(gap["status"], "covered", st)
        rej = dict(finding("F-1", "high"), status="rejected", evidence=[{"file": "a.py", "line": 10}])
        gap = {"id": "G-1", "status": "open", "evidence": [{"file": "a.py", "line": 12}]}
        checks.match_gaps({"findings": [rej], "gaps": [gap]}, "medium")
        self.assertEqual(gap["status"], "open")


if __name__ == "__main__":
    unittest.main()
