"""Feature planning: planned fragments as an overlay, work-back anchors, milestones, design findings,
landed and drift, the feature proposal, accept, snapshots, the report and the CLI."""

import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run
from smlib import cli, delta, planning
from smlib.shard import fix_batches, verify_batches
from smlib.util import read_json, write_json
from smlib.validate import check_planned

TASKS = ROOT / "evals" / "fixtures" / "tasks"
GOLD = read_json(TASKS / "plans" / "archive-task.json")
FLAWED = read_json(TASKS / "plans" / "archive-task-flawed.json")
BOARD_FRAG = "tasks__board.py.json"


def tasks_out(plans=("archive-task",)) -> Path:
    """A fresh output folder with the tasks fixture built, its mission bound and the named plans in planned/."""
    out = Path(tempfile.mkdtemp(prefix="statemap-plan-test-"))
    assert run(out, "init", str(TASKS / "repo"), "--name", "tasks", "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    (out / "planned").mkdir()
    for frag in (TASKS / "gold" / "fragments").glob("*.json"):
        shutil.copy(frag, out / "fragments" / frag.name)
    for name in ("mission.json", "expectations.json"):
        shutil.copy(TASKS / name, out / name)
    for pid in plans:
        shutil.copy(TASKS / "plans" / f"{pid}.json", out / "planned" / f"{pid}.json")
    assert run(out, "build") == 0
    assert run(out, "analyse") == 0
    return out


def model_of(out: Path) -> dict:
    m = read_json(out / "tasks.statemap.json")
    planning.mission.attach(m, out)
    return m


def plans_of(out: Path) -> dict:
    return {p["id"]: p for p in read_json(out / "tasks.statemap.json")["plans"]["plans"]}


def capture(out: Path, *argv: str) -> tuple[int, str]:
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(["--out", str(out), *argv])
    return code, sink.getvalue()


class Schema(unittest.TestCase):
    def test_fixture_plans_are_valid(self):
        self.assertEqual(check_planned(GOLD), [])
        self.assertEqual(check_planned(FLAWED), [])

    def test_every_element_is_marked_planned(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"][0].pop("planned")
        self.assertTrue(any("missing required 'planned'" in e for e in check_planned(p)))

    def test_machine_is_new_or_extends(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["planned"] = True
        self.assertTrue(any("not both" in e for e in check_planned(p)))

    def test_new_machine_refs_must_be_its_own(self):
        p = copy.deepcopy(GOLD)
        p["machines"] = [{"id": "tasks.share:Invite", "planned": True, "layer": "workflow", "kind": "workflow",
                          "initial": ["idle"], "states": [{"id": "idle", "kind": "initial", "planned": True}],
                          "transitions": [{"id": "send", "from": "idle", "to": "sent", "event": "send", "planned": True}]}]
        self.assertTrue(any("'sent' is not in its states" in e for e in check_planned(p)))

    def test_secret_values_refused(self):
        p = copy.deepcopy(GOLD)
        p["notes"] = ["api_key = 'abcd1234efgh5678'"]
        self.assertTrue(any("secret" in e for e in check_planned(p)))

    def test_accepted_only_by_the_command(self):
        p = dict(copy.deepcopy(GOLD), status="accepted")
        self.assertTrue(any("plan accept" in e for e in check_planned(p)))


class AgainstModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def errs(self, plan):
        return " | ".join(planning.model_errors(plan, self.model, self.model.get("mission"), None))

    def test_gold_fits(self):
        self.assertEqual(self.errs(GOLD), "")

    def test_unknown_names_refused(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["id"] = "tasks.board:Nothing"
        p["anchor"] = "tasks.board:Task@nowhere"
        p["capability"] = "fly"
        p["constraints"] = [{"invariant": "no-such", "how": "-"}]
        e = self.errs(p)
        for needle in ("not in the model", "anchor", "'fly' is not in the mission", "'no-such'"):
            self.assertIn(needle, e)

    def test_workback_needs_an_anchor(self):
        p = copy.deepcopy(GOLD)
        p.pop("anchor")
        self.assertIn("needs an anchor", self.errs(p))

    def test_extension_refs_must_exist(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"][0]["from"] = "limbo"
        self.assertIn("'limbo' is neither planned nor in the model", self.errs(p))


class Anchors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def test_reached_states_skip_entry_from_unreached(self):
        reached = planning.reached_states(self.model)
        self.assertIn(("tasks.board:Task", "done"), reached)
        # `restore` is an entry route out of `archived`, but nothing moves a task into it.
        self.assertNotIn(("tasks.board:Task", "archived"), reached)

    def test_workback_target_and_nearest_anchor(self):
        targets = planning.workback_targets(self.model)
        self.assertEqual([t["capability"] for t in targets], ["archive-task"])
        t = targets[0]
        self.assertEqual(t["goal"], "tasks.board:Task@archived")
        self.assertTrue(t["goal_in_model"])
        first = t["anchors"][0]
        self.assertEqual(first["anchor"], "tasks.board:Task@done")
        self.assertEqual(first["landing"], "tasks.board:Task@archived")
        self.assertEqual(first["confidence"], "high")

    def test_backward_search_follows_existing_hops(self):
        # Goal `done`: existing hops lead there from `open`, which the code reaches, so it is reachable.
        res = planning.anchors(self.model, "tasks.board:Task@done")
        self.assertTrue(res["reachable"])
        self.assertEqual(res["anchors"], [])

    def test_goal_not_in_model_ranks_by_words(self):
        res = planning.anchors(self.model, None, "share a finished task")
        self.assertFalse(res["goal_in_model"])
        self.assertTrue(res["anchors"])
        self.assertTrue(all(a["landing"] is None for a in res["anchors"]))


class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def test_two_milestones_by_distance(self):
        lay = planning.plan_layout(GOLD, self.model)
        self.assertEqual(lay["milestones"], 2)
        at = {e["ref"]: e for e in lay["elements"]}
        self.assertEqual(at["tasks.board:Task@archiving"]["milestone"], 1)
        self.assertEqual(at["tasks.board:Task#archive"]["milestone"], 1)
        self.assertEqual(at["tasks.board:Task#cancel_archive"]["milestone"], 1)
        self.assertEqual(at["tasks.board:Task#archive_settled"]["milestone"], 2)
        self.assertEqual(at["tasks.board:Task#archive"]["confidence"], "high")
        self.assertEqual(at["tasks.board:Task#archive_settled"]["confidence"], "medium")

    def test_unconnected_element_is_an_orphan(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["states"].append({"id": "floating", "kind": "normal", "planned": True})
        p["machines"][0]["transitions"].append({"id": "drift_off", "from": "floating", "to": "done", "event": "x",
                                                 "planned": True})
        lay = planning.plan_layout(p, self.model)
        at = {e["ref"]: e for e in lay["elements"]}
        self.assertTrue(at["tasks.board:Task@floating"]["orphan"])
        self.assertEqual(at["tasks.board:Task@floating"]["confidence"], "low")

    def test_frozen_numbers_win(self):
        p = dict(copy.deepcopy(GOLD), milestones={"tasks.board:Task#archive_settled": 3})
        lay = planning.plan_layout(p, self.model)
        self.assertEqual(lay["milestones"], 3)


class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def test_tags_and_leaves_the_real_model_alone(self):
        before = json.dumps(self.model, sort_keys=True)
        lay = planning.plan_layout(GOLD, self.model)
        ov = planning.overlay(self.model, [(GOLD, lay, 2)])
        self.assertEqual(json.dumps(self.model, sort_keys=True), before)
        task = next(m for m in ov["machines"] if m["id"] == "tasks.board:Task")
        archive = next(t for t in task["transitions"] if t["id"] == "archive")
        self.assertEqual(archive["planned"], "archive-task")
        self.assertEqual(archive["sources"], ["planned"])
        self.assertEqual(archive["milestone"], 1)
        state = next(s for s in task["states"] if s["id"] == "archiving")
        self.assertEqual(state["planned"], "archive-task")
        self.assertIn("http:POST /tasks/<tid>/archive", ov["events"])

    def test_milestone_cut(self):
        lay = planning.plan_layout(GOLD, self.model)
        ov = planning.overlay(self.model, [(GOLD, lay, 1)])
        task = next(m for m in ov["machines"] if m["id"] == "tasks.board:Task")
        self.assertNotIn("archive_settled", {t["id"] for t in task["transitions"]})

    def test_provisional_reach_for_an_absent_capability(self):
        model = copy.deepcopy(self.model)
        model["expectations"] = [dict(e, kind="absent", reason="searched", to=None) if e["for"] == "archive-task" else e
                                 for e in model["expectations"]]
        for e in model["expectations"]:
            if e.get("to") is None:
                e.pop("to")
        lay = planning.plan_layout(GOLD, model)
        ov = planning.overlay(model, [(GOLD, lay, 2)])
        mine = [e for e in ov["expectations"] if e["for"] == "archive-task"]
        self.assertEqual([e["kind"] for e in mine], ["reach"])
        self.assertEqual(mine[0]["to"], GOLD["goal"])


class Evaluate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(("archive-task", "archive-task-flawed"))
        cls.plans = plans_of(cls.out)
        cls.model = read_json(cls.out / "tasks.statemap.json")

    def test_gold_two_ready_milestones_no_design_findings(self):
        p = self.plans["archive-task"]
        self.assertEqual([m["status"] for m in p["milestones"]], ["ready", "ready"])
        self.assertEqual(p["design_findings"], [])
        self.assertEqual(p["milestones"][0]["moves_to_met"], [])
        self.assertEqual(p["milestones"][1]["moves_to_met"], ["archive-task"])
        self.assertEqual(p["confidence"], "medium")
        resolved = {f["check"] for f in self.model["findings"] if f["id"] in p["milestones"][1]["resolves"]}
        self.assertEqual(resolved, {"mission-capability", "unreachable-state"})

    def test_flawed_plan_is_caught(self):
        p = self.plans["archive-task-flawed"]
        checks = {f["check"] for f in p["design_findings"]}
        self.assertEqual(checks, {"dead-end-state", "mission-invariant", "plan-drops-experience", "plan-goal-unreached"})
        self.assertEqual([m["status"] for m in p["milestones"]], ["blocked", "waiting"])
        for f in p["design_findings"]:
            self.assertEqual(f["category"], "design")
            self.assertEqual(f["source"], "design")
            self.assertTrue(f["id"].startswith("D-"))
        dead = next(f for f in p["design_findings"] if f["check"] == "dead-end-state")
        self.assertEqual(dead["check_category"], "missing-state")
        self.assertEqual(dead["milestones"], [2])

    def test_design_findings_never_reach_verifiers_or_fixers(self):
        self.assertFalse(any(f["category"] == "design" for f in self.model["findings"]))
        self.assertTrue(any(p["design_findings"] for p in self.plans.values()))
        real = {f["id"] for f in self.model["findings"]}
        batched = [f for b in verify_batches(self.model) + fix_batches(self.model) for f in b]
        self.assertTrue(batched)
        self.assertTrue(all(f["id"] in real and f["category"] != "design" for f in batched))

    def test_proposals_are_not_combined(self):
        self.assertEqual(self.model["plans"]["combined"]["plans"], [])


class Experience(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def evaluate(self, plan):
        return planning.evaluate_plan(plan, self.model, planning.reached_states(self.model), None)

    def test_changing_a_bound_transition_needs_keeps(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"].append({"id": "reopen", "from": "done", "to": "open", "event": "reopen",
                                                 "channel": "http", "entry": True, "auth": ["admin"],
                                                 "planned": True, "change": True})
        checks = {f["check"] for f in self.evaluate(p)["design_findings"]}
        self.assertIn("plan-drops-experience", checks)
        p["keeps_experience"] = ["second-chance"]
        checks = {f["check"] for f in self.evaluate(p)["design_findings"]}
        self.assertNotIn("plan-drops-experience", checks)

    def test_making_it_unreachable_is_caught(self):
        p = copy.deepcopy(GOLD)
        p["removes"] = ["tasks.board:Task@done"]
        checks = {f["check"] for f in self.evaluate(p)["design_findings"]}
        self.assertIn("plan-drops-experience", checks)


class LandedAndDrift(unittest.TestCase):
    def build_with(self, extra_states, extra_transitions):
        out = tasks_out(("archive-task",))
        frag = read_json(out / "fragments" / BOARD_FRAG)
        task = frag["machines"][0]
        ev = task["transitions"][0]["evidence"]
        task["states"] += [dict(s, evidence=ev) for s in extra_states]
        task["transitions"] += [dict(t, source="observed", confidence="high", evidence=ev) for t in extra_transitions]
        write_json(out / "fragments" / BOARD_FRAG, frag)
        assert run(out, "build") == 0
        return out, {e["ref"]: e for e in plans_of(out)["archive-task"]["elements"]}

    def test_landed(self):
        out, els = self.build_with(
            [{"id": "archiving", "kind": "wait"}],
            [{"id": "archive", "from": "done", "to": "archiving", "event": "POST /tasks/<tid>/archive",
              "channel": "http", "entry": True, "auth": ["user"]},
             {"id": "undo_archive", "from": "archiving", "to": "done", "event": "POST /tasks/<tid>/archive/cancel",
              "channel": "http", "entry": True, "auth": ["user"]}])
        self.assertEqual(els["tasks.board:Task@archiving"]["status"], "landed")
        self.assertEqual(els["tasks.board:Task#archive"]["status"], "landed")
        self.assertEqual(els["tasks.board:Task#cancel_archive"]["status"], "landed")
        self.assertIn("undo_archive", els["tasks.board:Task#cancel_archive"]["detail"])
        self.assertEqual(els["tasks.board:Task#archive_settled"]["status"], "pending")
        p = plans_of(out)["archive-task"]
        self.assertEqual(p["milestones"][0]["status"], "landed")
        self.assertEqual(p["counts"], {"pending": 1, "landed": 3, "drift": 0})

    def test_drift(self):
        _out, els = self.build_with(
            [{"id": "archiving", "kind": "normal"}],
            [{"id": "archive", "from": "done", "to": "archived", "event": "POST /tasks/<tid>/archive",
              "channel": "http", "entry": True}])
        self.assertEqual(els["tasks.board:Task@archiving"]["status"], "drift")
        self.assertEqual(els["tasks.board:Task#archive"]["status"], "drift")
        self.assertIn("`archived` in the code", els["tasks.board:Task#archive"]["detail"])
        self.assertIn("checks nothing", els["tasks.board:Task#archive"]["detail"])


class FeatureAndAccept(unittest.TestCase):
    def test_feature_is_a_proposal_with_a_brief(self):
        out = tasks_out(())
        code, text = capture(out, "plan", "feature", "share-task", "A person shares a task with a teammate",
                             "--actor", "person")
        self.assertEqual(code, 0)
        proposed = read_json(out / "mission.proposed.json")
        cap = next(c for c in proposed["capabilities"] if c["id"] == "share-task")
        self.assertEqual((cap["priority"], cap["planned"]), ("must", True))
        self.assertNotIn("share-task", {c["id"] for c in read_json(out / "mission.json")["capabilities"]})
        brief = (out / "briefs" / "plan-feature-share-task.md").read_text(encoding="utf-8")
        self.assertIn("never-archive-unseen", brief)
        self.assertIn("second-chance", brief)
        self.assertIn(str(out / "planned" / "share-task.json"), brief)
        self.assertNotIn("{{", brief)
        self.assertEqual(run(out, "plan", "feature", "share-task", "again"), 2)
        self.assertEqual(run(out, "plan", "feature", "Bad Id", "x"), 2)

    def test_accept_needs_the_capability_accepted(self):
        out = tasks_out(())
        assert run(out, "plan", "feature", "share-task", "A person shares a task") == 0
        plan = copy.deepcopy(GOLD)
        plan.update(id="share-task", kind="feature", capability="share-task", goal="tasks.board:Task@shared")
        plan["machines"][0]["states"] = [{"id": "shared", "kind": "normal", "planned": True}]
        plan["machines"][0]["transitions"] = [
            {"id": "share", "from": "open", "to": "shared", "event": "POST /share", "channel": "http", "entry": True,
             "auth": ["user"], "planned": True},
            {"id": "unshare", "from": "shared", "to": "open", "event": "POST /unshare", "channel": "http",
             "entry": True, "auth": ["user"], "planned": True}]
        plan["questions"] = []
        write_json(out / "planned" / "share-task.json", plan)
        code, text = capture(out, "plan", "status")
        self.assertIn("PROPOSAL", text)
        self.assertIn("moves to met: share-task", text)
        self.assertEqual(run(out, "plan", "accept", "share-task"), 2)  # capability only proposed
        assert run(out, "mission", "accept") == 0
        assert run(out, "build") == 0
        self.assertEqual(run(out, "plan", "accept", "share-task"), 0)
        doc = read_json(out / "planned" / "share-task.json")
        self.assertEqual(doc["status"], "accepted")
        self.assertEqual(doc["milestones"], {"tasks.board:Task@shared": 1, "tasks.board:Task#share": 1,
                                             "tasks.board:Task#unshare": 1})

    def test_two_accepted_plans_are_checked_together(self):
        out = tasks_out(("archive-task",))
        assert run(out, "plan", "accept", "archive-task") == 0
        other = copy.deepcopy(GOLD)
        other.update(id="archive-fast")
        other["machines"][0]["states"] = []
        other["machines"][0]["transitions"] = [
            {"id": "archive_now", "from": "done", "to": "archived", "event": "POST /archive-now", "channel": "http",
             "entry": True, "auth": ["user"], "planned": True}]
        other["questions"] = []
        write_json(out / "planned" / "archive-fast.json", other)
        assert run(out, "plan", "accept", "archive-fast") == 0
        comb = read_json(out / "tasks.statemap.json")["plans"]["combined"]
        self.assertEqual(comb["plans"], ["archive-fast", "archive-task"])
        self.assertNotIn("plan-clash", {f["check"] for f in comb["design_findings"]})

    def test_two_accepted_plans_with_one_id_clash(self):
        out = tasks_out(("archive-task",))
        assert run(out, "plan", "accept", "archive-task") == 0
        other = copy.deepcopy(GOLD)
        other.update(id="archive-direct", questions=[])
        other["machines"][0]["states"] = []
        other["machines"][0]["transitions"] = [
            {"id": "archive", "from": "open", "to": "archived", "event": "nightly", "channel": "cron",
             "entry": True, "planned": True}]
        write_json(out / "planned" / "archive-direct.json", other)
        assert run(out, "plan", "accept", "archive-direct") == 0
        comb = read_json(out / "tasks.statemap.json")["plans"]["combined"]
        clash = [f for f in comb["design_findings"] if f["check"] == "plan-clash"]
        self.assertEqual(len(clash), 1)
        self.assertIn("tasks.board:Task#archive", clash[0]["message"])


class Workback(unittest.TestCase):
    def test_workback_writes_a_brief(self):
        out = tasks_out(())
        code, text = capture(out, "plan", "workback")
        self.assertEqual(code, 0)
        self.assertIn("anchor `tasks.board:Task@done`", text)
        brief = (out / "briefs" / "plan-workback-archive-task.md").read_text(encoding="utf-8")
        self.assertIn("tasks.board:Task@archived", brief)
        self.assertIn("never-archive-unseen", brief)
        self.assertNotIn("{{", brief)
        self.assertEqual(run(out, "plan", "workback", "add-task"), 2)  # met: nothing to work back

    def test_dispatch_lists_unplanned_and_waiting(self):
        out = tasks_out(())
        _code, text = capture(out, "plan")
        self.assertIn("work-back plan (optional", text)
        shutil.copy(TASKS / "plans" / "archive-task.json", out / "planned" / "archive-task.json")
        _code, text = capture(out, "plan")
        self.assertIn("plans waiting for a person's yes: archive-task", text)
        self.assertNotIn("work-back plan (optional", text)


class Cli(unittest.TestCase):
    def test_validate_planned(self):
        out = tasks_out(("archive-task",))
        self.assertEqual(run(out, "validate", "--planned"), 0)
        bad = copy.deepcopy(GOLD)
        bad["goal"] = "tasks.board:Task@nowhere"
        write_json(out / "planned" / "archive-task.json", bad)
        self.assertEqual(run(out, "validate", "--planned"), 1)
        (out / "planned" / "broken.json").write_text("{", encoding="utf-8")
        code, text = capture(out, "validate", "--planned")
        self.assertEqual(code, 1)
        self.assertIn("cannot read it as JSON", text)

    def test_unusable_plan_is_reported_not_fatal(self):
        out = tasks_out(())
        (out / "planned" / "broken.json").write_text("{", encoding="utf-8")
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(read_json(out / "tasks.statemap.json")["plans"]["unusable"][0]["file"], "broken.json")

    def test_with_planned_writes_the_overlay(self):
        out = tasks_out(("archive-task",))
        self.assertEqual(run(out, "build", "--with-planned"), 0)
        ov = read_json(out / "tasks.planned.statemap.json")
        self.assertEqual(ov["bundle_role"], "planned-overlay")
        self.assertEqual(ov["plans_applied"], ["archive-task"])
        task = next(m for m in ov["machines"] if m["id"] == "tasks.board:Task")
        self.assertIn("archived", {t["to"] for t in task["transitions"] if t.get("planned")})

    def test_no_plans_no_section(self):
        out = tasks_out(())
        self.assertNotIn("plans", read_json(out / "tasks.statemap.json"))


class ReportAndHistory(unittest.TestCase):
    def test_report_tasks_and_diff(self):
        out = tasks_out(("archive-task", "archive-task-flawed"))
        assert run(out, "finish") == 0
        html = (out / "tasks.report.html").read_text(encoding="utf-8")
        self.assertIn('id="planned"', html)
        self.assertIn('id="plan-archive-task-flawed"', html)
        self.assertIn("plan-drops-experience", html)
        tasks = (out / "tasks.tasks.md").read_text(encoding="utf-8")
        self.assertIn("2 planned feature(s) with 4 design finding(s)", tasks)
        self.assertNotIn("plan-drops-experience", tasks)
        snap = delta.latest_snapshot(out)
        self.assertEqual(snap["plans"]["archive-task"]["milestones"], {"1": "ready", "2": "ready"})
        # The code lands milestone 1: the next scan shows the progress.
        frag = read_json(out / "fragments" / BOARD_FRAG)
        task = frag["machines"][0]
        ev = task["transitions"][0]["evidence"]
        task["states"].append({"id": "archiving", "kind": "wait", "evidence": ev})
        task["transitions"] += [
            {"id": "archive", "from": "done", "to": "archiving", "event": "POST /tasks/<tid>/archive",
             "channel": "http", "entry": True, "auth": ["user"], "source": "observed", "confidence": "high", "evidence": ev},
            {"id": "cancel_archive", "from": "archiving", "to": "done", "event": "POST /tasks/<tid>/archive/cancel",
             "channel": "http", "entry": True, "auth": ["user"], "source": "observed", "confidence": "high", "evidence": ev}]
        write_json(out / "fragments" / BOARD_FRAG, frag)
        assert run(out, "finish") == 0
        d = delta.current_diff(out)
        row = next(r for r in d["plans"] if r["id"] == "archive-task")
        self.assertIn("m1 ready", row["was"])
        self.assertIn("m1 landed", row["now"])
        self.assertIn("3 of 4 landed", row["now"])
        self.assertTrue(any("Planned features changed" in line for line in delta.text_report(d)))


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(unittest.TestCase):
    """Cases a review found the first version got wrong."""

    @classmethod
    def setUpClass(cls):
        cls.out = tasks_out(())
        cls.model = model_of(cls.out)

    def evaluate(self, plan, model=None):
        model = model or self.model
        return planning.evaluate_plan(plan, model, planning.reached_states(model), None)

    def with_real(self, states=(), transitions=()):
        from smlib.model import build_events
        m = copy.deepcopy(self.model)
        task = next(x for x in m["machines"] if x["id"] == "tasks.board:Task")
        ev = task["transitions"][0]["evidence"]
        task["states"] += [dict(s, evidence=ev) for s in states]
        task["transitions"] += [dict(t, evidence=ev, sources=["observed"], confidence="high") for t in transitions]
        m["events"] = build_events([x for x in m["machines"] if not x.get("generated")])
        m.pop("_mission_eval", None)
        return m

    def test_a_chain_is_not_blocked_by_its_own_next_hop(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"] = [t for t in p["machines"][0]["transitions"] if t["id"] != "cancel_archive"]
        r = self.evaluate(p)
        self.assertEqual([m["status"] for m in r["milestones"]], ["ready", "ready"])
        self.assertEqual(r["design_findings"], [])
        self.assertTrue(r["milestones"][0]["interim"])

    def test_a_parallel_route_is_not_taken_for_the_code(self):
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"].append(
            {"id": "force_reopen", "from": "done", "to": "open", "event": "POST /admin/reopen", "channel": "http",
             "entry": True, "auth": ["admin"], "planned": True})
        els = {e["ref"]: e for e in self.evaluate(p)["elements"]}
        self.assertEqual(els["tasks.board:Task#force_reopen"]["status"], "pending")

    def test_a_change_is_landed_only_when_the_code_has_all_of_it(self):
        p = copy.deepcopy(GOLD)
        real = next(t for x in self.model["machines"] if x["id"] == "tasks.board:Task"
                    for t in x["transitions"] if t["id"] == "complete")
        p["machines"][0]["transitions"].append(
            dict({k: real[k] for k in ("id", "from", "to", "event") if k in real}, planned=True, change=True,
                 emits=[{"event": "task.done", "channel": "queue"}]))
        els = {e["ref"]: e for e in self.evaluate(p)["elements"]}
        self.assertEqual(els["tasks.board:Task#complete"]["status"], "pending")
        self.assertIn("queue:task.done", els["tasks.board:Task#complete"]["detail"])

    def test_breaking_a_broken_invariant_further_is_caught(self):
        m = self.with_real(transitions=[{"id": "legacy_archive", "from": "done", "to": "archived",
                                         "event": "POST /legacy", "channel": "http", "entry": True}])
        p = copy.deepcopy(GOLD)
        p["machines"][0]["transitions"].append({"id": "auto_archive", "from": "open", "to": "archived",
                                                "event": "nightly", "channel": "cron", "entry": True, "planned": True})
        self.assertIn("mission-invariant", {f["check"] for f in self.evaluate(p, m)["design_findings"]})
        self.assertNotIn("mission-invariant", {f["check"] for f in self.evaluate(copy.deepcopy(GOLD), m)["design_findings"]})

    def test_a_real_hop_carries_the_plan_on(self):
        m = self.with_real(states=[{"id": "purged", "kind": "normal"}],
                           transitions=[{"id": "purge", "from": "archived", "to": "purged", "event": "purge",
                                         "channel": "internal"}])
        p = copy.deepcopy(GOLD)
        p["machines"][0]["states"] = [{"id": "gone", "kind": "terminal", "planned": True}]
        p["machines"][0]["transitions"] = [
            {"id": "archive", "from": "done", "to": "archived", "event": "POST /a", "channel": "http", "entry": True,
             "auth": ["user"], "planned": True},
            {"id": "forget", "from": "purged", "to": "gone", "event": "forget", "channel": "internal", "planned": True}]
        r = self.evaluate(p, m)
        self.assertNotIn("plan-orphan", {f["check"] for f in r["design_findings"]})
        self.assertFalse(any(e["orphan"] for e in r["elements"]))

    def test_removing_something_that_is_not_there_is_refused(self):
        p = copy.deepcopy(GOLD)
        p["removes"] = ["tasks.board:Task#reopn"]
        errors = planning.model_errors(p, self.model, self.model.get("mission"), None)
        self.assertTrue(any("reopn" in e for e in errors))

    def test_a_hand_edited_mission_wins_over_a_stale_proposal(self):
        import os
        out = tasks_out(())
        stale = read_json(out / "mission.json")
        write_json(out / "mission.proposed.json", stale)
        os.utime(out / "mission.proposed.json", (1, 1))
        edited = copy.deepcopy(stale)
        edited["invariants"].append({"id": "hand-edit", "text": "Added by hand.", "severity": "medium"})
        write_json(out / "mission.json", edited)
        planning.add_feature(out, "export-tasks", "A person can export their tasks.")
        ids = {i["id"] for i in read_json(out / "mission.proposed.json")["invariants"]}
        self.assertIn("hand-edit", ids)
