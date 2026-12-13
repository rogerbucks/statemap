"""Deployment context, milestone M5: the wider formats (the cluster fixture), `dx-env-divergence`, and the eval's
selectors that let a live extraction be scored with the same expected file as the gold one.

The cluster fixture adds Kubernetes, a Helm chart (defaults, staging and prod overlays, an unrendered template), a
Terraform load balancer and gateway, serverless.yml, fly.toml, vercel.json, a Caddyfile, a Traefik file, a Procfile
and app.yaml to what the edge fixture covers (compose, nginx, Dockerfile, Procfile, one Ingress).
"""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_deploy_checks_m3 import build, found, setting
from test_deploy_join import X, svc

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import cli, deploy, inventory, validate
from smlib.util import read_json

FIXTURES = ROOT / "evals" / "fixtures"
CLUSTER = FIXTURES / "cluster"
EDGE = FIXTURES / "edge"
DIV = "dx-env-divergence"

# Every format the plan lists, as the inventory names it (`deploy_kind`).
FORMATS = ("compose", "kubernetes", "helm-values", "nginx", "dockerfile", "procfile", "terraform", "serverless", "flyio",
           "vercel", "caddy", "traefik", "appengine")


def gold_run(fixture):
    out = Path(tempfile.mkdtemp(prefix=f"statemap-{fixture.name}-m5-"))
    assert run(out, "init", str(fixture / "repo"), "--name", fixture.name, "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    shutil.copytree(fixture / "gold" / "fragments", out / "fragments", dirs_exist_ok=True)
    assert run(out, "validate") == 0
    assert run(out, "build") == 0
    assert run(out, "analyse") == 0
    return out, read_json(out / f"{fixture.name}.statemap.json")


class ClusterFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out, cls.model = gold_run(CLUSTER)
        cls.expected = read_json(CLUSTER / "expected.json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def dx(self, check):
        return [f for f in self.model["findings"] if f["check"] == check]

    def test_the_eval_passes_against_the_fixtures_expectations(self):
        self.assertEqual(run(self.out, "eval", str(CLUSTER / "expected.json")), 0)

    def test_the_inventory_gives_every_deployment_file_its_kind_and_environment(self):
        files = {f["path"]: f for f in read_json(self.out / "inventory.json")["files"]}
        for path, want in self.expected["deployment_files"].items():
            got = files[path]
            self.assertEqual((got.get("deploy_kind"), got.get("env"), got.get("env_basis")),
                             (want["deploy_kind"], want["env"], want["env_basis"]), path)

    def test_every_listed_format_has_an_exposure_in_a_gold_fragment_of_one_of_the_two_fixtures(self):
        kinds = set()
        for fixture in (EDGE, CLUSTER):
            files = {f["path"]: f for f in read_json(self.out_of(fixture) / "inventory.json")["files"]}
            for frag in list((fixture / "gold" / "fragments").glob("*.json")) + list((fixture / "gold" / "fragments").glob(".*.json")):
                data = read_json(frag)
                if data.get("exposures"):
                    kinds.add(files[data["file"]]["deploy_kind"])
        self.assertEqual(sorted(set(FORMATS) - kinds), [])

    def test_the_cluster_fixture_alone_covers_the_formats_the_edge_fixture_leaves_out(self):
        kinds = {f.get("deploy_kind") for f in read_json(self.out / "inventory.json")["files"]}
        for kind in ("kubernetes", "helm-values", "terraform", "serverless", "flyio", "vercel", "caddy", "traefik", "procfile", "appengine"):
            self.assertIn(kind, kinds)

    def out_of(self, fixture):
        if fixture == CLUSTER:
            return self.out
        out = getattr(ClusterFixture, "_edge_out", None)
        if out is None:
            out, _ = gold_run(EDGE)
            self.addClassCleanup(shutil.rmtree, out, True)
            ClusterFixture._edge_out = out
        return out

    def test_the_planted_defects_are_each_found_once(self):
        self.assertEqual([f["subject"] for f in self.dx("dx-exposed-privileged-route")], ["GET /admin/export"])
        self.assertEqual([f["subject"] for f in self.dx("dx-internal-published")], ["k8s-db-5432"])
        self.assertEqual([f["subject"] for f in self.dx("dx-debug-in-prod")], ["LEDGER_DEBUG@charts/ledger/values-prod.yaml"])
        self.assertEqual([f["subject"] for f in self.dx("dx-ops-endpoint-exposed")], ["GET /admin/vars"])
        self.assertEqual([f["subject"] for f in self.dx("dx-tls-off")], ["tf-lb-80"])

    def test_the_quiet_controls_stay_quiet(self):
        subjects = " ".join(f["subject"] for f in self.model["findings"] if f["category"] == "deployment")
        for quiet in ("/admin/audit", "/admin/stats", "tf-lb-443", "fly-http", "caddy-listen", "tr-websecure", "k8s-ledger-svc"):
            self.assertNotIn(quiet, subjects)

    def test_the_unrendered_template_is_a_coverage_note_only(self):
        for f in self.model["findings"]:
            if f["category"] == "deployment" and "tpl-reports" in f["subject"]:
                self.assertEqual((f["check"], f["severity"]), ("dx-unmatched-exposure", "info"))

    def test_the_env_divergence_findings_are_the_two_planted(self):
        got = {f["subject"]: f for f in self.dx(DIV)}
        self.assertEqual(sorted(got), ["API_DOCS@charts/ledger/values-prod.yaml", "helm-prod-ingress"])
        self.assertEqual(got["helm-prod-ingress"]["severity"], "medium")
        self.assertEqual(got["helm-prod-ingress"]["max_status"], "uncertain")  # both rules are partly known (a chart)
        self.assertEqual(got["API_DOCS@charts/ledger/values-prod.yaml"]["severity"], "info")

    def test_a_divergence_finding_cites_both_files_and_a_handler(self):
        f = next(f for f in self.dx(DIV) if f["subject"] == "helm-prod-ingress")
        self.assertEqual({e["file"] for e in f["evidence"] if e["side"] == "config"},
                         {"charts/ledger/values-prod.yaml", "charts/ledger/values-staging.yaml"})
        self.assertEqual([e["file"] for e in f["evidence"] if e["side"] == "code"], ["ledger/routes.py"])

    def test_the_findings_are_stable_across_two_runs(self):
        again, model = gold_run(CLUSTER)
        self.addCleanup(shutil.rmtree, again, True)
        ids = lambda m: sorted(f["id"] for f in m["findings"] if f["category"] == "deployment")  # noqa: E731
        self.assertEqual(ids(model), ids(self.model))

    def test_no_secret_shaped_text_is_in_the_fixture_or_its_gold_fragments(self):
        for path in list((CLUSTER / "repo").rglob("*")) + list((CLUSTER / "gold" / "fragments").glob("*.json")):
            if path.is_file():
                self.assertEqual(validate.secret_hits(path.read_text(encoding="utf-8")), [], str(path))

    def test_the_fixture_uses_only_example_hosts(self):
        import re
        for path in (CLUSTER / "repo").rglob("*"):
            if path.is_file():
                for host in re.findall(r"https?://([A-Za-z0-9.-]+)", path.read_text(encoding="utf-8")):
                    self.assertTrue(host == "example.com" or host.endswith(".example.com") or "." not in host, f"{path}: {host}")

    def test_the_gold_fragments_are_current(self):
        for frag in (CLUSTER / "gold" / "fragments").glob("*.json"):
            data = read_json(frag)
            self.assertEqual(data["sha256"], hashlib.sha256((CLUSTER / "repo" / data["file"]).read_bytes()).hexdigest(),
                             f"{data['file']}: run evals/fixtures/cluster/make_gold.py")


class Divergence(unittest.TestCase):
    """The check on small models: one prod exposure or setting against its staging twin."""

    def rule(self, xid, env, **kw):
        base = dict(path="/api", match="prefix", target={"service": "app"}, env=env, env_basis=f"file name x.{env}.conf",
                    edge_auth=None)
        base.update(kw)
        return X(xid, "route", **base)

    def run_check(self, prod, stag, **kw):
        return found(build(exposures=[prod, stag], services=[svc("app", "app")], **kw), DIV)

    def test_a_prod_rule_without_the_check_staging_has_is_medium(self):
        auth = {"kind": "forward-auth", "name": "sso", "applies_to": "/api"}
        (f,) = self.run_check(self.rule("p", "prod", published=True), self.rule("s", "staging", published=True, edge_auth=auth))
        self.assertEqual((f["severity"], f["subject"], f["category"]), ("medium", "p", "deployment"))
        self.assertNotIn("max_status", f)
        self.assertIn("forward-auth", f["message"])

    def test_a_lost_check_is_not_claimed_when_prod_is_narrower_or_unknown(self):
        auth = {"kind": "forward-auth", "name": "sso", "applies_to": "/api"}
        stag = self.rule("s", "staging", published=True, edge_auth=auth)
        # host-local prod: narrower than staging, so quiet
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True, listen={"bind": "127.0.0.1"}), stag), [])
        # cluster-only prod (not published): the check is still gone, and it is reported (prod is not host-local)
        (f,) = self.run_check(self.rule("p", "prod", published=False), stag)
        self.assertEqual(f["severity"], "medium")
        # unknown prod scope: reported but capped, with the reason
        (f,) = self.run_check(self.rule("p", "prod"), stag)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("do not say whether any way in is published", " ".join(f.get("cap_reasons") or [f.get("cap_reason", "")]) or str(f))

    def test_a_rule_that_is_more_open_in_scope_only_is_info(self):
        (f,) = self.run_check(self.rule("p", "prod", published=True, listen={"bind": ""}),
                              self.rule("s", "staging", published=True, listen={"bind": "10.0.0.5"}))
        self.assertEqual(f["severity"], "info")
        self.assertIn("scope", f["message"])

    def test_the_same_openness_or_a_closed_prod_is_quiet(self):
        auth = {"kind": "basic", "name": "x", "applies_to": "/api"}
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True, edge_auth=auth),
                                        self.rule("s", "staging", published=True, edge_auth=auth)), [])
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True, edge_auth=auth),
                                        self.rule("s", "staging", published=True)), [])
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True, listen={"bind": "127.0.0.1"}),
                                        self.rule("s", "staging", published=True, listen={"bind": ""})), [])

    def test_only_a_prod_rule_with_a_staging_twin_is_compared(self):
        auth = {"kind": "basic", "name": "x", "applies_to": "/api"}
        self.assertEqual(found(build(exposures=[self.rule("p", "prod", published=True)], services=[svc("app", "app")]), DIV), [])
        # a staging rule for another path is not its twin
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True),
                                        self.rule("s", "staging", published=True, edge_auth=auth, path="/other")), [])
        # dev and unlabelled files are not staging
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True),
                                        self.rule("s", "dev", published=True, edge_auth=auth)), [])
        self.assertEqual(self.run_check(self.rule("p", "unknown", published=True),
                                        self.rule("s", "staging", published=True, edge_auth=auth)), [])

    def test_an_unknown_scope_is_never_called_more_open(self):
        self.assertEqual(self.run_check(self.rule("p", "prod", published=True), self.rule("s", "staging")), [])

    def test_a_partly_known_rule_caps_the_finding_at_uncertain(self):
        auth = {"kind": "basic", "name": "x", "applies_to": "/api"}
        (f,) = self.run_check(self.rule("p", "prod", published=True, resolution="partial"),
                              self.rule("s", "staging", published=True, edge_auth=auth))
        self.assertEqual(f["max_status"], "uncertain")

    def test_a_setting_on_in_prod_and_off_in_staging_is_info(self):
        prod = setting("API_DOCS", "expose-docs", "on", "prod", file="p.yaml")
        stag = setting("API_DOCS", "expose-docs", "off", "staging", file="s.yaml")
        (f,) = found(build(settings=[prod, stag]), DIV)
        self.assertEqual((f["severity"], f["subject"]), ("info", "API_DOCS@p.yaml"))
        self.assertEqual({e["file"] for e in f["evidence"]}, {"c.yml"})

    def test_a_setting_on_in_both_or_not_an_opening_kind_is_quiet(self):
        both = [setting("LEDGER_DEBUG", "debug", "on", "prod"), setting("LEDGER_DEBUG", "debug", "on", "staging")]
        self.assertEqual(found(build(settings=both), DIV), [])
        other = [setting("X", "other", "on", "prod"), setting("X", "other", "off", "staging")]
        self.assertEqual(found(build(settings=other), DIV), [])
        reverse = [setting("API_DOCS", "expose-docs", "off", "prod"), setting("API_DOCS", "expose-docs", "on", "staging")]
        self.assertEqual(found(build(settings=reverse), DIV), [])

    def test_a_templated_setting_is_capped(self):
        (f,) = found(build(settings=[setting("API_DOCS", "expose-docs", "templated", "prod"),
                                     setting("API_DOCS", "expose-docs", "off", "staging")]), DIV)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertNotIn("is the more open", f["message"])
        self.assertIn("template", f["message"])

    def test_with_nothing_assessed_there_is_no_finding(self):
        self.assertEqual(found({"exposure_join": {"assessed": False}}, DIV), [])

    def test_the_wording_never_says_production(self):
        auth = {"kind": "basic", "name": "x", "applies_to": "/api"}
        (f,) = self.run_check(self.rule("p", "prod", published=True), self.rule("s", "staging", published=True, edge_auth=auth))
        self.assertNotRegex((f["message"] + f["suggestion"]).lower(), r"production|internet|\bsafe\b")

    def test_the_plain_wording_says_the_file_labelled_prod_and_nothing_live(self):
        from smlib import plain
        t = plain.FINDING_TEXT[DIV]
        text = " ".join(t.values())
        self.assertIn("file labelled prod", text)
        self.assertNotRegex(text.lower(), r"production|internet|\bsafe\b|\blive\b|everyone")

    def test_the_severity_table_has_the_two_rules(self):
        self.assertEqual(deploy.SEVERITY[DIV], {"more open": "info", "check missing in prod": "medium"})
        self.assertEqual(deploy.DEPLOY_CHECKS[DIV][0], "medium")


