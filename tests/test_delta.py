"""Scan snapshots, the since-last-scan diff, --since scoping and neighbour re-checks."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import FIXTURE, machine, model, run
from smlib import delta
from smlib.checks import analyse
from smlib.inventory import changed_since
from smlib.util import StatemapError

HAVE_GIT = shutil.which("git") is not None


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data))


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


class Workspace(unittest.TestCase):
    """The shop fixture: a copy of its repo to edit, gold fragments in place, one scan finished."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="statemap-delta-"))
        self.repo = self.tmp / "repo"
        shutil.copytree(FIXTURE / "repo", self.repo)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.assertEqual(run(self.out, "init", str(self.repo), "--name", "shop"), 0)
        self.assertEqual(run(self.out, "inventory"), 0)
        (self.out / "fragments").mkdir()
        for frag in (FIXTURE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, self.out / "fragments" / frag.name)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def model(self):
        return read(self.out / "shop.statemap.json")

    def confirm_all(self):
        self.assertEqual(run(self.out, "build"), 0)
        self.assertEqual(run(self.out, "analyse"), 0)
        for f in self.model()["findings"]:
            if f.get("evidence"):
                write(self.out / "verdicts" / f"{f['id']}.json", {
                    "schema": "statemap.verdict/1", "finding": f["id"], "verdict": "confirmed", "reason": "because",
                    "evidence": f["evidence"][:1], "verifier": "test"})

    def re_extract(self, rel):
        """What an extraction subagent would do for an edited file: a fragment carrying its new hash."""
        inv = {f["path"]: f for f in read(self.out / "inventory.json")["files"]}
        from smlib.util import fragment_name
        path = self.out / "fragments" / fragment_name(rel)
        frag = read(path)
        frag["sha256"] = inv[rel]["sha256"]
        write(path, frag)

    def edit(self, rel):
        with open(self.repo / rel, "a", encoding="utf-8") as fh:
            fh.write("\n# edited\n")
        self.assertEqual(run(self.out, "inventory"), 0)
        self.re_extract(rel)


class Snapshots(Workspace):
    def test_finish_saves_a_snapshot_with_the_agreed_fields(self):
        self.assertEqual(run(self.out, "finish"), 0)
        files = sorted((self.out / "history").glob("*.json"))
        self.assertEqual(len(files), 1)
        snap = read(files[0])
        self.assertEqual(snap["schema"], "statemap.snapshot/1")
        f = next(iter(snap["findings"].values()))
        self.assertTrue({"check", "severity", "status", "subject"} <= set(f))
        self.assertIn("gaps", snap)
        self.assertIn("mission", snap)
        self.assertEqual(snap["counts"]["machines"], len(self.model()["machines"]))
        self.assertEqual(len(snap["files"]), 18)
        self.assertIsNone(snap["commit"])  # the fixture copy is not a git repo

    def test_only_the_newest_snapshots_are_kept(self):
        cfg = read(self.out / "config.json")
        cfg["history_keep"] = 2
        write(self.out / "config.json", cfg)
        for _ in range(4):
            run(self.out, "finish")
        self.assertEqual(len(list((self.out / "history").glob("*.json"))), 2)

    def test_bad_history_keep_is_refused(self):
        cfg = read(self.out / "config.json")
        cfg["history_keep"] = 0
        write(self.out / "config.json", cfg)
        self.assertEqual(run(self.out, "status"), 2)

    @unittest.skipUnless(HAVE_GIT, "git not installed")
    def test_snapshot_records_the_commit(self):
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        run(self.out, "finish")
        snap = delta.latest_snapshot(self.out)
        self.assertEqual(len(snap["commit"]["head"]), 40)
        self.assertFalse(snap["commit"]["dirty"])


