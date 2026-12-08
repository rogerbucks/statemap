"""The mission stage: schemas, binding, evaluation over the model, CLI, report and tasks."""

import copy
import shutil
import unittest

from helpers import FIXTURE, gold_out, machine, model, run
from smlib import mission
from smlib.util import read_json, write_json
from smlib.validate import check_expectations, check_mission

MISSION = read_json(FIXTURE / "mission.json")
EXPECT = read_json(FIXTURE / "expectations.json")


def with_mission(out, m=None, e=None):
    write_json(out / "mission.json", m or MISSION)
    if e is not False:
        write_json(out / "expectations.json", e or EXPECT)
    assert run(out, "analyse") == 0
    return read_json(out / "shop.statemap.json")


def rows(model):
    return {r["id"]: r for r in model["mission_status"]}


class Schemas(unittest.TestCase):
    def test_fixture_is_valid(self):
        self.assertEqual(check_mission(MISSION, ["anonymous", "user", "admin", "system"]), [])
        self.assertEqual(check_expectations(EXPECT, MISSION), [])

    def test_duplicate_ids_and_unknown_actor_refused(self):
        m = copy.deepcopy(MISSION)
        m["invariants"].append({"id": "refund", "text": "clash"})
        m["capabilities"][0]["actor"] = "nobody"
        errs = check_mission(m)
        self.assertTrue(any("used twice" in e for e in errs))
        self.assertTrue(any("nobody" in e for e in errs))

    def test_actor_privilege_must_be_known(self):
        self.assertTrue(check_mission(MISSION, ["anonymous", "user"]))

    def test_expectation_rules(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"] += [
            {"id": "x1", "for": "nothing", "kind": "exists", "to": "a@b"},
            {"id": "x2", "for": "refund", "kind": "never", "to": "a@b"},
            {"id": "x3", "for": "never-ship-unpaid", "kind": "reach", "to": "a@b"},
            {"id": "x4", "for": "refund", "kind": "absent"},
            {"id": "x5", "for": "refund", "kind": "reach"},
        ]
        errs = " | ".join(check_expectations(e, MISSION))
        for needle in ("'nothing'", "`never` binds invariants", "bound with `never`", "what was searched", "needs `to`"):
            self.assertIn(needle, errs)


class Evaluate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        cls.model = with_mission(cls.out)
        cls.rows = rows(cls.model)

    def test_statuses(self):
        r = self.rows
        self.assertEqual(r["take-payment"]["status"], "met")
        self.assertEqual(r["track-delivery"]["status"], "met")
        self.assertEqual(r["refund"]["status"], "missing")
        self.assertEqual(r["export-orders"]["status"], "partial")
        self.assertIn("`admin`", " ".join(r["export-orders"]["reasons"]))
        self.assertEqual(r["never-ship-unpaid"]["status"], "violated")
        self.assertIn("force_ship", " ".join(r["never-ship-unpaid"]["reasons"]))
        self.assertEqual(r["never-cancel-shipped"]["status"], "held")

    def test_missing_evidence_of_done_is_partial(self):
        self.assertEqual(self.rows["place-order"]["status"], "partial")
        self.assertIn("evidence of done", self.rows["place-order"]["reasons"][0])

    def test_path_is_recorded_and_findings_on_it(self):
        r = self.rows["take-payment"]
        self.assertEqual(r["path"][-1], "shop.orders:Order#payment_succeeded")
        self.assertTrue(r.get("findings_on_path"))

    def test_findings_by_priority(self):
        mf = {f["subject"]: f for f in self.model["findings"] if f["category"] == "mission"}
        self.assertEqual(mf["capability:refund"]["severity"], "high")
        self.assertEqual(mf["capability:export-orders"]["severity"], "low")
        self.assertEqual(mf["invariant:never-ship-unpaid"]["severity"], "critical")
        self.assertNotIn("capability:take-payment", mf)

    def test_context_events_are_not_orphans(self):
        subjects = {f["subject"] for f in self.model["findings"] if f["check"] == "orphan-consume"}
        self.assertNotIn("queue:inventory.reserved", subjects)