class Terraform(unittest.TestCase):
    """The first Terraform fixture needed `route_key`, which holds a secret word and is no secret."""

    def test_a_gateway_route_key_is_not_a_secret_name(self):
        for key in ("route_key", "routeKey", "partition_key", "sort_key"):
            self.assertFalse(validate._key_is_secret_named(key), key)
        line = 'route_key          = "GET /admin/export"'
        self.assertEqual(validate.redact_text(line, "terraform")[0], line)

    def test_other_keys_with_a_secret_word_are_still_secret_named(self):
        for key in ("api_key", "secret_key", "signing_key", "route_key_secret", "password", "auth_token", "hash_key", "HASH_KEY"):
            self.assertTrue(validate._key_is_secret_named(key), key)
        hx = "9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c"
        for text, kind in ((f"ENV HASH_KEY {hx}", "dockerfile"), (f'hash_key = "{hx}"', "terraform"), (f"hash_key: {hx}", "yaml"),
                           (f"HASH_KEY={hx}", "dotenv")):
            self.assertNotIn(hx, validate.redact_text(text, kind)[0], text)
        self.assertNotEqual(validate.redact_text('api_key = "abcdef123456"', "terraform")[0], 'api_key = "abcdef123456"')

    def test_inventory_classes_every_cluster_file_by_name_or_content(self):
        for rel, kind in (("serverless.yml", "serverless"), ("fly.toml", "flyio"), ("vercel.json", "vercel"), ("Caddyfile", "caddy"),
                          ("traefik/traefik.yml", "traefik"), ("app.yaml", "appengine"), ("infra/main.tf", "terraform"),
                          ("charts/ledger/values-prod.yaml", "helm-values"), ("Procfile", "procfile")):
            self.assertEqual(inventory.deploy_kind_by_name(rel), kind, rel)
        text = (CLUSTER / "repo" / "k8s" / "ledger.yaml").read_text(encoding="utf-8")
        self.assertEqual(inventory.deploy_kind_by_content("k8s/ledger.yaml", text), "kubernetes")
        text = (CLUSTER / "repo" / "charts" / "ledger" / "templates" / "ingress.yaml").read_text(encoding="utf-8")
        self.assertEqual(inventory.deploy_kind_by_content("charts/ledger/templates/ingress.yaml", text), "kubernetes")


