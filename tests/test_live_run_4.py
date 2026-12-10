"""Regression tests for the statemap defects that the fourth live run's verifiers reported."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
from smlib import opportunities, shard, util
from smlib.util import StatemapError


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="statemap-run4-"))
        self.addCleanup(shutil.rmtree, self.dir, True)


class InitIntoANewFolder(Tmp):
    def test_init_makes_the_folder_first_so_it_runs_under_the_lock(self):
        # Two first `init`s into one new folder used to skip the lock (no folder yet) and race.
        out = self.dir / "new" / "out"
        seen = []
        real = util.out_lock

        def spy(path, *a, **k):
            seen.append(path.is_dir())
            return real(path, *a, **k)

        with mock.patch("smlib.cli.out_lock", spy):
            self.assertEqual(helpers.run(out, "init", str(helpers.FIXTURE / "repo"), "--name", "shop"), 0)
        self.assertEqual(seen, [True])
        self.assertTrue((out / util.LOCK_NAME).exists())

    def test_other_commands_do_not_make_a_mistyped_folder(self):
        out = self.dir / "typo"
        self.assertNotEqual(helpers.run(out, "status"), 0)
        self.assertFalse(out.exists())

    def test_force_on_a_broken_config_is_a_plain_message_not_a_traceback(self):
        out = self.dir / "out"
        out.mkdir()
        (out / "config.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(helpers.run(out, "init", str(helpers.FIXTURE / "repo"), "--force"), 2)
        (out / "config.json").write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(helpers.run(out, "init", str(helpers.FIXTURE / "repo"), "--force"), 2)

    def test_force_on_a_config_with_a_missing_or_broken_name_falls_back_to_the_repo_name(self):
        out = self.dir / "out"
        out.mkdir()
        for body in ('{"repo": "x"}', '{"name": null}', '{"name": 5}', '{"name": "  "}'):
            (out / "config.json").write_text(body, encoding="utf-8")
            self.assertEqual(helpers.run(out, "init", str(helpers.FIXTURE / "repo"), "--force"), 0, body)
            self.assertEqual(util.read_json(out / "config.json")["name"], "repo", body)

    def test_init_with_a_bad_repo_leaves_no_empty_folder(self):
        out = self.dir / "new"
        self.assertEqual(helpers.run(out, "init", str(self.dir / "nope")), 2)
        self.assertFalse(out.exists())


class WholeFileWrites(Tmp):
    def test_a_failed_write_leaves_the_old_file_whole(self):
        path = self.dir / "report.html"
        path.write_text("old report", encoding="utf-8")
        with mock.patch("smlib.util.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(StatemapError):
                util.write_text(path, "new report")
        self.assertEqual(path.read_text(encoding="utf-8"), "old report")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["report.html"])  # no temp file left behind

    def test_a_report_keeps_the_readable_mode_and_records_stay_owner_only(self):
        report, record = self.dir / "r.html", self.dir / "m.json"
        util.write_text(report, "x")
        self.assertEqual(report.stat().st_mode & 0o777, util._umask_mode())
        report.chmod(0o640)
        util.write_text(report, "y")
        self.assertEqual(report.stat().st_mode & 0o777, 0o640)  # a replaced file keeps its mode
        util.write_json(record, {})
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)

    def test_the_report_digest_brief_and_tasks_writers_use_it(self):
        # A tripwire: these modules write whole files only through util.write_text.
        src = Path(util.__file__).parent
        for name in ("render.py", "shard.py", "cli.py", "planning.py"):
            self.assertNotIn(".write_text(", (src / name).read_text(encoding="utf-8"), name)


class Promotions(Tmp):
    def test_an_unreadable_promotions_file_is_refused_not_overwritten(self):
        (self.dir / opportunities.PROMOTED_FILE).write_text("{broken", encoding="utf-8")
        with mock.patch.object(opportunities, "load", return_value=([{"id": "o1", "kind": "k"}], [])):
            with self.assertRaises(StatemapError):
                opportunities.promote(self.dir, "o1")
        self.assertEqual((self.dir / opportunities.PROMOTED_FILE).read_text(encoding="utf-8"), "{broken")

    def test_a_promotions_file_without_its_list_is_refused_too(self):
        (self.dir / opportunities.PROMOTED_FILE).write_text('{"other": 1}', encoding="utf-8")
        with self.assertRaises(StatemapError):
            opportunities.promoted(self.dir, strict=True)

    def test_reading_for_the_report_still_only_warns(self):
        (self.dir / opportunities.PROMOTED_FILE).write_text('{"promoted": "nope"}', encoding="utf-8")
        self.assertEqual(opportunities.promoted(self.dir), [])


class CutSummaries(Tmp):
    def test_a_cut_summary_says_where_the_whole_of_it_is(self):
        long = "machine x\n" * (shard.FENCE_CAP // 10 + 50)
        with mock.patch.object(shard, "component_summary", return_value=long):
            block = shard.summary_block(self.dir, {}, "skill")
        full = self.dir / "briefs" / "summary-skill.txt"
        self.assertEqual(full.read_text(encoding="utf-8"), long)
        self.assertIn(str(full), block)
        self.assertIn("cut at", block)

    def test_a_summary_that_only_grows_past_the_cap_when_fenced_still_points_to_the_whole(self):
        crafted = "~~~" * (shard.FENCE_CAP // 3 - 10)  # under the cap raw, over it once fenced
        with mock.patch.object(shard, "component_summary", return_value=crafted):
            block = shard.summary_block(self.dir, {}, "skill")
        self.assertIn("cut at", block)
        self.assertTrue((self.dir / "briefs" / "summary-skill.txt").exists())

    def test_a_short_summary_is_unchanged(self):
        with mock.patch.object(shard, "component_summary", return_value="short"):
            self.assertEqual(shard.summary_block(self.dir, {}, "skill"), shard.fence("short"))
        self.assertFalse((self.dir / "briefs").exists())


if __name__ == "__main__":
    unittest.main()
