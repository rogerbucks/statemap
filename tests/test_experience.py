"""The diverge lane: the mission's experience block, the experience checks, the simplify
guard, and the opportunities pass (records, report, promotion, plan)."""

import copy
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import FIXTURE, ROOT, gold_out, machine, model, run
from smlib import cli, opportunities, simplify  # noqa: F401  (register their checks)
from smlib.checks import run_checks
from smlib.util import read_json, write_json
from smlib.validate import check_mission, check_opportunities

NOTES = ROOT / "evals" / "fixtures" / "notes"
SHOP_MISSION = read_json(FIXTURE / "mission.json")
PLANTED = {
    ("ui-async-feedback", "save"), ("ui-no-empty-state", "notes_list"), ("ui-dead-end-screen", "sync_error"),
    ("ui-destructive-unconfirmed", "delete_note"), ("ui-friction", "capability:share-note"),
}


def notes_out(mission=True):
    out = Path(tempfile.mkdtemp(prefix="statemap-notes-"))
    assert run(out, "init", str(NOTES / "repo"), "--name", "notes", "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    for f in (NOTES / "gold" / "fragments").glob("*.json"):
        shutil.copy(f, out / "fragments" / f.name)
    if mission:
        shutil.copy(NOTES / "mission.json", out / "mission.json")
        shutil.copy(NOTES / "expectations.json", out / "expectations.json")
    assert run(out, "validate") == 0
    assert run(out, "build") == 0
    assert run(out, "analyse") == 0
    return out


def findings(out, name="notes"):
    return read_json(out / f"{name}.statemap.json")["findings"]


def ui(mid, states, transitions, **kw):
    return machine(mid, states, transitions, layer="workflow", kind="ui", **kw)


def checks_of(m, check, **extra):
    return [f for f in run_checks(model(*m, **extra) if isinstance(m, list) else model(m, **extra)) if f["check"] == check]


START = {"id": "start", "kind": "initial"}


# ---------- the mission's experience block ----------

class MissionExperience(unittest.TestCase):
    def test_existing_missions_without_it_stay_valid(self):
        self.assertEqual(check_mission(SHOP_MISSION, ["anonymous", "user", "admin", "system"]), [])

    def test_fixture_mission_with_experience_is_valid(self):
        self.assertEqual(check_mission(read_json(NOTES / "mission.json"), ["anonymous", "user", "admin"]), [])

    def test_derived_item_without_evidence_is_refused(self):
        m = copy.deepcopy(read_json(NOTES / "mission.json"))
        m["source"] = "derived"
        del m["experience"]["qualities"][0]["evidence"]
        errors = check_mission(m)
        self.assertTrue(any("needs evidence" in e and "questions" in e for e in errors), errors)
        m["source"] = "stated"  # a person may state taste without citing the repo
        self.assertEqual(check_mission(m), [])

    def test_ids_are_unique_across_experience_and_the_rest(self):
        m = copy.deepcopy(read_json(NOTES / "mission.json"))
        m["experience"]["delight"] = [{"id": "share-note", "text": "x"}]
        self.assertTrue(any("used twice" in e for e in check_mission(m)))

    def test_bad_bind_ref_and_unknown_section(self):
        m = copy.deepcopy(read_json(NOTES / "mission.json"))
        m["experience"]["signature_moments"][0]["binds"] = ["no-separator"]
        self.assertTrue(check_mission(m))
        m = copy.deepcopy(read_json(NOTES / "mission.json"))
        m["experience"]["vibes"] = []
        self.assertTrue(check_mission(m))

    def test_mission_check_refuses_binds_not_in_the_model(self):
        out = notes_out()
        m = read_json(NOTES / "mission.json")
        m["experience"]["signature_moments"][0]["binds"] = ["web.screens:NotesApp@nowhere"]
        write_json(out / "mission.proposed.json", m)
        self.assertEqual(run(out, "mission", "check"), 1)

    def test_briefs_and_report_carry_it(self):
        out = notes_out()
        from smlib.shard import mission_summary
        text = mission_summary(out)
        self.assertIn("Signature moment [shared-moment]", text)
        self.assertIn("keep: carried by web.screens:NotesApp@shared", text)
        self.assertEqual(run(out, "render"), 0)
        self.assertIn("Experience: how it should feel", (out / "notes.report.html").read_text())

    def test_digest_lists_ui_and_copy_files(self):
        out = notes_out(mission=False)
        self.assertEqual(run(out, "mission", "derive"), 0)
        digest = (out / "mission-digest.md").read_text()
        self.assertIn("UI and copy files", digest)
        self.assertIn("web/src/screens/NotesApp.tsx", digest)
        self.assertIn("Never invent taste", (out / "briefs" / "mission-derive.md").read_text())


# ---------- simplify never merges what an experience item is bound to ----------

class SimplifyGuard(unittest.TestCase):
    def pair(self):
        moves = lambda s: [{"from": s, "event": "ok", "to": "z"}, {"from": s, "event": "no", "to": "x"}]  # noqa: E731
        return machine("m", [{"id": "a", "kind": "initial"}, "p", "q", {"id": "z", "kind": "terminal"},
                             {"id": "x", "kind": "error"}],
                       [{"from": "a", "event": "go", "to": "p"}, {"from": "a", "event": "go2", "to": "q"}]
                       + moves("p") + moves("q"))

    def bound(self, *refs):
        ms = copy.deepcopy(SHOP_MISSION)
        ms["experience"] = {"signature_moments": [{"id": "moment", "text": "the celebration", "binds": list(refs)}]}
        return ms

    def test_equivalent_states_bound_to_a_moment_are_not_proposed(self):
        m = self.pair()
        self.assertEqual(len([f for f in run_checks(model(m)) if f["check"] == "equivalent-states"]), 1)
        found = [f for f in run_checks(model(m, mission=self.bound("m@q"))) if f["check"] == "equivalent-states"]
        self.assertEqual(found, [])

    def test_duplicate_transitions_and_machines_bound_are_not_proposed(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "z", "kind": "terminal"}],
                    [{"id": "t1", "from": "a", "event": "go", "to": "z", "action": "save"},
                     {"id": "t2", "from": "a", "event": "go", "to": "z", "action": "save"}])
        self.assertEqual(len(checks_of(m, "duplicate-transition")), 1)
        self.assertEqual(checks_of(m, "duplicate-transition", mission=self.bound("m#t2")), [])

        def flow(mid):
            return machine(mid, [{"id": "a", "kind": "initial"}, "b", "c", {"id": "d", "kind": "terminal"}],
                           [{"from": "a", "event": "start", "to": "b"}, {"from": "b", "event": "work", "to": "c"},
                            {"from": "c", "event": "finish", "to": "d"}])
        self.assertEqual(len(checks_of([flow("x:one"), flow("y:two")], "duplicate-machine")), 1)
        self.assertEqual(checks_of([flow("x:one"), flow("y:two")], "duplicate-machine", mission=self.bound("y:two@c")), [])

    def test_pass_proposal_touching_a_bound_state_is_held_out_of_fixes(self):
        m = self.pair()
        m["states"][2]["evidence"] = [{"file": "app.py", "line": 40}]
        prop = {"kind": "duplicate-logic", "summary": "q repeats p", "how": "merge q into p", "keeps_behaviour": True,
                "evidence": [{"file": "app.py", "line": 41}], "component": "c", "covers": {}}
        mod = model(m, mission=self.bound("m@q"), simplify_proposals=[prop])
        f = next(f for f in run_checks(mod) if f["check"] == "simplify-proposal")
        self.assertEqual(f["protected_by"], "moment")
        self.assertEqual(f["severity"], "info")
        self.assertIn("Held", f["message"])
        from smlib.shard import fix_batches
        f["status"] = "confirmed"
        self.assertEqual(fix_batches({"findings": [f]}), [])


