"""Simplification: the model checks, the simplify records, the brief and the plan."""

import copy
import unittest

from helpers import gold_out, machine, model, run
from smlib import simplify  # noqa: F401  (registers the checks)
from smlib.checks import run_checks
from smlib.util import read_json, write_json
from smlib.validate import check_simplify


def ids(findings, check):
    return [f for f in findings if f["check"] == check]


INIT = {"id": "a", "kind": "initial"}
DONE = {"id": "z", "kind": "terminal"}
FAIL = {"id": "x", "kind": "error"}


class Checks(unittest.TestCase):
    def test_equivalent_states(self):
        moves = lambda s: [{"from": s, "event": "approve", "to": "z"}, {"from": s, "event": "reject", "to": "x"}]  # noqa: E731
        m = machine("m", [INIT, "review_a", "review_b", DONE, FAIL],
                    [{"from": "a", "event": "send", "to": "review_a"}, {"from": "a", "event": "resend", "to": "review_b"}]
                    + moves("review_a") + moves("review_b"))
        f = ids(run_checks(model(m)), "equivalent-states")
        self.assertEqual([x["subject"] for x in f], ["review_a,review_b"])

    def test_states_that_differ_are_not_equivalent(self):
        m = machine("m", [INIT, "p", "q", DONE, FAIL],
                    [{"from": "a", "event": "go", "to": "p"}, {"from": "a", "event": "go2", "to": "q"},
                     {"from": "p", "event": "ok", "to": "z"}, {"from": "p", "event": "no", "to": "x"},
                     {"from": "q", "event": "ok", "to": "z"}, {"from": "q", "event": "no", "to": "x", "auth": ["admin"]}])
        self.assertEqual(ids(run_checks(model(m)), "equivalent-states"), [])

    def test_one_shared_exit_is_not_enough(self):
        m = machine("m", [INIT, "p", "q", DONE],
                    [{"from": "a", "event": "go", "to": "p"}, {"from": "a", "event": "go2", "to": "q"},
                     {"from": "p", "event": "respond", "to": "z"}, {"from": "q", "event": "respond", "to": "z"}])
        self.assertEqual(ids(run_checks(model(m)), "equivalent-states"), [])

    def test_duplicate_transition(self):
        m = machine("m", [INIT, DONE], [{"id": "t1", "from": "a", "event": "go", "to": "z", "action": "save"},
                                        {"id": "t2", "from": "a", "event": "go", "to": "z", "action": "save"},
                                        {"id": "t3", "from": "a", "event": "go", "to": "z", "action": "other"}])
        f = ids(run_checks(model(m)), "duplicate-transition")
        self.assertEqual([x["subject"] for x in f], ["t1|t2"])

    def test_duplicate_machine_under_other_names(self):
        def flow(mid, names):
            a, b, c, d = names
            return machine(mid, [{"id": a, "kind": "initial"}, b, c, {"id": d, "kind": "terminal"}],
                           [{"from": a, "event": "start", "to": b}, {"from": b, "event": "work", "to": c},
                            {"from": c, "event": "finish", "to": d}])
        f = ids(run_checks(model(flow("x:one", "abcd"), flow("y:two", ["s", "t", "u", "v"]))), "duplicate-machine")
        self.assertEqual([x["subject"] for x in f], ["x:one|y:two"])

    def test_repeated_auth_check(self):
        m = machine("m", [INIT, "b", DONE],
                    [{"id": "enter", "from": "a", "event": "POST /x", "to": "b", "entry": True, "auth": ["admin"]},
                     {"id": "again", "from": "b", "event": "do", "to": "z", "auth": ["admin"]}])
        f = ids(run_checks(model(m)), "repeated-auth-check")
        self.assertEqual([(x["subject"], x["severity"]) for x in f], [("again", "info")])

    def test_second_factor_is_not_a_repeat(self):
        m = machine("m", [INIT, "b", DONE],
                    [{"id": "login", "from": "a", "event": "POST /login", "to": "b", "entry": True, "auth": ["password"]},
                     {"id": "mfa", "from": "b", "event": "verify", "to": "z", "auth": ["mfa"]}])
        self.assertEqual(ids(run_checks(model(m)), "repeated-auth-check"), [])

    def test_needed_auth_check_is_not_repeated(self):
        m = machine("m", [INIT, "b", DONE],
                    [{"id": "enter", "from": "a", "event": "POST /x", "to": "b", "entry": True, "auth": ["user"]},
                     {"id": "up", "from": "b", "event": "do", "to": "z", "auth": ["admin"]}])
        self.assertEqual(ids(run_checks(model(m)), "repeated-auth-check"), [])

    def test_gold_fixture_is_quiet(self):
        out = gold_out()
        f = [x for x in read_json(out / "shop.statemap.json")["findings"] if x["category"] == "simplify"]
        self.assertEqual(f, [])


