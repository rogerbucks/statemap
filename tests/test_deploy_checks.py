"""Deployment context, milestone M2: the first two `dx-` checks, and the edge fixture's score.

`dx-exposed-privileged-route` needs both sides (a handler in the code and a route in the config) and no
check on either; `dx-unmatched-exposure` is a coverage note. Environment, resolution and ambiguity limit
what a finding may claim.
"""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_deploy_join import X, handler_machine, model_of, svc

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import checks, checks_deploy, cli, deploy, shard
from smlib.checks import proven_rank
from smlib.util import read_json

EDGE = ROOT / "evals" / "fixtures" / "edge"
PRIV = "dx-exposed-privileged-route"
UNMATCHED = "dx-unmatched-exposure"


def scenario(routes=(("GET", "/admin/export"),), requires="admin", auth=None, exposures=None, extra=None, **machine_kw):
    """A model with one back-office component and the exposures that publish it, joined and ready for the checks."""
    m = handler_machine("bo:h", "bo", list(routes), auth=auth, requires=requires, extra=extra, **machine_kw)
    door = X("l", "listener", published=True, listen={"bind": ""})
    rule = X("r", path="/admin/", target={"service": "bo"}, via=["l"])
    xs = [door, rule] if exposures is None else exposures
    model = model_of([m], xs, [svc("bo", "bo")])
    model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
    model["exposure_join"].pop("problems", None)
    return model


def found(model, check=PRIV):
    return [f for f in checks.run_checks(model, {check})]


