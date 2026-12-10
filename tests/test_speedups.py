"""Faster reviews: test data is left out by default, and only findings that matter go to verifiers."""

import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import run
from smlib import shard, util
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
        for rel in ("app/main.py", "tests/test_main.py", "tests/fixtures/shop/api.py", "evals/testdata/bad.py",
                    "pkg/__snapshots__/x.py", "fixtures_tool/real.py"):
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
        for rel in ("tests/fixtures/shop/api.py", "evals/testdata/bad.py", "pkg/__snapshots__/x.py"):
            self.assertEqual(st[rel], "ignored", rel)
        for rel in ("app/main.py", "tests/test_main.py", "fixtures_tool/real.py"):  # a folder merely named like one stays
            self.assertNotEqual(st[rel], "ignored", rel)
        reason = next(f["reason"] for f in util.read_json(self.out / "inventory.json")["files"] if f["path"] == "tests/fixtures/shop/api.py")
        self.assertIn("test_data", reason, "the reason says how to bring it back")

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


if __name__ == "__main__":
    unittest.main()