class DiffLogic(unittest.TestCase):
    def snap(self, findings=None, gaps=None, mission=None, files=None, sid="a"):
        return {"schema": delta.SCHEMA, "id": sid, "created": "t", "findings": findings or {}, "gaps": gaps or {},
                "mission": mission or {}, "files": files or {}}

    def f(self, status="confirmed", severity="high", **kw):
        return {"check": "dead-end-state", "severity": severity, "status": status, "subject": "x", "title": "t", **kw}

    def test_every_category(self):
        prev = self.snap(
            findings={"keep": self.f(), "gone": self.f(), "fixed": self.f("fixed"), "sev": self.f(severity="high"),
                      "rej": self.f("rejected"), "vanished": self.f("candidate")},
            gaps={"G1": {"status": "open"}, "G2": {"status": "open"}},
            mission={"C1": {"kind": "capability", "status": "missing"}, "C2": {"kind": "capability", "status": "met"}},
            files={"a.py": "1", "b.py": "1", "old.py": "1"})
        cur = self.snap(
            findings={"keep": self.f(), "gone": self.f("resolved"), "fixed": self.f("reopened"),
                      "sev": self.f(severity="low"), "rej": self.f("candidate"), "fresh": self.f("candidate"),
                      "neigh": self.f("candidate", recheck="its emitter changed")},
            gaps={"G1": {"status": "covered"}, "G2": {"status": "open"}, "G3": {"status": "open"}},
            mission={"C1": {"kind": "capability", "status": "met"}, "C2": {"kind": "capability", "status": "met"}},
            files={"a.py": "2", "b.py": "1", "c.py": "1"}, sid="b")
        d = delta.diff_snapshots(cur, prev)
        ids = {k: sorted(r["id"] for r in v) for k, v in d["findings"].items()}
        self.assertEqual(ids["new"], ["fresh", "neigh", "rej"])
        self.assertEqual(ids["resolved"], ["gone", "vanished"])
        self.assertEqual(ids["reopened"], ["fixed"])
        self.assertEqual(ids["severity_changed"], ["sev"])
        self.assertEqual(ids["still_open"], ["keep"])
        self.assertEqual(ids["rechecked"], ["neigh"])
        self.assertEqual([g["id"] for g in d["gaps"]["opened"]], ["G3"])
        self.assertEqual([g["id"] for g in d["gaps"]["closed"]], ["G1"])
        self.assertEqual([(m["id"], m["was"], m["now"]) for m in d["mission"]], [("C1", "missing", "met")])
        self.assertEqual(d["files"]["extracted"], ["a.py", "c.py"])
        self.assertEqual(d["files"]["reused"], 1)
        self.assertEqual(d["files"]["removed"], ["old.py"])
        text = "\n".join(delta.text_report(d))
        self.assertIn("2 of 3 modelled files re-extracted", text)
        self.assertIn("missing -> met", text)


class RerunOnShop(Workspace):
    def test_first_scan_has_nothing_to_compare(self):
        run(self.out, "finish")
        self.assertTrue(delta.current_diff(self.out)["first"])
        html = (self.out / "shop.report.html").read_text()
        self.assertIn("nothing to compare with yet", html)

    def test_rerun_after_one_edit_reuses_the_rest_and_shows_it(self):
        self.confirm_all()
        self.assertEqual(run(self.out, "finish"), 0)
        before = {f["id"]: f for f in self.model()["findings"]}
        self.assertTrue(all(f["status"] == "confirmed" for f in before.values() if f.get("evidence")))
        self.edit("shop/orders/service.py")
        self.assertEqual(run(self.out, "status"), 0)
        self.assertEqual(run(self.out, "finish"), 0)
        d = delta.current_diff(self.out)
        self.assertEqual(d["files"]["extracted"], ["shop/orders/service.py"])
        self.assertEqual(d["files"]["reused"], 17)
        self.assertEqual(d["findings"]["new"], [])
        self.assertEqual(d["findings"]["resolved"], [])
        # Findings that depend on the changed machine are back for checking, each with its reason.
        back = {f["id"]: f for f in self.model()["findings"] if f.get("recheck")}
        self.assertTrue(back)
        for f in back.values():
            self.assertEqual(f["status"], "candidate")
            self.assertEqual(f["previous_verdict"]["status"], "confirmed")
            self.assertIn("changed", f["recheck"]["reason"])
        # A finding on an unrelated component keeps its verdict.
        payments = next(f for f in before.values() if f["check"] == "unhandled-failure" and "payments" in f["machine"])
        self.assertEqual(next(f for f in self.model()["findings"] if f["id"] == payments["id"])["status"], "confirmed")
        self.assertEqual(len(d["findings"]["rechecked"]), len(back))
        html = (self.out / "shop.report.html").read_text()
        self.assertIn("Since the last scan", html)
        self.assertIn("1/18", html)
        self.assertNotRegex(html, r"(?i)<script[^>]*\ssrc=|\son\w+=|javascript:")  # one inline enhancement script is allowed; none from outside
        self.assertIn("## Since the last scan", (self.out / "shop.tasks.md").read_text())

    def test_unchanged_rerun_reopens_nothing(self):
        self.confirm_all()
        run(self.out, "finish")
        run(self.out, "finish")
        d = delta.current_diff(self.out)
        self.assertEqual(d["files"]["extracted"], [])
        self.assertEqual(d["findings"]["rechecked"], [])
        self.assertTrue(d["findings"]["still_open"])

    def test_recheck_survives_a_second_analyse_before_verifying(self):
        self.confirm_all()
        run(self.out, "finish")
        self.edit("shop/orders/service.py")
        run(self.out, "build")
        run(self.out, "analyse")
        first = {f["id"] for f in self.model()["findings"] if f.get("recheck")}
        run(self.out, "analyse")
        self.assertEqual({f["id"] for f in self.model()["findings"] if f.get("recheck")}, first)

    def test_diff_command_and_against(self):
        run(self.out, "finish")
        run(self.out, "finish")
        run(self.out, "finish")
        first = sorted((self.out / "history").glob("*.json"))[0].stem
        self.assertEqual(run(self.out, "diff"), 0)
        self.assertEqual(run(self.out, "diff", "--against", first), 0)
        self.assertEqual(run(self.out, "diff", "--against", "nonsense"), 2)

    def test_status_and_plan_show_the_cost(self):
        import contextlib
        import io

        from smlib import cli
        self.confirm_all()
        run(self.out, "finish")
        with open(self.repo / "shop/orders/service.py", "a", encoding="utf-8") as fh:
            fh.write("\n# edited\n")
        run(self.out, "inventory")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["--out", str(self.out), "status"])
        self.assertIn("re-extract 1 of 18 files", buf.getvalue())
        run(self.out, "shard")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["--out", str(self.out), "plan"])
        self.assertIn("re-run cost: 1 file(s) to extract", buf.getvalue())
        self.assertIn("17 reused", buf.getvalue())