class ExposedPrivilegedRoute(unittest.TestCase):
    def test_a_public_route_to_a_privileged_handler_with_no_check_anywhere_is_critical(self):
        (f,) = found(scenario())
        self.assertEqual((f["severity"], f["category"], f["subject"], f["machine"]), ("critical", "deployment", "GET /admin/export", "bo:h"))
        self.assertEqual(f["check"], PRIV)
        self.assertEqual(f["status"], "candidate")
        self.assertNotIn("max_status", f)

    def test_it_cites_both_sides(self):
        (f,) = found(scenario())
        self.assertEqual({e["side"] for e in f["evidence"]}, {"code", "config"})
        self.assertIn("h.py", {e["file"] for e in f["evidence"] if e["side"] == "code"})
        self.assertIn("x.conf", {e["file"] for e in f["evidence"] if e["side"] == "config"})

    def test_the_wording_claims_no_more_than_the_files_show(self):
        (f,) = found(scenario())
        text = (f["message"] + f["suggestion"]).lower()
        self.assertIn("public-facing mechanism", text)
        self.assertIn("not blocked by anything in the repo", text)
        for banned in deploy.NEVER_CLAIM:
            self.assertNotIn(banned, text, banned)
        self.assertIn("environment `prod`, by file name x.prod.conf", f["message"])

    def test_a_check_in_the_code_that_proves_enough_keeps_it_quiet(self):
        self.assertEqual(found(scenario(auth=["admin"])), [])

    def test_a_check_in_the_code_that_proves_too_little_does_not(self):
        (f,) = found(scenario(auth=["user"]))
        self.assertEqual(f["severity"], "critical")

    def test_a_check_at_the_edge_that_covers_the_route_keeps_it_quiet(self):
        guarded = X("r", path="/admin/", target={"service": "bo"}, via=["l"], edge_auth={"kind": "basic", "applies_to": "/admin/"})
        self.assertEqual(found(scenario(exposures=[X("l", "listener", published=True), guarded])), [])

    def test_a_check_at_the_edge_that_covers_some_other_path_does_not(self):
        guarded = X("r", path="/admin/", target={"service": "bo"}, via=["l"], edge_auth={"kind": "basic", "applies_to": "/staff/"})
        self.assertEqual(len(found(scenario(exposures=[X("l", "listener", published=True), guarded]))), 1)

    def test_a_second_way_in_with_no_edge_check_raises_it_even_when_the_first_is_guarded(self):
        guarded = X("r", path="/admin/", target={"service": "bo"}, via=["l"], edge_auth={"kind": "basic"})
        direct = X("p", "port", source_kind="compose", published=True, listen={"port": 9100, "bind": ""}, target={"service": "bo"})
        (f,) = found(scenario(exposures=[X("l", "listener", published=True), guarded, direct]))
        self.assertIn("port `p`", f["message"])
        self.assertNotIn("route `/admin/`", f["message"])

    def test_one_finding_per_handler_however_many_ways_in(self):
        a = X("a", path="/admin/", target={"service": "bo"}, via=["l"])
        p = X("p", "port", source_kind="compose", published=True, target={"service": "bo"})
        fs = found(scenario(exposures=[X("l", "listener", published=True), a, p]))
        self.assertEqual(len(fs), 1)
        self.assertIn("route `/admin/`", fs[0]["message"])
        self.assertIn("port `p`", fs[0]["message"])

    def test_a_route_that_is_not_public_raises_nothing(self):
        local = X("l", "listener", published=True, listen={"bind": "127.0.0.1"})
        self.assertEqual(found(scenario(exposures=[local, X("r", path="/admin/", target={"service": "bo"}, via=["l"])])), [])
        cluster = X("r", path="/admin/", target={"service": "bo"}, source_kind="kubernetes", service_type="ClusterIP")
        self.assertEqual(found(scenario(exposures=[cluster])), [])

    def test_a_handler_that_needs_nothing_is_not_privileged(self):
        self.assertEqual(found(scenario(requires=None, routes=(("GET", "/admin/health"),))), [])

    def test_a_move_that_crosses_a_trust_boundary_with_no_check_is_high(self):
        (f,) = found(scenario(requires=None, extra={"crosses_boundary": True}))
        self.assertEqual(f["severity"], "high")
        self.assertIn("crosses a trust boundary", f["message"])
        self.assertEqual(found(scenario(requires=None, extra={"crosses_boundary": True}, auth=["user"])), [])

    def test_the_environment_limits_the_severity(self):
        def env(name):
            door = X("l", "listener", published=True, env=name)
            rule = X("r", path="/admin/", target={"service": "bo"}, via=["l"], env=name)
            return found(scenario(exposures=[door, rule]))
        self.assertEqual(env("prod")[0]["severity"], "critical")
        self.assertEqual(env("unknown")[0]["severity"], "high")  # one step lower: unlabelled is not proven production
        for quiet in ("dev", "test", "staging"):
            self.assertEqual(env(quiet), [], quiet)

    def test_an_unlabelled_environment_is_said_so_never_called_production(self):
        door = X("l", "listener", published=True, env="unknown", env_basis="none")
        rule = X("r", path="/admin/", target={"service": "bo"}, via=["l"], env="unknown", env_basis="none")
        (f,) = found(scenario(exposures=[door, rule]))
        self.assertIn("unlabelled environment", f["message"])
        self.assertNotIn("production", f["message"].lower())

    def test_a_partial_or_unrendered_value_caps_the_finding_at_uncertain(self):
        for res in ("partial", "unrendered"):
            rule = X("r", path="/admin/", target={"service": "bo"}, via=["l"], resolution=res)
            (f,) = found(scenario(exposures=[X("l", "listener", published=True), rule]))
            self.assertEqual(f["max_status"], "uncertain", res)
            self.assertIn(res, f["message"])
        (lit,) = found(scenario(exposures=[X("l", "listener", published=True),
                                           X("r", path="/admin/", target={"service": "bo"}, via=["l"], resolution="resolved")]))
        self.assertNotIn("max_status", lit)

    def test_an_ambiguous_match_is_raised_for_a_person_but_capped(self):
        rule = X("r", path="/admin/", rewrite="lua_magic()", target={"service": "bo"}, via=["l"])
        (f,) = found(scenario(exposures=[X("l", "listener", published=True), rule]))
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("ambiguous", f["message"])

    def test_a_control_outside_the_repo_named_in_the_config_caps_it(self):
        model = scenario()
        model["exposure_join"]["assume"] = ["office VPN gateway"]
        (f,) = found(model)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("office VPN gateway", f["message"])

    def test_a_match_by_event_name_is_said_to_be_by_event_name(self):
        (f,) = found(scenario(fuzzy=True))
        self.assertIn("event name", f["message"])

    def test_the_finding_id_is_stable_across_runs(self):
        ids = [found(scenario())[0]["id"] for _ in range(2)]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(found(scenario(routes=(("GET", "/admin/other"),)))[0]["id"] != ids[0], True)

    def test_nothing_is_raised_when_deployment_was_not_assessed(self):
        model = scenario()
        model["exposure_join"] = {"assessed": False, "message": "deployment not assessed: no deployment files in the repo"}
        self.assertEqual(found(model), [])
        self.assertEqual(found(model, UNMATCHED), [])
        self.assertEqual(checks.run_checks({"machines": [], "events": {}, "privilege_order": []}, {PRIV, UNMATCHED}), [])

    def test_edge_auth_never_raises_a_moves_proven_rank_in_the_code_model(self):
        model = scenario(exposures=[X("l", "listener", published=True),
                                    X("r", path="/admin/", target={"service": "bo"}, via=["l"], edge_auth={"kind": "basic"})])
        move = model["machines"][0]["transitions"][0]
        self.assertEqual(proven_rank(model, move.get("auth")), 0)
        self.assertEqual(move.get("auth"), None)