class EvalSelectors(unittest.TestCase):
    """A live reader names its own exposures, so an expected entry can also point at a file and its lines."""

    RECS = [
        {"id": "a", "file": "f.tf", "kind": "listener", "path": None, "service": None, "listen": {"port": 80}, "matches": []},
        {"id": "b", "file": "f.tf", "kind": "listener", "path": None, "service": None, "listen": {"port": 443}, "matches": []},
        {"id": "c", "file": "f.tf", "kind": "route", "path": "/x", "service": "svc", "listen": {}, "matches": []},
    ]

    def test_an_entry_finds_its_exposure_by_id_or_by_selector(self):
        self.assertEqual(cli._find_exposure(self.RECS, {"exposure": "b"})["id"], "b")
        self.assertEqual(cli._find_exposure(self.RECS, {"exposure": "zzz", "file": "f.tf", "kind": "listener", "port": 443})["id"], "b")
        self.assertEqual(cli._find_exposure(self.RECS, {"exposure": "zzz", "file": "f.tf", "path": "/x"})["id"], "c")

    def test_a_selector_that_picks_none_or_several_finds_nothing(self):
        self.assertIsNone(cli._find_exposure(self.RECS, {"exposure": "zzz", "file": "f.tf", "kind": "listener"}))
        self.assertIsNone(cli._find_exposure(self.RECS, {"exposure": "zzz", "file": "g.tf"}))
        self.assertIsNone(cli._find_exposure(self.RECS, {"exposure": "zzz"}))

    def test_every_expected_exposure_names_a_unique_selector(self):
        for fixture in (EDGE, CLUSTER):
            exp = read_json(fixture / "expected.json")
            out = Path(tempfile.mkdtemp(prefix="statemap-sel-"))
            self.addCleanup(shutil.rmtree, out, True)
            self.assertEqual(run(out, "init", str(fixture / "repo"), "--name", fixture.name, "--force"), 0)
            self.assertEqual(run(out, "inventory"), 0)
            (out / "fragments").mkdir()
            shutil.copytree(fixture / "gold" / "fragments", out / "fragments", dirs_exist_ok=True)
            self.assertEqual(run(out, "build"), 0)
            recs = read_json(out / f"{fixture.name}.statemap.json")["exposure_join"]["exposures"]
            for entry in exp["reached"] + exp["not_reached"]:
                by_id = next(r for r in recs if r["id"] == entry["exposure"])
                self.assertEqual(cli._find_exposure([r for r in recs if r["id"] != entry["exposure"]] + [by_id], dict(entry, exposure="?"))["id"],
                                 entry["exposure"], f"{fixture.name}: {entry}")

    def test_a_finding_is_matched_by_its_lines_when_the_name_differs(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-sel2-"))
        self.addCleanup(shutil.rmtree, out, True)
        run(out, "init", str(CLUSTER / "repo"), "--name", "cluster", "--force")
        run(out, "inventory")
        (out / "fragments").mkdir()
        shutil.copytree(CLUSTER / "gold" / "fragments", out / "fragments", dirs_exist_ok=True)
        run(out, "build")
        run(out, "analyse")
        exp = {"must_find": [{"check": "dx-tls-off", "evidence_file": "infra/main.tf", "evidence_line": 8}],
               "must_not_find": [{"check": "dx-tls-off", "evidence_file": "infra/main.tf", "evidence_line": 19}]}
        path = out / "exp.json"
        path.write_text(json.dumps(exp))
        self.assertEqual(run(out, "eval", str(path)), 0)
        exp["must_not_find"][0]["evidence_line"] = 8  # now the control names the planted finding's own lines
        path.write_text(json.dumps(exp))
        self.assertEqual(run(out, "eval", str(path)), 1)
        # with both selectors given, the lines alone do not stand in for a subject that does not match
        exp["must_find"][0]["subject_contains"] = "no-such-name"
        path.write_text(json.dumps(exp))
        self.assertEqual(run(out, "eval", str(path)), 1)


if __name__ == "__main__":
    unittest.main()
