"""Deployment context, milestone M0: the contract.

The fragment and verdict schemas gain deployment fields, all optional, and the config gains its keys.
Nothing here reads a deployment file yet; it pins the shapes later milestones build on.
"""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import deploy
from smlib.util import DEFAULT_CONFIG, StatemapError, bundle_paths, config_errors, fragment_name, load_config, read_json
from smlib.validate import check_fragment, check_verdict, deploy_fact_errors, quote_secret_hits, secret_hits

SKILL = ROOT / "skill" / "statemap"
SCHEMAS = SKILL / "schema"


def exposure(**over):
    e = {
        "id": "web-8080", "kind": "port", "source_kind": "compose", "env": "prod", "env_basis": "file name docker-compose.prod.yml",
        "resolution": "literal", "quote": '- "8080:80"', "evidence": [{"file": "docker-compose.prod.yml", "line": 5}],
        "confidence": "high", "published": True, "listen": {"port": 8080, "bind": "0.0.0.0"},
        "target": {"service": "web", "port": 80},
    }
    e.update(over)
    return e


def frag(**extra):
    f = {"schema": "statemap.fragment/1", "file": "docker-compose.prod.yml", "machines": [], "exposures": [exposure()]}
    f.update(extra)
    return f


def entry_machine(**t_extra):
    t = {"id": "t1", "from": "a", "to": "b", "event": "GET /admin", "source": "observed", "confidence": "high",
         "evidence": [{"file": "app.py", "line": 3}], "entry": True}
    t.update(t_extra)
    return {"id": "m", "layer": "code", "kind": "function", "states": [{"id": "a", "kind": "initial"}, {"id": "b", "kind": "normal"}],
            "transitions": [t]}


class ExposureSchema(unittest.TestCase):
    def test_a_whole_exposure_is_accepted(self):
        errors, _ = check_fragment(frag())
        self.assertEqual(errors, [])

    def test_each_required_field_is_enforced(self):
        schema = read_json(SCHEMAS / "fragment.schema.json")
        required = schema["$defs"]["exposure"]["required"]
        self.assertEqual(sorted(required), sorted(["id", "kind", "source_kind", "env", "env_basis", "resolution", "quote",
                                                   "evidence", "confidence"]))
        for field in required:
            e = exposure()
            del e[field]
            errors, _ = check_fragment(frag(exposures=[e]))
            self.assertTrue(any(f"missing required '{field}'" in x for x in errors), (field, errors))

    def test_each_required_field_of_a_service_and_a_setting_is_enforced(self):
        schema = read_json(SCHEMAS / "fragment.schema.json")
        svc = {"name": "web", "evidence": [{"file": "docker-compose.prod.yml", "line": 2}]}
        st = {"key": "DEBUG", "kind": "debug", "value_class": "on", "env": "prod", "quote": "DEBUG: true",
              "evidence": [{"file": "docker-compose.prod.yml", "line": 8}]}
        for key, item, name in (("deploy_services", svc, "deploy_service"), ("deploy_settings", st, "deploy_setting")):
            self.assertEqual(sorted(schema["$defs"][name]["required"]), sorted(item), name)
            self.assertEqual(check_fragment(frag(exposures=[], **{key: [item]}))[0], [])
            for field in item:
                bad = {k: v for k, v in item.items() if k != field}
                errors, _ = check_fragment(frag(exposures=[], **{key: [bad]}))
                self.assertTrue(any(f"missing required '{field}'" in x for x in errors), (name, field, errors))

    def test_a_fact_without_evidence_lines_or_a_quote_is_refused(self):
        errors, _ = check_fragment(frag(exposures=[exposure(evidence=[])]))
        self.assertTrue(any("at least 1" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(quote="")]))
        self.assertTrue(any("quote" in x for x in errors), errors)

    def test_words_outside_the_vocabulary_are_refused(self):
        for field, value in (("kind", "gateway"), ("env", "production"), ("resolution", "guessed"),
                             ("confidence", "certain"), ("source_kind", "ansible"), ("scope_claimed", "internet"),
                             ("match", "glob"), ("service_type", "Ingress")):
            errors, _ = check_fragment(frag(exposures=[exposure(**{field: value})]))
            self.assertTrue(errors, field)

    def test_derived_scope_is_not_a_field_a_reader_can_write(self):
        errors, _ = check_fragment(frag(exposures=[exposure(scope="public")]))
        self.assertTrue(any("unexpected property 'scope'" in x for x in errors), errors)

    def test_a_fragment_carrying_exposure_join_is_refused(self):
        errors, _ = check_fragment(frag(exposure_join=[{"exposure": "web-8080"}]))
        self.assertTrue(any("exposure_join" in x for x in errors), errors)
        # Even an empty one, and even where the schema alone would not have named it.
        errors, _ = check_fragment(frag(exposure_join={}))
        self.assertTrue(any("exposure_join is derived by build" in x for x in errors), errors)

    def test_the_vocabulary_in_code_and_schema_agree(self):
        d = read_json(SCHEMAS / "fragment.schema.json")["$defs"]["exposure"]["properties"]
        self.assertEqual(tuple(d["kind"]["enum"]), deploy.EXPOSURE_KINDS)
        self.assertEqual(tuple(d["scope_claimed"]["enum"]), deploy.SCOPES)
        self.assertEqual(tuple(d["resolution"]["enum"]), deploy.RESOLUTIONS)