class NeighbourRules(unittest.TestCase):
    def setUp(self):
        em = machine("c.a:em", ["s", "t"], [{"from": "s", "to": "t", "event": "e", "emits": [{"event": "x", "channel": "queue"}]}],
                     files=["a.py"])
        co = machine("c.b:co", ["s", "t"], [{"from": "s", "to": "t", "event": "x", "channel": "queue"}], files=["b.py"])
        other = machine("c.o:other", ["s", "t"], [{"from": "s", "to": "t", "event": "y"}], files=["o.py"])
        self.model = model(em, co, other, events={
            "queue:x": {"emitters": [{"machine": "c.a:em", "transition": "s-e->t", "component": "c"}],
                        "consumers": [{"machine": "c.b:co", "transition": "s-x->t", "component": "c", "entry": False}]}},
            file_hashes={"a.py": "a" * 64, "b.py": "b" * 64, "o.py": "c" * 64})
        self.base = {"a.py": "a" * 16, "b.py": "b" * 16, "o.py": "c" * 16}

    def finding(self, check, subject, machine_id, evidence_file="b.py", **kw):
        return {"id": "F-" + subject, "check": check, "severity": "medium", "subject": subject, "machine": machine_id,
                "evidence": [{"file": evidence_file, "line": 1}], "status": "confirmed", **kw}

    def test_changed_files(self):
        self.model["file_hashes"]["a.py"] = "z" * 64
        self.model["file_hashes"]["new.py"] = "n" * 64
        self.assertEqual(delta.changed_files(self.model, self.base), {"a.py", "new.py"})
        self.assertEqual(delta.changed_files(self.model, None), set())

    def test_consumer_waiting_on_a_changed_emitter_is_rechecked(self):
        f = self.finding("orphan-consume", "queue:x", "c.b:co")
        why = delta.neighbour_reasons(self.model, [f], {"a.py"})
        self.assertIn("emitter", why[f["id"]])
        self.assertIn("c.a:em", why[f["id"]])

    def test_unrelated_changes_and_own_evidence_do_not_count(self):
        f = self.finding("orphan-consume", "queue:x", "c.b:co")
        self.assertEqual(delta.neighbour_reasons(self.model, [f], {"o.py"}), {})
        self.assertEqual(delta.neighbour_reasons(self.model, [f], {"a.py", "b.py"}), {})

    def test_path_and_link_targets(self):
        p = self.finding("auth-bypass-path", "p", "c.b:co", path=["c.a:em@s", "c.a:em#s-e->t"])
        self.assertIn("on its path", delta.neighbour_reasons(self.model, [p], {"a.py"})[p["id"]])
        self.model["problems"] = [{"type": "link-target-missing", "target": "c.a:em@gone", "file": "b.py"}]
        link = self.finding("broken-link", "b.py:c.a:em@gone", None)
        self.assertIn("link target", delta.neighbour_reasons(self.model, [link], {"a.py"})[link["id"]])

    def test_analyse_sends_it_back_with_the_reason(self):
        self.model["findings"] = []
        analyse(self.model)
        orphan = next((f for f in self.model["findings"] if f["check"] == "orphan-consume"), None)
        self.assertIsNone(orphan)  # the event has an emitter, so there is nothing to recheck yet
        self.model["events"]["queue:x"]["emitters"] = []
        analyse(self.model)
        orphan = next(f for f in self.model["findings"] if f["check"] == "orphan-consume")
        orphan.update(status="confirmed", verdict_reason="ok", verdict_hashes={})
        analyse(self.model, baseline=self.base)
        self.assertEqual(next(f for f in self.model["findings"] if f["check"] == "orphan-consume")["status"], "confirmed")
        self.model["machines"][0]["files"] = ["a.py"]
        self.model["file_hashes"]["a.py"] = "z" * 64
        self.model["events"]["queue:x"]["emitters"] = [{"machine": "c.a:em", "transition": "s-e->t", "component": "c"}]
        # The event now has an emitter, so the orphan finding itself resolves; the rule is tested above.
        analyse(self.model, baseline=self.base)
        self.assertEqual(next(f for f in self.model["findings"] if f["check"] == "orphan-consume")["status"], "resolved")


