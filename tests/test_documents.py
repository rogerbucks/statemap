"""Documents mode: procedures and process files modelled and checked like code."""

import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run
from smlib.util import read_json, write_json

FIX = ROOT / "evals" / "fixtures" / "expenses"
EXPECTED = {
    ("auth-bypass-path", "critical"), ("nondeterministic-transition", "high"),
    ("dead-end-state", "medium"), ("orphan-consume", "medium"), ("wait-without-timeout", "low"),
}


def review(repo, mode, privileges=None):
    out = Path(tempfile.mkdtemp(prefix="statemap-doc-"))
    args = ["init", str(repo), "--name", "r", "--force"] + (["--documents", mode] if mode else [])
    assert run(out, *args) == 0
    if privileges:
        cfg = read_json(out / "config.json")
        cfg["privilege_order"] = privileges
        write_json(out / "config.json", cfg)
    assert run(out, "inventory") == 0
    return out


def mixed_repo():
    repo = Path(tempfile.mkdtemp(prefix="statemap-docrepo-"))
    (repo / "docs").mkdir()
    (repo / "docs" / "onboarding.md").write_text("# Onboarding\n\n## Steps\n\nHR must approve access before day one.\n")
    (repo / "docs" / "flow.mmd").write_text("stateDiagram-v2\n  [*] --> Draft\n  Draft --> Sent\n")
    (repo / "docs" / "policy.docx").write_bytes(b"PK\x03\x04binary")
    (repo / "LICENSE.md").write_text("MIT\n")
    (repo / "app.py").write_text("def main():\n    return 1\n")
    return repo


def status(out):
    return {f["path"]: (f["status"], f.get("reason", "")) for f in read_json(out / "inventory.json")["files"]}


class Inventory(unittest.TestCase):
    def test_off_by_default(self):
        st = status(review(mixed_repo(), None))
        self.assertEqual(st["docs/onboarding.md"][0], "ignored")
        self.assertEqual(st["app.py"][0], "new")

    def test_include_and_only(self):
        repo = mixed_repo()
        inc, only = status(review(repo, "include")), status(review(repo, "only"))
        for st in (inc, only):
            self.assertEqual(st["docs/onboarding.md"][0], "new")
            self.assertEqual(st["docs/flow.mmd"][0], "new")
            self.assertIn("convert it to Markdown", st["docs/policy.docx"][1])
            self.assertIn("licence", st["LICENSE.md"][1])
        self.assertEqual(inc["app.py"][0], "new")
        self.assertEqual(only["app.py"][0], "ignored")

    def test_sections_are_symbols_and_shards_split_by_kind(self):
        out = review(mixed_repo(), "include")
        syms = read_json(out / "symbols.json")["symbols"]
        self.assertIn(("Steps", "section", 3), [(s["name"], s["kind"], s["line"]) for s in syms])
        assert run(out, "shard") == 0
        shards = read_json(out / "shards.json")["shards"]
        for s in shards:
            self.assertEqual({f.get("document", False) for f in s["files"]}, {s["kind"] == "document"})
        doc = next(s for s in shards if s["kind"] == "document")
        assert run(out, "brief", "extract", doc["id"]) == 0
        brief = (out / "briefs" / f"extract-{doc['id']}.md").read_text()
        self.assertIn("document-guide.md", brief)
        self.assertNotIn("{{", brief)

    def test_bad_mode_is_refused(self):
        out = review(mixed_repo(), None)
        cfg = read_json(out / "config.json")
        cfg["documents"] = "yes"
        write_json(out / "config.json", cfg)
        self.assertEqual(run(out, "inventory"), 2)


class ExpensesFixture(unittest.TestCase):
    def test_planted_gaps_are_found_and_nothing_else(self):
        out = review(FIX / "repo", "only", ["anonymous", "employee", "manager", "finance_director"])
        (out / "fragments").mkdir()
        for f in (FIX / "gold" / "fragments").glob("*.json"):
            shutil.copy(f, out / "fragments" / f.name)
        self.assertEqual(run(out, "validate"), 0)
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(run(out, "analyse"), 0)
        found = {(f["check"], f["severity"]) for f in read_json(out / "r.statemap.json")["findings"]}
        self.assertEqual(found, EXPECTED)
        self.assertEqual(run(out, "render"), 0)


if __name__ == "__main__":
    unittest.main()