class ExposureRules(unittest.TestCase):
    def test_environment_needs_its_rule(self):
        errors, _ = check_fragment(frag(exposures=[exposure(env="unknown")]))
        self.assertTrue(any("env_basis must say `none`" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(env_basis="none")]))
        self.assertTrue(any("needs the rule" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(env="unknown", env_basis="none")]))
        self.assertEqual(errors, [])

    def test_ids_and_via_must_be_sound(self):
        errors, _ = check_fragment(frag(exposures=[exposure(), exposure()]))
        self.assertTrue(any("duplicate id" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(via=["web-8080"])]))
        self.assertTrue(any("names the exposure itself" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(via=["nowhere"])]))
        self.assertTrue(any("not an exposure in this fragment" in x for x in errors), errors)

    def test_a_route_needs_somewhere_to_go(self):
        bare = exposure(kind="route")
        del bare["target"]
        errors, _ = check_fragment(frag(exposures=[bare]))
        self.assertTrue(any("needs a path or a target" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[exposure(kind="route", path="/admin", match="prefix")]))
        self.assertEqual(errors, [])

    def test_evidence_lines_must_exist_in_the_file(self):
        files = {"docker-compose.prod.yml": {"lines": 4, "sha256": "a" * 64}}
        errors = deploy_fact_errors(frag(exposures=[exposure(evidence=[{"file": "docker-compose.prod.yml", "line": 9}])]), files)
        self.assertTrue(any("past the end" in x for x in errors), errors)
        errors = deploy_fact_errors(frag(exposures=[exposure(evidence=[{"file": "other.yml", "line": 1}])]), files)
        self.assertTrue(any("not in the inventory" in x for x in errors), errors)

    def test_a_secret_in_a_quote_or_setting_is_refused(self):
        secret = 'POSTGRES_PASSWORD: "' + "hunter2hunter2" + '"'
        self.assertTrue(secret_hits({"q": secret}))
        errors, _ = check_fragment(frag(exposures=[exposure(quote=secret)]))
        self.assertTrue(any("secret" in x for x in errors), errors)
        errors, _ = check_fragment(frag(exposures=[], deploy_settings=[{
            "key": "DB_URL", "kind": "other", "value_class": "on", "env": "prod", "quote": "postgres://app:s3cretpw@db/app",
            "evidence": [{"file": "docker-compose.prod.yml", "line": 2}]}]))
        self.assertTrue(any("secret" in x for x in errors), errors)

    def test_env_refs_hold_names_never_values(self):
        svc = {"name": "web", "evidence": [{"file": "docker-compose.prod.yml", "line": 2}], "env_refs": ["DB_HOST", "LOG_LEVEL"]}
        self.assertEqual(check_fragment(frag(exposures=[], deploy_services=[svc]))[0], [])
        svc["env_refs"] = ["DB_HOST=db.example.test"]
        self.assertTrue(check_fragment(frag(exposures=[], deploy_services=[svc]))[0])


