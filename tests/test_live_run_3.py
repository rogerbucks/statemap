"""Regression tests for the findings of the third live run: extraction noise and gap duplicates."""

import shutil
import unittest

import helpers
from helpers import machine, model
from smlib import cli, mission, shard, util
from smlib.checks import run_checks
from smlib.model import build_events, stitch
from smlib.validate import check_fragment


def ids(findings, check):
    return [f for f in findings if f["check"] == check]


def fragment(machines, file="a.py"):
    return {"schema": "statemap.fragment/1", "file": file, "sha256": "0" * 64, "language": "python",
            "extractor": "t", "component": "c", "machines": machines}


def mach(transitions, mid="c:M"):
    ev = [{"file": "a.py", "line": 1}]
    return {"id": mid, "layer": "workflow", "kind": "entity", "initial": ["a"],
            "states": [{"id": "a", "kind": "initial", "evidence": ev}, {"id": "b", "kind": "normal", "evidence": ev}],
            "transitions": transitions}


def trans(tid, source, frm="a", to="b"):
    return {"id": tid, "from": frm, "to": to, "event": "go", "source": source, "confidence": "high",
            "evidence": [{"file": "a.py", "line": 1}]}


class DeclaredAndObservedInOneFile(unittest.TestCase):
    def test_source_both_validates_and_counts_as_declared_and_observed(self):
        frag = fragment([mach([trans("go", "both"), trans("back", "declared", "b", "a")])])
        errors, _warnings = check_fragment(frag)
        self.assertEqual(errors, [])
        built = stitch([frag], [], {"c": "c"})
        ts = {t["id"]: t for m in built["machines"] for t in m["transitions"]}
        self.assertEqual(sorted(ts["go"]["sources"]), ["declared", "observed"])
        mdl = model(*[m for m in built["machines"]])
        found = ids(run_checks(mdl), "declared-not-implemented")
        # `back` is declared only and the file does observe other moves: reported. `go` is both: not.
        self.assertEqual([f["subject"] for f in found], ["back"])

    def test_two_transitions_with_one_id_are_still_refused(self):
        frag = fragment([mach([trans("go", "declared"), trans("go", "observed")])])
        errors, _ = check_fragment(frag)
        self.assertTrue(any("duplicate transition id" in e for e in errors))


class RegisteredFunctions(unittest.TestCase):
    def _model(self, registered):
        callee = {"from": "s", "event": "m._check", "channel": "call", "to": "t"}
        if registered:
            callee["registered"] = True
        a = machine("m:_check", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}], [callee])
        mdl = model(a)
        mdl["events"] = build_events(mdl["machines"])
        return mdl

    def test_a_registered_call_is_not_an_orphan(self):
        self.assertEqual(len(ids(run_checks(self._model(False)), "orphan-consume")), 1)
        self.assertEqual(ids(run_checks(self._model(True)), "orphan-consume"), [])

    def test_a_registered_function_starts_a_mission_path(self):
        mdl = self._model(True)
        m = mdl["machines"][0]
        index = {(m["id"], t["id"]): (m, t) for t in m["transitions"]}
        self.assertEqual(mission._starts(mdl, index, None), list(index))
        m["transitions"][0].pop("registered")
        self.assertEqual(mission._starts(mdl, index, None), [])

    def test_the_schema_knows_the_field(self):
        t = trans("go", "observed")
        t["registered"] = True
        errors, _ = check_fragment(fragment([mach([t])]))
        self.assertEqual(errors, [])


class GeneratedSystemViewIsNotAFanOutConflict(unittest.TestCase):
    def test_two_components_entered_by_one_outside_event_are_not_nondeterministic(self):
        arch = machine("architecture:system", [{"id": "outside", "kind": "initial"}, "cli", "docs"], [
            {"id": "x1", "from": "outside", "event": "verdicts/*.json", "channel": "external", "to": "cli", "entry": True},
            {"id": "x2", "from": "outside", "event": "verdicts/*.json", "channel": "external", "to": "docs", "entry": True},
        ], layer="architecture", kind="component", generated=True)
        self.assertEqual(ids(run_checks(model(arch)), "nondeterministic-transition"), [])
        arch["generated"] = False  # a machine someone extracted is still checked
        self.assertEqual(len(ids(run_checks(model(arch)), "nondeterministic-transition")), 1)