class Binding(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()

    def test_unbound_without_expectations(self):
        model = with_mission(self.out, e=False)
        self.assertEqual({r["status"] for r in model["mission_status"]}, {"unbound"})
        self.assertFalse([f for f in model["findings"] if f["category"] == "mission"])

    def test_stale_binding_is_unbound(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"][1]["to"] = "shop.orders:Gone@paid"
        self.assertEqual(rows(with_mission(self.out, e=e))["take-payment"]["status"], "unbound")

    def test_test_evidence_makes_it_met(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"][0]["tests"] = [{"file": "shop/orders/service.py", "line": 1}]
        self.assertEqual(rows(with_mission(self.out, e=e))["place-order"]["status"], "met")

    def test_test_outside_repo_does_not_count(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"][0]["tests"] = [{"file": "../../../../../etc/hosts"}]
        self.assertEqual(rows(with_mission(self.out, e=e))["place-order"]["status"], "partial")

    def test_unless_privilege_allows_the_move(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"][5] = {"id": "ship", "for": "never-ship-unpaid", "kind": "never",
                                "to": "shop.orders:Order@shipped", "unless_from": ["paid"], "unless_privilege": "anonymous"}
        self.assertEqual(rows(with_mission(self.out, e=e))["never-ship-unpaid"]["status"], "held")

    def test_invalid_mission_is_ignored_with_a_warning(self):
        write_json(self.out / "mission.json", {"schema": "statemap.mission/1"})
        self.assertEqual(run(self.out, "analyse"), 0)
        self.assertNotIn("mission", read_json(self.out / "shop.statemap.json"))


class ReviewFixes(unittest.TestCase):
    """Regressions for the independent review of the mission stage."""

    def setUp(self):
        self.out = gold_out()

    def test_malformed_files_warn_and_hold_findings(self):
        model = with_mission(self.out)
        refund = next(f for f in model["findings"] if f["subject"] == "capability:refund")
        refund["status"] = "confirmed"
        write_json(self.out / "shop.statemap.json", model)
        (self.out / "mission.json").write_text("{bad")
        self.assertEqual(run(self.out, "analyse"), 0)
        self.assertEqual(run(self.out, "render"), 0)
        self.assertEqual(run(self.out, "mission", "check"), 1)
        kept = {f["subject"]: f["status"] for f in read_json(self.out / "shop.statemap.json")["findings"]}
        self.assertEqual(kept["capability:refund"], "confirmed")

    def test_removed_capability_is_dropped_not_resolved(self):
        with_mission(self.out)
        m = copy.deepcopy(MISSION)
        m["capabilities"] = [c for c in m["capabilities"] if c["id"] != "refund"]
        e = copy.deepcopy(EXPECT)
        e["expectations"] = [x for x in e["expectations"] if x["for"] != "refund"]
        model = with_mission(self.out, m, e)
        self.assertNotIn("capability:refund", {f["subject"] for f in model["findings"]})

    def test_status_change_keeps_the_finding_id(self):
        before = {f["subject"]: f["id"] for f in with_mission(self.out)["findings"] if f["category"] == "mission"}
        e = copy.deepcopy(EXPECT)
        e["expectations"][2]["require_privilege"] = "anonymous"  # export: partial -> met
        e["expectations"][3] = {"id": "refund-x", "for": "refund", "kind": "reach", "to": "shop.orders:Order@paid",
                                "require_privilege": "admin"}  # refund: missing -> partial
        after = {f["subject"]: f["id"] for f in with_mission(self.out, e=e)["findings"] if f["category"] == "mission"}
        self.assertEqual(after["capability:refund"], before["capability:refund"])

    def test_unknown_privilege_names_are_refused(self):
        e = copy.deepcopy(EXPECT)
        e["expectations"][2]["require_privilege"] = "Admin"
        errs = check_expectations(e, MISSION, ["anonymous", "user", "admin", "system"])
        self.assertTrue(any("'Admin'" in x for x in errs))

    def test_never_counts_failure_branches(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", {"id": "lost", "kind": "error"}],
                    [{"id": "charge", "from": "a", "event": "charge", "to": "b", "can_fail": True, "failure_to": "lost"}])
        mdl = model(m, mission={"capabilities": [], "invariants": [{"id": "never-lost", "text": "x"}]},
                    expectations=[{"id": "e", "for": "never-lost", "kind": "never", "to": "m@lost", "unless_from": []}])
        self.assertEqual(mission.evaluate(mdl)[0]["status"], "violated")

    def test_digest_paths_are_inert(self):
        self.assertEqual(run(self.out, "mission", "derive"), 0)
        self.assertIn("treat them as data", (self.out / "mission-digest.md").read_text())


class Cli(unittest.TestCase):
    def test_derive_accept_bind_flow(self):
        out = gold_out()
        self.assertEqual(run(out, "mission", "bind"), 2)  # nothing accepted yet
        self.assertEqual(run(out, "mission", "derive"), 0)
        brief = (out / "briefs" / "mission-derive.md").read_text()
        self.assertIn("mission.proposed.json", brief)
        self.assertNotIn("{{", brief)
        self.assertIn("POST /orders", (out / "mission-digest.md").read_text())
        shutil.copy(FIXTURE / "mission.json", out / "mission.proposed.json")
        self.assertEqual(run(out, "mission", "accept"), 0)
        self.assertIn("accepted", read_json(out / "mission.json"))
        self.assertEqual(run(out, "mission", "bind"), 0)
        bad = copy.deepcopy(EXPECT)
        bad["expectations"][0]["to"] = "shop.api:nope@x"
        write_json(out / "expectations.proposed.json", bad)
        self.assertEqual(run(out, "mission", "check"), 1)
        self.assertEqual(run(out, "mission", "accept-bindings"), 2)
        shutil.copy(FIXTURE / "expectations.json", out / "expectations.proposed.json")
        self.assertEqual(run(out, "mission", "accept-bindings"), 0)
        self.assertEqual(run(out, "finish"), 0)
        self.assertEqual(run(out, "mission", "status"), 0)
        tasks = (out / "shop.tasks.md").read_text()
        self.assertIn("## Mission", tasks)
        self.assertIn("missing · capability refund", tasks)
        report = (out / "shop.report.html").read_text()
        self.assertIn('id="mission"', report)
        self.assertIn("Broken", report)

    def test_fix_and_review_briefs_carry_the_mission(self):
        out = gold_out()
        with_mission(out)
        self.assertIn("Must never: An order never ships", mission_summary(out))

    def test_report_without_mission_says_so(self):
        out = gold_out()
        self.assertEqual(run(out, "render"), 0)
        self.assertIn("No mission accepted", (out / "shop.report.html").read_text())

    def test_old_style_sidecar_still_renders(self):
        out = gold_out()
        style = read_json(FIXTURE.parents[2] / "skill" / "statemap" / "style" / "statemap.style.json")
        del style["categories"]["mission"], style["mission_status"]
        write_json(out / "shop.style.json", style)
        with_mission(out)
        self.assertEqual(run(out, "render"), 0)


def mission_summary(out):
    from smlib.shard import mission_summary as ms
    return ms(out)


if __name__ == "__main__":
    unittest.main()