class QuoteSecrets(unittest.TestCase):
    """A quote is raw config text, and compose, env and Procfile lines are bare, so the general scan misses them."""

    BARE = ("      POSTGRES_PASSWORD: hunter2hunter2", "- DB_PASSWORD=Sup3rS3cretValue", "SECRET_KEY=abcdefghijk",
            "export API_TOKEN=abc123def", "ENV DB_PASSWORD hunter2hunter2", "web: run --password=hunter2hunter2",
            "  clientSecret: abcdef", "\"db_password\": \"x1y2z3\"")
    SAFE = ("      POSTGRES_PASSWORD: ${DB_PASSWORD}", "- DB_PASSWORD=", "SECRET_KEY=$SECRET_KEY", "DB_PASSWORD_FILE=/run/secrets/db",
            "      POSTGRES_PASSWORD_FILE: DB_PASSWORD_FILE", "secretName: db-credentials", "key: password", "DEBUG=true",
            "- \"8080:80\"", "PUBLIC_KEY=abcdefghijk", "TOKEN={{ vault_token }}", "password: <redacted>")

    def test_bare_values_for_secret_named_keys_are_refused(self):
        for line in self.BARE:
            self.assertTrue(quote_secret_hits(line), line)
            errors, _ = check_fragment(frag(exposures=[exposure(quote=line)]))
            self.assertTrue(any("secret" in x for x in errors), (line, errors))
            st = {"key": "K", "kind": "other", "value_class": "on", "env": "prod", "quote": line,
                  "evidence": [{"file": "docker-compose.prod.yml", "line": 2}]}
            errors, _ = check_fragment(frag(exposures=[], deploy_settings=[st]))
            self.assertTrue(any("secret" in x for x in errors), (line, errors))

    def test_placeholders_references_and_plain_lines_pass(self):
        for line in self.SAFE:
            self.assertEqual(quote_secret_hits(line), [], line)
            self.assertEqual(check_fragment(frag(exposures=[exposure(quote=line)]))[0], [], line)


class ContractRules(unittest.TestCase):
    def errors(self, **over):
        return check_fragment(frag(exposures=[exposure(**over)]))[0]

    def test_a_blank_env_basis_does_not_place_an_environment(self):
        self.assertTrue(any("needs the rule" in x for x in self.errors(env_basis="   ")))

    def test_a_route_with_an_empty_target_has_nowhere_to_go(self):
        bare = exposure(kind="route", target={"service": ""})
        errors, _ = check_fragment(frag(exposures=[bare]))
        self.assertTrue(any("needs a path or a target" in x for x in errors), errors)
        self.assertTrue(any("target.service is empty" in x for x in self.errors(target={"service": " "})))

    def test_ports_methods_and_regex_paths_are_bounded(self):
        self.assertTrue(self.errors(listen={"port": 99999}))
        self.assertEqual(self.errors(listen={"port": 65535}), [])
        self.assertTrue(any("capitals" in x for x in self.errors(methods=["get"])))
        self.assertEqual(self.errors(methods=["GET", "POST"]), [])
        for path in ("(a+)+$", "(.*)*x", "(a|b+)*", "a" * 201, "([unclosed"):
            self.assertTrue(self.errors(kind="route", path=path, match="regex"), path)
        self.assertEqual(self.errors(kind="route", path="^/api/v[0-9]+/admin", match="regex"), [])

    def test_a_fact_cites_its_own_file_or_one_it_covers(self):
        other = [{"file": "other.yml", "line": 1}]
        errors, _ = check_fragment(frag(exposures=[exposure(evidence=other)]))
        self.assertTrue(any("not this fragment's file" in x for x in errors), errors)
        self.assertEqual(check_fragment(frag(exposures=[exposure(evidence=other)], covers={"other.yml": "a" * 64}))[0], [])
        svc = {"name": "web", "evidence": other}
        st = {"key": "DEBUG", "kind": "debug", "value_class": "on", "env": "prod", "quote": "DEBUG: true", "evidence": other}
        for key, item in (("deploy_services", svc), ("deploy_settings", st)):
            errors, _ = check_fragment(frag(exposures=[], **{key: [item]}))
            self.assertTrue(any("not this fragment's file" in x for x in errors), (key, errors))


