"""What helps extraction: import aliases in the brief, `set -e`, and docs that match the code."""

import re
import unittest

from helpers import ROOT, gold_out, machine, model
from smlib import mission, simplify  # noqa: F401  (register their checks)
from smlib.checks import CHECKS, run_checks
from smlib.inventory import _raw_imports, import_aliases
from smlib.shard import _symbol_slice
from smlib.util import read_json

REFS = ROOT / "skill" / "statemap" / "references"


class Imports(unittest.TestCase):
    def test_every_way_of_importing_names_the_module(self):
        raw = {
            "pkg/lib/render.py": [],
            "pkg/lib/shard.py": [],
            "pkg/lib/__init__.py": [],
            "pkg/cli.py": _raw_imports("import os\nfrom lib import render\nimport lib.shard as sh\n"
                                       "def f():\n    from lib.shard import run as go\n"),
            "pkg/lib/model.py": _raw_imports("from . import render\nfrom .shard import run\nfrom .. import cli\n"),
        }
        got = {(i["file"], i["alias"]): (i["call"], i["target"]) for i in import_aliases(raw)}
        self.assertEqual(got, {
            ("pkg/cli.py", "render"): ("render", "pkg/lib/render.py"),
            ("pkg/cli.py", "sh"): ("shard", "pkg/lib/shard.py"),
            ("pkg/cli.py", "go"): ("shard.run", "pkg/lib/shard.py"),
            ("pkg/lib/model.py", "render"): ("render", "pkg/lib/render.py"),
            ("pkg/lib/model.py", "run"): ("shard.run", "pkg/lib/shard.py"),
            ("pkg/lib/model.py", "cli"): ("cli", "pkg/cli.py"),
        })

    def test_an_ambiguous_or_broken_file_gives_no_hint(self):
        raw = {"a/util.py": [], "b/util.py": [], "main.py": _raw_imports("import util\n")}
        self.assertEqual(import_aliases(raw), [])
        self.assertEqual(_raw_imports("def ("), [])

    def test_the_brief_lists_them(self):
        out = gold_out()
        repo = ROOT / "evals" / "fixtures" / "shop" / "repo"
        text = _symbol_slice(out, repo, ["shop/reports/cli.py"])
        self.assertIn("`picker.<function>` -> `collect.<function>`", text)
        self.assertIn("`write_request` -> `request.write_request`", text)


class ShellFailures(unittest.TestCase):
    def test_a_failure_that_propagates_needs_no_failure_state(self):
        def job(**extra):
            return model(machine("s", [{"id": "a", "kind": "initial"}, {"id": "z", "kind": "terminal"}],
                                 [{"from": "a", "event": "copy", "to": "z", "can_fail": True, **extra}], kind="job"))
        self.assertIn("no-failure-state", {f["check"] for f in run_checks(job())})
        self.assertNotIn("no-failure-state", {f["check"] for f in run_checks(job(propagates=True))})


class Docs(unittest.TestCase):
    def test_every_check_is_in_the_catalogue(self):
        text = (REFS / "checks.md").read_text(encoding="utf-8")
        self.assertEqual([c for c, _, _ in CHECKS if f"`{c}`" not in text], [])

    def test_readme_counts_the_negative_controls(self):
        expected = read_json(ROOT / "evals" / "fixtures" / "shop" / "expected.json")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        counts = re.search(r"(\d+) planted defects and (\d+) negative controls", readme).groups()
        self.assertEqual(counts, (str(len(expected["must_find"])), str(len(expected["must_not_find"]))))


if __name__ == "__main__":
    unittest.main()