class UnknownAndUncertainCover(unittest.TestCase):
    def test_a_route_behind_a_listener_that_does_not_say_it_is_published_is_raised_capped_never_silent(self):
        door = X("l", "listener")  # no `published`: nginx.conf alone cannot show it
        rule = X("r", path="/admin/", target={"service": "bo"}, via=["l"])
        model = scenario(exposures=[door, rule])
        self.assertEqual(model["exposure_join"]["exposures"][1]["scope"], "unknown")
        (f,) = found(model)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("does not say whether it is published", f["message"])
        self.assertNotIn("public-facing mechanism", f["message"])

    def test_a_route_behind_a_listener_that_is_not_published_is_still_quiet(self):
        door = X("l", "listener", published=False)
        self.assertEqual(found(scenario(exposures=[door, X("r", path="/admin/", target={"service": "bo"}, via=["l"])])), [])

    def test_a_listener_wide_check_with_no_stated_path_does_not_silence_it_but_caps_it(self):
        door = X("l", "listener", published=True, edge_auth={"kind": "basic"})
        (f,) = found(scenario(exposures=[door, X("r", path="/admin/", target={"service": "bo"}, via=["l"])]))
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("does not show which paths it covers", f["message"])

    def test_an_ambiguous_trailing_slash_match_gets_no_edge_credit_in_either_direction(self):
        for path, match, applies, handler in (("/admin/", "prefix", "/admin/", "/admin"), ("/admin", "exact", "/admin", "/admin/")):
            rule = X("r", path=path, match=match, target={"service": "bo"}, via=["l"], edge_auth={"kind": "basic", "applies_to": applies})
            (f,) = found(scenario(routes=(("GET", handler),), exposures=[X("l", "listener", published=True), rule]))
            self.assertEqual(f["max_status"], "uncertain", path)
            self.assertIn("ambiguous", f["message"])

    def test_the_cap_holds_when_a_verdict_is_applied(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-cap-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        self.assertEqual(run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        (out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(run(out, "analyse"), 0)
        path = out / "edge.statemap.json"
        model = read_json(path)
        f = next(f for f in model["findings"] if f["check"] == PRIV)
        f["max_status"] = "uncertain"
        path.write_text(json.dumps(model))
        (out / "verdicts").mkdir(exist_ok=True)
        (out / "verdicts" / f"{f['id']}.json").write_text(json.dumps({
            "schema": "statemap.verdict/1", "finding": f["id"], "verdict": "confirmed", "reason": "it is real",
            "evidence": [e for e in f["evidence"] if e.get("side") == "code"][:1] + [e for e in f["evidence"] if e.get("side") == "config"][:1],
            "sides_read": ["config", "code"], "verifier": "test"}))
        self.assertEqual(run(out, "verdicts"), 0)
        after = next(x for x in read_json(path)["findings"] if x["id"] == f["id"])
        self.assertEqual(after["status"], "uncertain")
        self.assertIn("Held at uncertain", after["verdict_reason"])


class UnmatchedExposure(unittest.TestCase):
    def test_a_route_that_reaches_no_handler_is_an_info_coverage_note(self):
        ghost = X("ghost", path="/gone/", target={"service": "bo"}, via=["l"])
        fs = found(scenario(exposures=[X("l", "listener", published=True), ghost]), UNMATCHED)
        (f,) = fs
        self.assertEqual((f["severity"], f["category"], f["subject"], f["machine"]), ("info", "deployment", "ghost", None))
        self.assertIn("coverage note", f["message"])
        self.assertIn("no handler of component `bo` answers `/gone/`", f["message"])
        self.assertEqual([e["side"] for e in f["evidence"]], ["config"])

    def test_an_upstream_that_exists_nowhere_says_so(self):
        gone = X("legacy", path="/legacy/", target={"service": "billing"}, via=["l"])
        (f,) = found(scenario(exposures=[X("l", "listener", published=True), gone]), UNMATCHED)
        self.assertIn("service `billing` is not defined", f["message"])

    def test_a_route_that_matches_a_handler_is_not_unmatched(self):
        self.assertEqual(found(scenario(), UNMATCHED), [])

    def test_a_port_with_no_handler_is_not_a_route_and_is_not_noted_here(self):
        db = X("db", "port", source_kind="compose", published=True, target={"service": "db"})
        self.assertEqual(found(scenario(exposures=[X("l", "listener", published=True), db]), UNMATCHED), [])

    def test_the_note_is_raised_whatever_the_environment_and_flags_a_value_not_rendered(self):
        ghost = X("ghost", path="/gone/", target={"service": "bo"}, via=["l"], env="dev", resolution="unrendered")
        (f,) = found(scenario(exposures=[X("l", "listener", published=True, env="dev"), ghost]), UNMATCHED)
        self.assertIn("unrendered", f["message"])
        self.assertEqual(f["severity"], "info")


class Tables(unittest.TestCase):
    def test_the_two_checks_are_registered_in_the_deployment_category_with_the_tables_severity(self):
        registered = {cid: cat for cid, cat, _ in checks.CHECKS}
        for cid in (PRIV, UNMATCHED):
            self.assertEqual(registered[cid], deploy.CATEGORY)
        self.assertEqual(deploy.DEPLOY_CHECKS[UNMATCHED][0], "info")
        self.assertEqual(deploy.DEPLOY_CHECKS[PRIV][0], "critical")

    def test_lower_never_goes_below_info(self):
        self.assertEqual(checks_deploy.lower("critical", 1), "high")
        self.assertEqual(checks_deploy.lower("info", 3), "info")

    def test_a_deployment_finding_at_high_or_above_gets_a_second_opinion(self):
        def f(sev, cat="deployment", found_sev=None):
            return {"severity": sev, "category": cat, "found_severity": found_sev}
        self.assertTrue(shard.needs_second_opinion(f("high")))
        self.assertTrue(shard.needs_second_opinion(f("critical")))
        self.assertFalse(shard.needs_second_opinion(f("medium")))
        self.assertFalse(shard.needs_second_opinion(f("info")))
        self.assertTrue(shard.needs_second_opinion(f("medium", found_sev="high")))
        self.assertTrue(shard.needs_second_opinion(f("high", "security")))
        self.assertFalse(shard.needs_second_opinion(f("high", "error")))


class EdgeFixtureScore(unittest.TestCase):
    """`make eval` runs evals/run_deploy_gold.sh; this pins the same score in the test run."""

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-edge-score-"))
        assert run(cls.out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(cls.out, "inventory") == 0
        (cls.out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, cls.out / "fragments" / frag.name)
        assert run(cls.out, "build") == 0
        assert run(cls.out, "analyse") == 0
        cls.model = read_json(cls.out / "edge.statemap.json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def dx(self, check):
        return [f for f in self.model["findings"] if f["check"] == check]

    def test_the_eval_passes_against_the_fixtures_expectations(self):
        self.assertEqual(run(self.out, "eval", str(EDGE / "expected.json")), 0)

    def test_only_the_planted_admin_route_is_found_and_the_proxy_authed_and_in_code_auth_routes_are_quiet(self):
        self.assertEqual([f["subject"] for f in self.dx(PRIV)], ["GET /admin/export"])
        self.assertEqual(self.dx(PRIV)[0]["severity"], "critical")

    def test_the_two_exposures_with_no_handler_are_noted_and_nothing_else_is(self):
        self.assertEqual(sorted(f["subject"] for f in self.dx(UNMATCHED)), ["ing-reports", "ngx-legacy"])

    def test_the_templated_rule_is_a_coverage_note_only(self):
        for f in self.model["findings"]:
            if f["category"] == "deployment" and "ing-reports" in f["subject"]:
                self.assertEqual((f["check"], f["severity"]), (UNMATCHED, "info"))

    def test_the_findings_are_stable_across_two_runs(self):
        again = Path(tempfile.mkdtemp(prefix="statemap-edge-score2-"))
        self.addCleanup(shutil.rmtree, again, ignore_errors=True)
        self.assertEqual(run(again, "init", str(EDGE / "repo"), "--name", "edge", "--force"), 0)
        self.assertEqual(run(again, "inventory"), 0)
        (again / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, again / "fragments" / frag.name)
        self.assertEqual(run(again, "build"), 0)
        self.assertEqual(run(again, "analyse"), 0)
        ids = lambda m: sorted(f["id"] for f in m["findings"] if f["category"] == "deployment")  # noqa: E731
        self.assertEqual(ids(read_json(again / "edge.statemap.json")), ids(self.model))

    def test_the_proxys_check_is_never_counted_by_the_code_only_checks(self):
        """/staff/reports is protected at the edge, but `auth-bypass-path` reads only the code: it still sees a hole.
        Edge auth is credited inside dx- checks alone."""
        subjects = [f["subject"] for f in self.model["findings"] if f["check"] == "auth-bypass-path"]
        self.assertTrue(any("report" in s for s in subjects), subjects)

    def test_a_wrong_reached_expectation_fails_the_eval(self):
        bad = json.loads((EDGE / "expected.json").read_text())
        bad["reached"].append({"exposure": "ngx-legacy", "route": "GET /api/orders"})
        path = self.out / "bad-expected.json"
        path.write_text(json.dumps(bad))
        self.assertEqual(run(self.out, "eval", str(path)), 1)
        bad = json.loads((EDGE / "expected.json").read_text())
        bad["reached"][0]["quality"] = "exact"
        path.write_text(json.dumps(bad))
        self.assertEqual(run(self.out, "eval", str(path)), 1)
        bad = json.loads((EDGE / "expected.json").read_text())
        bad["not_reached"].append({"exposure": "ngx-admin"})
        path.write_text(json.dumps(bad))
        self.assertEqual(run(self.out, "eval", str(path)), 1)

    def test_a_missing_planted_finding_fails_the_eval(self):
        bad = json.loads((EDGE / "expected.json").read_text())
        bad["must_find"].append({"check": PRIV, "subject_contains": "/nowhere"})
        path = self.out / "bad-expected2.json"
        path.write_text(json.dumps(bad))
        self.assertEqual(run(self.out, "eval", str(path)), 1)

    def test_analyse_says_nothing_about_deployment_not_assessed_here(self):
        self.assertTrue(self.model["exposure_join"]["assessed"])


class MisExtraction(unittest.TestCase):
    """A reader that gets a fact wrong must show up, not pass silently."""

    def build(self, edit):
        out = Path(tempfile.mkdtemp(prefix="statemap-edge-mis-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        self.assertEqual(run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        (out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            data = json.loads(frag.read_text())
            edit(data)
            (out / "fragments" / frag.name).write_text(json.dumps(data))
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(run(out, "analyse"), 0)
        return out, read_json(out / "edge.statemap.json")

    def test_a_dropped_edge_auth_makes_the_staff_route_a_finding(self):
        def edit(frag):
            for x in frag.get("exposures", []):
                if x["id"] == "ngx-staff":
                    x.pop("edge_auth")
        _, model = self.build(edit)
        self.assertIn("GET /staff/reports", [f["subject"] for f in model["findings"] if f["check"] == PRIV])

    def test_a_dropped_route_field_leaves_the_handler_matched_by_event_name_and_marked_fuzzy(self):
        def edit(frag):
            for m in frag.get("machines", []):
                for t in m["transitions"]:
                    t.pop("route", None)
        _, model = self.build(edit)
        self.assertTrue(model["exposure_join"]["coverage"]["fuzzy_handlers"] >= 6)
        (f,) = [f for f in model["findings"] if f["check"] == PRIV]
        self.assertIn("event name", f["message"])

    def test_a_wrong_service_hint_is_visible_as_an_unmatched_exposure(self):
        def edit(frag):
            for s in frag.get("deploy_services", []):
                if s["name"] == "backoffice":
                    s["component_hint"] = "portal"
        _, model = self.build(edit)
        subjects = [f["subject"] for f in model["findings"] if f["check"] == UNMATCHED]
        self.assertIn("ngx-admin", subjects)
        self.assertNotIn(PRIV, [f["check"] for f in model["findings"] if "/admin/export" in f["subject"]])


class DeployCommand(unittest.TestCase):
    def test_the_list_command_runs_and_a_review_with_nothing_read_says_so(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-deploy-cmd-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        shop = ROOT / "evals" / "fixtures" / "shop"
        self.assertEqual(run(out, "init", str(shop / "repo"), "--name", "shop", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        (out / "fragments").mkdir()
        for frag in (shop / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        self.assertEqual(run(out, "build"), 0)
        import contextlib
        import io
        for argv in (("analyse",), ("deploy", "list"), ("deploy",)):
            sink = io.StringIO()
            with contextlib.redirect_stdout(sink):
                self.assertEqual(cli.main(["--out", str(out), *argv]), 0)
            self.assertIn("deployment not assessed", sink.getvalue(), argv)
        self.assertNotIn("no deployment findings", sink.getvalue())


class Untouched(unittest.TestCase):
    def test_the_check_catalogue_gains_only_the_dx_checks_of_the_milestones_so_far(self):
        # M2 gave two; M3 adds the other six. dx-env-divergence is M5, and is in the docs and the table but not yet a check.
        self.assertEqual(sorted(cid for cid, cat, _ in checks.CHECKS if cat == "deployment"),
                         sorted([PRIV, UNMATCHED, "dx-internal-published", "dx-debug-in-prod", "dx-ops-endpoint-exposed",
                                 "dx-edge-auth-bypass", "dx-forwarded-identity-spoofable", "dx-tls-off"]))

    def test_an_existing_fixture_gives_the_same_findings_with_or_without_the_join(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-shop-same-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        shop = ROOT / "evals" / "fixtures" / "shop"
        self.assertEqual(run(out, "init", str(shop / "repo"), "--name", "shop", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        (out / "fragments").mkdir()
        for frag in (shop / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        self.assertEqual(run(out, "build"), 0)
        self.assertEqual(run(out, "analyse"), 0)
        model = read_json(out / "shop.statemap.json")
        ids = sorted(f["id"] for f in model["findings"])
        bare = copy.deepcopy(model)
        bare.pop("exposure_join")
        self.assertEqual(sorted(f["id"] for f in checks.run_checks(bare)), ids)


if __name__ == "__main__":
    unittest.main()