class TransitionFields(unittest.TestCase):
    def run_t(self, **extra):
        return check_fragment({"schema": "statemap.fragment/1", "file": "app.py", "sha256": "0" * 64,
                               "machines": [entry_machine(**extra)]})[0]

    def test_the_new_fields_are_accepted_on_an_entry(self):
        self.assertEqual(self.run_t(route={"method": "GET", "path": "/api/admin"}, mount="/api", ops_endpoint="metrics",
                                    data_exposed=["metrics-labels"], trusts_forwarded_identity=True), [])

    def test_route_needs_method_and_path(self):
        self.assertTrue(any("missing required 'path'" in x for x in self.run_t(route={"method": "GET"})))
        self.assertTrue(any("missing required 'method'" in x for x in self.run_t(route={"path": "/x"})))
        self.assertTrue(any("capitals" in x for x in self.run_t(route={"method": "get", "path": "/x"})))

    def test_vocabularies_and_none_alone(self):
        self.assertTrue(self.run_t(ops_endpoint="status"))
        self.assertTrue(self.run_t(data_exposed=["secrets"]))
        self.assertTrue(any("`none` cannot be listed" in x for x in self.run_t(data_exposed=["none", "env"])))
        self.assertEqual(self.run_t(data_exposed=["none"]), [])

    def test_they_belong_on_an_entry_move(self):
        for extra in ({"route": {"method": "GET", "path": "/x"}}, {"mount": "/api"}, {"trusts_forwarded_identity": True},
                      {"ops_endpoint": "health"}, {"data_exposed": ["env"]}):
            errors = self.run_t(entry=False, **extra)
            self.assertTrue(any("belong on an entry transition" in x for x in errors), (extra, errors))

    def test_a_route_is_a_real_method_and_an_absolute_path(self):
        self.assertTrue(any("not an HTTP method" in x for x in self.run_t(route={"method": "G E T", "path": "/x"})))
        self.assertTrue(any("must start with /" in x for x in self.run_t(route={"method": "GET", "path": ""})))
        self.assertTrue(any("must start with /" in x for x in self.run_t(route={"method": "GET", "path": "x"})))
        self.assertEqual(self.run_t(route={"method": "*", "path": "/x"}), [])

    def test_a_fragment_without_them_is_unchanged(self):
        self.assertEqual(self.run_t(), [])


class VerdictSides(unittest.TestCase):
    BASE = {"schema": "statemap.verdict/1", "finding": "F-0123456789", "verdict": "confirmed", "reason": "both read",
            "evidence": [{"file": "nginx.conf", "line": 4, "side": "config"}, {"file": "app.py", "line": 9, "side": "code"}],
            "sides_read": ["config", "code"]}

    def test_sides_are_accepted(self):
        self.assertEqual(check_verdict(self.BASE), [])

    def test_an_old_verdict_without_them_is_still_valid(self):
        old = {k: v for k, v in self.BASE.items() if k not in ("sides_read",)}
        old["evidence"] = [{"file": "app.py", "line": 9}]
        self.assertEqual(check_verdict(old), [])

    def test_unknown_sides_are_refused(self):
        self.assertTrue(check_verdict(dict(self.BASE, sides_read=["config", "network"])))
        bad = copy.deepcopy(self.BASE)
        bad["evidence"][0]["side"] = "cloud"
        self.assertTrue(check_verdict(bad))