# ---------- the experience checks, unit by unit ----------

class ExperienceChecks(unittest.TestCase):
    def test_only_ui_machines_are_checked(self):
        m = machine("svc", [START, "items_list"], [{"from": "start", "event": "delete", "to": "items_list"}],
                    kind="workflow", layer="workflow")
        self.assertEqual([f for f in run_checks(model(m)) if f["category"] == "experience"], [])

    def test_async_step_needs_loading_error_and_result(self):
        api = machine("api", [{"id": "i", "kind": "initial"}],
                      [{"id": "call", "from": "i", "event": "POST /x", "to": "i", "channel": "http", "can_fail": True}])
        bad = ui("form", [START, "form"], [{"id": "send", "from": "form", "event": "send", "to": "form", "channel": "ui",
                                            "emits": [{"channel": "http", "event": "POST /x"}]},
                                           {"from": "start", "event": "open", "to": "form", "channel": "ui"}])
        events = {"http:POST /x": {"emitters": [{"machine": "form", "transition": "send"}],
                                   "consumers": [{"machine": "api", "transition": "call"}]}}
        f = [x for x in run_checks(model(bad, api, events=events)) if x["check"] == "ui-async-feedback"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "medium")
        for part in ("loading state", "error feedback", "success confirmation"):
            self.assertIn(part, f[0]["message"])

    def test_sync_step_that_cannot_fail_is_quiet(self):
        m = ui("u", [START, "next"], [{"from": "start", "event": "go", "to": "next", "channel": "ui"},
                                      {"from": "next", "event": "back", "to": "start", "channel": "ui"}])
        self.assertEqual(checks_of(m, "ui-async-feedback"), [])

    def test_empty_state_found_by_name_or_guard(self):
        base = [{"from": "start", "event": "open", "to": "orders_list", "channel": "ui"},
                {"from": "orders_list", "event": "back", "to": "start", "channel": "ui"}]
        self.assertEqual(len(checks_of(ui("u", [START, "orders_list"], base), "ui-no-empty-state")), 1)
        guarded = [dict(base[0], guard="orders.length > 0")] + base[1:]
        self.assertEqual(checks_of(ui("u", [START, "orders_list"], guarded), "ui-no-empty-state"), [])
        self.assertEqual(checks_of(ui("u", [START, "orders_list", "no_orders"], base), "ui-no-empty-state"), [])

    def test_dead_end_screens(self):
        m = ui("u", [START, "summary_page", {"id": "oops", "kind": "error"}, {"id": "done", "kind": "terminal"}],
               [{"from": "start", "event": "go", "to": "summary_page", "channel": "ui"},
                {"from": "start", "event": "boom", "to": "oops", "channel": "ui"},
                {"from": "summary_page", "event": "tick", "to": "done"}])
        subjects = sorted(f["subject"] for f in checks_of(m, "ui-dead-end-screen"))
        self.assertEqual(subjects, ["oops", "summary_page"])

    def test_destructive_needs_confirm_or_undo(self):
        bare = [{"from": "start", "event": "deleteAccount", "to": "gone", "channel": "ui"},
                {"from": "gone", "event": "home", "to": "start", "channel": "ui"}]
        self.assertEqual(len(checks_of(ui("u", [START, "gone"], bare), "ui-destructive-unconfirmed")), 1)
        undo = bare + [{"from": "gone", "event": "undo_delete", "to": "start", "channel": "ui"}]
        self.assertEqual(checks_of(ui("u", [START, "gone"], undo), "ui-destructive-unconfirmed"), [])
        confirm = [{"from": "start", "event": "delete", "to": "are_you_sure", "channel": "ui"},
                   {"from": "are_you_sure", "event": "delete", "to": "gone", "channel": "ui"},
                   {"from": "are_you_sure", "event": "cancel", "to": "start", "channel": "ui"},
                   {"from": "gone", "event": "home", "to": "start", "channel": "ui"}]
        self.assertEqual(checks_of(ui("u", [START, "are_you_sure", "gone"], confirm), "ui-destructive-unconfirmed"), [])

    def test_friction_threshold_comes_from_config(self):
        steps = [{"id": f"s{i}", "from": f"p{i}", "event": f"next{i}", "to": f"p{i + 1}", "channel": "ui"} for i in range(4)]
        steps[0]["entry"] = True
        m = ui("u", [{"id": "p0", "kind": "initial"}] + [f"p{i}" for i in range(1, 5)], steps)
        ms = copy.deepcopy(SHOP_MISSION)
        exp = [{"id": "e", "for": "place-order", "kind": "reach", "to": "u@p4"}]
        self.assertEqual(checks_of(m, "ui-friction", mission=ms, expectations=exp), [])
        f = checks_of(m, "ui-friction", mission=ms, expectations=exp, experience_settings={"max_user_steps": 3})
        self.assertEqual(len(f), 1)
        self.assertIn("4 user steps", f[0]["message"])
        self.assertEqual(f[0]["path"], [f"u#s{i}" for i in range(4)])