class GapDuplicates(unittest.TestCase):
    def missed(self, text, file="u.py", line=10, end=20, check=None):
        m = {"summary": text, "severity": "low", "evidence": [{"file": file, "line": line, "end_line": end}]}
        if check:
            m["check"] = check
        return m

    def add(self, mdl, who, finding, *missed):
        return cli._add_gaps(mdl, {"finding": finding, "verifier": who, "missed": list(missed)})

    def test_one_defect_reported_by_three_verifiers_is_one_gap_with_all_reporters(self):
        mdl = {}
        text = "Stale lock takeover race: two runs both judge the lock stale and one renames away the other's live lock"
        self.assertEqual(self.add(mdl, "opus", "F-1", self.missed(text, line=152, end=163, check="unguarded-shared-write")), 1)
        self.assertEqual(self.add(mdl, "fable", "F-2", self.missed(
            "Takeover of a stale lock is check then act: run B judges the lock stale, then renames away run A's live lock",
            line=155, end=163)), 0)
        self.assertEqual(self.add(mdl, "sonnet", "F-3", self.missed(text, line=160, end=170)), 0)  # same words, lines that overlap the first anchor
        gaps = mdl["gaps"]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["reported_by"], "opus")
        self.assertEqual(gaps[0]["also_reported_by"], ["fable", "sonnet"])
        self.assertEqual(gaps[0]["also_while_verifying"], ["F-2", "F-3"])
        self.assertEqual(gaps[0]["status"], "open")
        self.assertEqual(len(gaps[0]["evidence"]), 1)  # the anchor is not widened by later reports
        self.assertTrue(gaps[0]["also_evidence"])

    def test_two_misses_worded_alike_in_one_file_stay_apart(self):
        mdl = {}
        self.add(mdl, "a", "F-1", self.missed("Transition pending -> paid on payment_received is missing from the model", line=10, end=12))
        self.add(mdl, "b", "F-2", self.missed("Transition paid -> shipped on dispatch is missing from the model", line=300, end=305))
        self.assertEqual(len(mdl["gaps"]), 2)

    def test_filler_words_do_not_merge_two_defects_in_one_function(self):
        mdl = {}
        self.add(mdl, "a", "F-1", self.missed("The cancel handler does not check that the order is already shipped", line=40, end=60))
        self.add(mdl, "b", "F-2", self.missed("The refund path does not record the payment as refunded when the order is cancelled", line=50, end=55))
        self.assertEqual(len(mdl["gaps"]), 2)

    def test_a_merge_keeps_the_most_severe_report(self):
        mdl = {}
        text = "fragment_name is not one to one so two files overwrite one fragment"
        self.add(mdl, "a", "F-1", self.missed(text))
        crit = self.missed(text)
        crit["severity"] = "high"
        self.add(mdl, "b", "F-2", crit)
        self.assertEqual(mdl["gaps"][0]["severity"], "high")

    def test_a_dismissed_gap_only_absorbs_the_same_anchor(self):
        mdl = {}
        text = "fragment_name is not one to one so two files overwrite one fragment"
        self.add(mdl, "a", "F-1", self.missed(text, line=10, end=30))
        mdl["gaps"][0]["status"] = "dismissed"
        self.assertEqual(self.add(mdl, "b", "F-2", self.missed(text, line=20, end=25)), 1)  # another anchor: a new gap
        self.assertEqual(self.add(mdl, "c", "F-3", self.missed(text, line=10, end=12)), 0)  # the same anchor: folded in

    def test_different_defects_stay_apart_even_on_overlapping_lines(self):
        mdl = {}
        self.add(mdl, "a", "F-1", self.missed("cmd_fixes applies a fix record twice when archiving fails", file="cli.py", line=414, end=424))
        self.add(mdl, "b", "F-2", self.missed("component names reach the brief unfenced and unquoted", file="cli.py", line=414, end=424))
        self.assertEqual(len(mdl["gaps"]), 2)

    def test_the_same_words_in_another_file_are_a_different_gap(self):
        mdl = {}
        text = "the order of severities is written out by hand here"
        self.add(mdl, "a", "F-1", self.missed(text, file="one.py"))
        self.add(mdl, "b", "F-2", self.missed(text, file="two.py"))
        self.assertEqual(len(mdl["gaps"]), 2)

    def test_a_reporter_repeated_is_not_listed_twice(self):
        mdl = {}
        text = "the lifecycle table in checks.md disagrees with LIFECYCLE in checks.py"
        self.add(mdl, "a", "F-1", self.missed(text))
        self.add(mdl, "a", "F-1", self.missed(text))
        self.assertNotIn("also_reported_by", mdl["gaps"][0])
        self.assertNotIn("also_while_verifying", mdl["gaps"][0])


class SecondVerifierBrief(unittest.TestCase):
    def test_the_second_brief_tells_the_verifier_to_start_from_the_opposite(self):
        out = helpers.gold_out()
        try:
            cfg = util.load_config(out)
            path = util.bundle_paths(out, cfg["name"])["source"]
            mdl = util.read_json(path)
            for f in mdl["findings"]:
                f.update(status="candidate", severity="critical")
                f.pop("found_severity", None)
            util.write_json(path, mdl)
            second = shard.brief_verify(out, cfg, 1, second=True).read_text()
            first = shard.brief_verify(out, cfg, 1).read_text()
            self.assertIn("second, independent verifier", second)
            self.assertNotIn("second, independent verifier", first)
        finally:
            shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