RECORD = {
    "schema": "statemap.simplify/1", "component": "orders", "covers": {},
    "proposals": [{"kind": "duplicate-logic", "summary": "Two copies of the total calculation.",
                   "how": "Keep one, call it from both.", "evidence": [], "lines_saved": 40,
                   "risk": "low", "keeps_behaviour": True}],
}


class Hashes(unittest.TestCase):
    def test_files_outside_the_inventory_hash_from_the_repo(self):
        import hashlib
        import tempfile
        from pathlib import Path
        repo = Path(tempfile.mkdtemp())
        (repo / "tests").mkdir()
        (repo / "tests" / "test_x.py").write_text("assert True\n")
        h = hashlib.sha256(b"assert True\n").hexdigest()
        m = {"repo": str(repo), "file_hashes": {}}
        self.assertEqual(simplify.stale_files(m, {"tests/test_x.py": h}), [])
        self.assertEqual(simplify.stale_files(m, {"tests/gone.py": h}), ["tests/gone.py"])
        self.assertEqual(simplify.stale_files(m, {"../outside.py": h}), ["../outside.py"])


class Proposals(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()
        self.m = read_json(self.out / "shop.statemap.json")
        self.file = next(iter(sorted(self.m["components"]["orders"]["files"])))
        self.rec = copy.deepcopy(RECORD)
        self.rec["covers"] = {self.file: self.m["file_hashes"][self.file]}
        self.rec["proposals"][0]["evidence"] = [{"file": self.file, "line": 3}]

    def test_record_rules(self):
        self.assertEqual(check_simplify(self.rec), [])
        bad = copy.deepcopy(self.rec)
        bad["proposals"][0].update(keeps_behaviour=False, evidence=[{"file": "elsewhere.py", "line": 1}])
        errs = " | ".join(check_simplify(bad))
        self.assertIn("product decision", errs)
        self.assertIn("not in covers", errs)

    def test_proposal_becomes_a_finding_and_goes_stale(self):
        (self.out / "simplify").mkdir()
        write_json(self.out / "simplify" / "orders.json", self.rec)
        self.assertEqual(run(self.out, "validate", "--simplify"), 0)
        self.assertEqual(run(self.out, "analyse"), 0)
        f = ids(read_json(self.out / "shop.statemap.json")["findings"], "simplify-proposal")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "low")
        self.assertIn("about 40 lines fewer", f[0]["message"])
        self.assertTrue(f[0]["keeps_behaviour"])
        self.rec["covers"][self.file] = "0" * 64
        write_json(self.out / "simplify" / "orders.json", self.rec)
        self.assertEqual(run(self.out, "analyse"), 0)
        g = ids(read_json(self.out / "shop.statemap.json")["findings"], "simplify-proposal")
        self.assertEqual([x["id"] for x in g], [f[0]["id"]])  # same id: kept, marked stale
        self.assertTrue(g[0]["stale"])
        self.assertIn("Stale", g[0]["message"])

    def test_confirmed_proposal_is_held_when_its_record_breaks(self):
        (self.out / "simplify").mkdir()
        write_json(self.out / "simplify" / "orders.json", self.rec)
        self.assertEqual(run(self.out, "analyse"), 0)
        m = read_json(self.out / "shop.statemap.json")
        for x in ids(m["findings"], "simplify-proposal"):
            x["status"] = "confirmed"
        write_json(self.out / "shop.statemap.json", m)
        (self.out / "simplify" / "orders.json").write_text("{bad")
        self.assertEqual(run(self.out, "analyse"), 0)
        g = ids(read_json(self.out / "shop.statemap.json")["findings"], "simplify-proposal")
        self.assertEqual([x["status"] for x in g], ["confirmed"])

    def test_ids_ignore_wording_and_number_collisions(self):
        (self.out / "simplify").mkdir()
        twin = copy.deepcopy(self.rec["proposals"][0])
        self.rec["proposals"].append(twin)
        write_json(self.out / "simplify" / "orders.json", self.rec)
        run(self.out, "analyse")
        first = sorted(x["id"] for x in ids(read_json(self.out / "shop.statemap.json")["findings"], "simplify-proposal"))
        self.assertEqual(len(first), 2)
        for p in self.rec["proposals"]:
            p["summary"] = "Reworded by a later run."
        write_json(self.out / "simplify" / "orders.json", self.rec)
        run(self.out, "analyse")
        again = sorted(x["id"] for x in ids(read_json(self.out / "shop.statemap.json")["findings"], "simplify-proposal"))
        self.assertEqual(first, again)

    def test_brief_and_plan(self):
        self.assertEqual(run(self.out, "brief", "simplify", "orders"), 0)
        brief = (self.out / "briefs" / "simplify-orders.md").read_text()
        self.assertNotIn("{{", brief)
        self.assertIn(self.file, brief)
        self.assertIn("redundant-test", brief)
        self.assertEqual(run(self.out, "brief", "simplify", "nope"), 2)


if __name__ == "__main__":
    unittest.main()