# ---------- the UI fixture: every planted gap, nothing else ----------

class NotesFixture(unittest.TestCase):
    def test_planted_gaps_are_found_and_nothing_else(self):
        out = notes_out()
        found = {(f["check"], f["subject"]) for f in findings(out)}
        self.assertEqual(found, PLANTED)
        self.assertEqual(run(out, "eval", str(NOTES / "expected.json")), 0)

    def test_gold_hashes_are_current(self):
        import hashlib
        for path in (NOTES / "gold" / "fragments").glob("*.json"):
            frag = read_json(path)
            self.assertEqual(frag["sha256"], hashlib.sha256((NOTES / "repo" / frag["file"]).read_bytes()).hexdigest(),
                             f"{path.name} is stale: run `make gold`")


# ---------- the opportunities pass ----------

def record(component="screens", **over):
    opp = {"kind": "new-moment", "title": "Celebrate the first share", "idea": "Show who can now read the note.",
           "rationale": "Serves the shared moment.", "evidence": [{"file": "web/src/screens/NotesApp.tsx", "line": 64}],
           "effort": "small", "risk": "low", "serves": ["shared-moment"]}
    opp.update(over)
    return {"schema": "statemap.opportunity/1", "component": component,
            "covers": {"web/src/screens/NotesApp.tsx": "0" * 64}, "opportunities": [opp]}