@unittest.skipUnless(HAVE_GIT, "git not installed")
class SinceRef(Workspace):
    def setUp(self):
        super().setUp()
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        with open(self.repo / "shop/fraud/rules.py", "a", encoding="utf-8") as fh:
            fh.write("\n# edited\n")
        (self.repo / "shop/extra.py").write_text("X = 1\n")

    def test_changed_since_lists_edits_and_untracked_files(self):
        sha, files = changed_since(self.repo, "HEAD")
        self.assertEqual(len(sha), 40)
        self.assertEqual(files, ["shop/extra.py", "shop/fraud/rules.py"])

    def test_refs_are_checked(self):
        for bad in ("--output=x", "no-such-ref", ""):
            with self.assertRaises(StatemapError):
                changed_since(self.repo, bad)
        with self.assertRaises(StatemapError):
            changed_since(self.out, "HEAD")  # not a git repo

    def test_inventory_since_scopes_the_shards(self):
        self.assertEqual(run(self.out, "inventory", "--since", "HEAD"), 0)
        inv = read(self.out / "inventory.json")
        self.assertEqual(inv["scope"]["files"], ["shop/extra.py", "shop/fraud/rules.py"])
        self.assertEqual(run(self.out, "shard"), 0)
        shards = read(self.out / "shards.json")
        self.assertEqual(shards["scope"]["since"], "HEAD")
        self.assertEqual(sorted(f["path"] for s in shards["shards"] for f in s["files"]),
                         ["shop/extra.py", "shop/fraud/rules.py"])
        # Without --since the scope is gone and the stale and new files are all that is left to do.
        run(self.out, "inventory")
        self.assertNotIn("scope", read(self.out / "inventory.json"))

    def test_scoped_report_says_so(self):
        run(self.out, "inventory", "--since", "HEAD")
        run(self.out, "finish")
        self.assertIn("Scoped review", (self.out / "shop.report.html").read_text())
        self.assertIn("Scoped review", (self.out / "shop.tasks.md").read_text())
        self.assertEqual(delta.latest_snapshot(self.out)["scope"]["since"], "HEAD")

    def test_hardened_git_is_used(self):
        from smlib import inventory
        calls = []
        real = subprocess.run

        def spy(cmd, *a, **k):
            calls.append(cmd)
            return real(cmd, *a, **k)
        inventory.subprocess.run = spy
        try:
            changed_since(self.repo, "HEAD")
        finally:
            inventory.subprocess.run = real
        self.assertTrue(calls)
        self.assertTrue(all("core.hooksPath=" + os.devnull in c and "--no-pager" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