class ConfigKeys(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(DEFAULT_CONFIG["deploy"], "auto")
        self.assertEqual(DEFAULT_CONFIG["deploy_map"], {})
        self.assertEqual(DEFAULT_CONFIG["deploy_env_default"], "unknown")
        self.assertEqual(DEFAULT_CONFIG["deploy_assume"], [])
        for k, tier in (("extract_deploy_light", "fast"), ("extract_deploy", "mid"), ("deploy_join", "strong")):
            self.assertEqual(DEFAULT_CONFIG["models"][k], tier)

    def test_bad_values_are_named(self):
        ok = copy.deepcopy(DEFAULT_CONFIG)
        ok["repo"] = "/r"
        self.assertEqual(config_errors(ok), [])
        for key, bad, word in (("deploy", "sometimes", "deploy must be one of"), ("deploy_env_default", "production", "deploy_env_default"),
                               ("deploy_map", {"web": 3}, "deploy_map"), ("deploy_map", ["web"], "deploy_map"),
                               ("deploy_assume", "firewall", "deploy_assume"), ("deploy_assume", [1], "deploy_assume")):
            errors = config_errors(dict(ok, **{key: bad}))
            self.assertTrue(any(word in e for e in errors), (key, errors))

    def test_a_model_tier_must_be_a_tier(self):
        ok = dict(copy.deepcopy(DEFAULT_CONFIG), repo="/r")
        for job in ("deploy_join", "extract_deploy", "fix"):
            errors = config_errors(dict(ok, models={job: "bogus"}))
            self.assertTrue(any(f"models.{job} must be one of" in e for e in errors), (job, errors))
        self.assertEqual(config_errors(dict(ok, models={"deploy_join": "deepest"})), [])

    def test_an_old_config_gets_the_defaults(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-cfg-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        (out / "config.json").write_text(json.dumps({"schema": "statemap.config/1", "repo": "/r", "models": {"fix": "mid"}}))
        cfg = load_config(out)
        self.assertEqual(cfg["deploy"], "auto")
        self.assertEqual(cfg["models"]["extract_deploy"], "mid")
        (out / "config.json").write_text(json.dumps({"repo": "/r", "deploy": "maybe"}))
        with self.assertRaises(StatemapError):
            load_config(out)


class Docs(unittest.TestCase):
    def test_every_new_check_is_in_the_catalogue(self):
        text = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(len(deploy.DEPLOY_CHECKS), 9)
        self.assertEqual([c for c in deploy.DEPLOY_CHECKS if f"`{c}`" not in text], [])

    def test_the_catalogue_names_no_deployment_check_the_code_lacks(self):
        import re
        text = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        documented = set(re.findall(r"\*\*`(dx-[a-z-]+)`\*\*", text))
        self.assertEqual(documented, set(deploy.DEPLOY_CHECKS))

    def test_ids_are_prefixed_and_severity_is_a_known_one(self):
        from smlib.util import SEVERITY_ORDER
        for cid, (sev, meaning) in deploy.DEPLOY_CHECKS.items():
            self.assertTrue(cid.startswith("dx-"), cid)
            self.assertIn(sev, SEVERITY_ORDER, cid)
            self.assertTrue(meaning, cid)

    def test_the_guide_and_the_overlay_are_written_and_linked(self):
        guide = (SKILL / "references" / "deploy-guide.md").read_text(encoding="utf-8")
        for word in ("exposures", "deploy_services", "deploy_settings", "exposure_join", "env_basis", "unrendered", "quote"):
            self.assertIn(word, guide)
        layers = (SKILL / "references" / "layers.md").read_text(encoding="utf-8")
        self.assertIn("## Exposure (an overlay)", layers)
        self.assertIn("deploy-guide.md", layers)
        checks = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        self.assertIn("What a report must never claim", checks)
        self.assertIn("deployment not assessed", checks)

    def test_each_check_s_severity_is_in_its_paragraph(self):
        import re
        text = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        for cid, (sev, _) in deploy.DEPLOY_CHECKS.items():
            m = re.search(rf"\*\*`{cid}`\*\* \(([^)]*)\)", text)
            self.assertTrue(m, cid)
            self.assertIn(sev, m.group(1), cid)

    def test_what_a_report_must_never_claim_is_pinned_to_the_doc(self):
        text = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        section = text.split("### What a report must never claim", 1)[1].lower()
        for phrase in deploy.NEVER_CLAIM:
            self.assertIn(f'"{phrase}', section, phrase)

    def test_capped_resolutions_are_resolutions_and_the_docs_cap_them(self):
        self.assertTrue(set(deploy.CAPPED_RESOLUTIONS) < set(deploy.RESOLUTIONS))
        text = (SKILL / "references" / "checks.md").read_text(encoding="utf-8")
        for r in deploy.CAPPED_RESOLUTIONS:
            self.assertIn(f"`{r}`", text)
        self.assertIn("caps a finding at `uncertain`", text.replace("\n", " "))

    def test_the_entry_point_names_the_guide_and_the_config_keys(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("references/deploy-guide.md", text)
        for key in ("deploy", "deploy_map", "deploy_env_default", "deploy_assume"):
            self.assertIn(f"`{key}`", text)

    def test_the_layer_enum_is_still_four(self):
        schema = read_json(SCHEMAS / "fragment.schema.json")
        self.assertEqual(schema["$defs"]["machine"]["properties"]["layer"]["enum"],
                         ["architecture", "workflow", "code", "security"])


class Staleness(unittest.TestCase):
    """A deployment file whose hash changed marks its fragment stale, by the same rule as any file.

    A regression pin: it passes with or without the M0 schema change, and shows the new arrays ride the existing mechanism."""

    COMPOSE = 'services:\n  web:\n    image: example/web:1\n    ports:\n      - "8080:80"\n'

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="statemap-repo-"))
        self.out = Path(tempfile.mkdtemp(prefix="statemap-out-"))
        for d in (self.repo, self.out):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (self.repo / "app.py").write_text("x = 1\n")
        (self.repo / "docker-compose.prod.yml").write_text(self.COMPOSE)
        self.assertEqual(run(self.out, "init", str(self.repo), "--force"), 0)
        self.assertEqual(run(self.out, "inventory"), 0)

    def inventory(self):
        return {f["path"]: f for f in read_json(self.out / "inventory.json")["files"]}

    def write_fragment(self):
        files = self.inventory()
        f = frag(sha256=files["docker-compose.prod.yml"]["sha256"],
                 exposures=[exposure(evidence=[{"file": "docker-compose.prod.yml", "line": 5}])])
        (self.out / "fragments").mkdir(exist_ok=True)
        (self.out / "fragments" / fragment_name(f["file"])).write_text(json.dumps(f))
        return f

    def test_fresh_then_stale_after_the_file_changes(self):
        f = self.write_fragment()
        errors, warnings = check_fragment(f, self.inventory())
        self.assertEqual(errors, [])
        self.assertFalse([w for w in warnings if "stale" in w])
        (self.repo / "docker-compose.prod.yml").write_text(self.COMPOSE.replace("8080", "9090"))
        self.assertEqual(run(self.out, "inventory"), 0)
        errors, warnings = check_fragment(f, self.inventory())
        self.assertEqual(errors, [])
        self.assertTrue([w for w in warnings if "stale" in w], warnings)

    def test_build_reports_the_stale_fragment(self):
        self.write_fragment()
        (self.repo / "docker-compose.prod.yml").write_text(self.COMPOSE.replace("8080", "9090"))
        self.assertEqual(run(self.out, "inventory"), 0)
        self.assertEqual(run(self.out, "build"), 0)
        model = read_json(bundle_paths(self.out, load_config(self.out)["name"])["source"])
        stale = [p for p in model["problems"] if p["type"] == "fragment-stale"]
        self.assertEqual([p["file"] for p in stale], ["docker-compose.prod.yml"])


if __name__ == "__main__":
    unittest.main()