class Opportunities(unittest.TestCase):
    def test_record_rules(self):
        self.assertEqual(check_opportunities(record()), [])
        self.assertTrue(check_opportunities(record(effort="huge")))
        self.assertTrue(any("inspired_by" in e for e in check_opportunities(record(kind="borrowed-idea"))))
        self.assertEqual(check_opportunities(record(kind="borrowed-idea", inspired_by="undo toasts in mail apps")), [])
        self.assertTrue(any("covers" in e for e in check_opportunities(record(evidence=[{"file": "other.ts", "line": 1}]))))
        bad = record()
        del bad["opportunities"][0]["rationale"]
        self.assertTrue(check_opportunities(bad))

    def test_brief_plan_validate(self):
        out = notes_out()
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(io.StringIO()):
            cli.main(["--out", str(out), "plan"])
        self.assertIn("opportunities (optional diverge lane; ideas, never fixes): api=deepest, screens=deepest",
                      buf.getvalue())
        self.assertEqual(run(out, "brief", "opportunities", "screens"), 0)
        brief = (out / "briefs" / "opportunities-screens.md").read_text()
        self.assertNotIn("{{", brief)
        self.assertIn("Signature moment [shared-moment]", brief)
        self.assertIn("ui-dead-end-screen", brief)
        self.assertIn("validate --opportunities", brief)
        self.assertEqual(run(out, "brief", "opportunities", "nope"), 2)
        (out / "opportunities").mkdir()
        write_json(out / "opportunities" / "screens.json", record(kind="other", effort="enormous"))
        self.assertEqual(run(out, "validate", "--opportunities"), 1)

    def written(self):
        out = notes_out()
        rec = record()
        h = read_json(out / "inventory.json")["files"]
        rec["covers"] = {f["path"]: f["sha256"] for f in h if f["path"].endswith("NotesApp.tsx")}
        (out / "opportunities").mkdir(exist_ok=True)
        write_json(out / "opportunities" / "screens.json", rec)
        self.assertEqual(run(out, "validate", "--opportunities"), 0)
        return out

    def test_ideas_stay_out_of_findings_tasks_and_fixes_until_promoted(self):
        out = self.written()
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(run(out, "analyse"), 0)
        before = findings(out)
        self.assertFalse(any(f["check"] == "promoted-opportunity" for f in before))
        for f in before:  # confirm everything: still no opportunity in tasks or fixes
            f["status"] = "confirmed"
        src = read_json(out / "notes.statemap.json")
        src["findings"] = before
        write_json(out / "notes.statemap.json", src)
        self.assertEqual(run(out, "tasks"), 0)
        tasks = (out / "notes.tasks.md").read_text()
        self.assertNotIn("Celebrate the first share", tasks.split("_1 opportunity")[0])
        self.assertIn("ideas, not fixes", tasks)
        from smlib.shard import fix_batches
        batch_text = str(fix_batches(read_json(out / "notes.statemap.json")))
        self.assertNotIn("Celebrate", batch_text)
        self.assertEqual(run(out, "render"), 0)
        html = (out / "notes.report.html").read_text()
        opp_html = html.split('id="opportunities"')[1].split('id="full"')[0]
        findings_html = html.split('id="working"')[1].split('id="opportunities"')[0]
        self.assertIn("Celebrate the first share", opp_html)
        self.assertIn("ideas, not defects", opp_html)
        self.assertNotIn("Celebrate", findings_html)

    def test_promote_makes_a_candidate_finding_with_source_opportunity(self):
        out = self.written()
        self.assertEqual(run(out, "build"), 0)
        oid = opportunities.load(out)[0][0]["id"]
        self.assertTrue(oid.startswith("O-"))
        self.assertEqual(run(out, "opportunity", "list"), 0)
        self.assertEqual(run(out, "opportunity", "promote", "O-nope"), 2)
        self.assertEqual(run(out, "opportunity", "promote", oid, "--note", "launch week"), 0)
        self.assertEqual(run(out, "opportunity", "promote", oid), 2)  # once only
        self.assertEqual(run(out, "analyse"), 0)
        f = [f for f in findings(out) if f["check"] == "promoted-opportunity"]
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["status"], f[0]["source"], f[0]["category"]), ("candidate", "opportunity", "experience"))
        # A re-run of the pass that drops the idea does not lose the promoted copy.
        shutil.rmtree(out / "opportunities")
        self.assertEqual(run(out, "analyse"), 0)
        self.assertEqual(len([f for f in findings(out) if f["check"] == "promoted-opportunity"]), 1)
        # Taking the promotion back withdraws the finding rather than resolving it.
        write_json(out / "opportunities-promoted.json", {"schema": "statemap.promoted/1", "promoted": []})
        self.assertEqual(run(out, "analyse"), 0)
        self.assertEqual([f for f in findings(out) if f["check"] == "promoted-opportunity"], [])

    def test_report_without_a_pass_says_how_to_run_it(self):
        out = gold_out()
        self.assertEqual(run(out, "render"), 0)
        self.assertIn("No opportunities pass has run", (out / "shop.report.html").read_text())


if __name__ == "__main__":
    unittest.main()
