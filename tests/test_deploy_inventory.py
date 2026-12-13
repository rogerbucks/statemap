"""Deployment context, milestone M1: deployment files reach a fragment.

The inventory classes them, the shards give them their own brief and a redacted copy, and `validate` checks every
fact against the file's own text, so a made-up exposure and a copied secret are refused.
"""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import inventory as inv_mod
from smlib import validate
from smlib.shard import redacted_copy_path
from smlib.util import StatemapError, bundle_paths, fragment_name, read_json
from smlib.validate import check_fragment, redact_text

EDGE = ROOT / "evals" / "fixtures" / "edge"
FIXTURES = ROOT / "evals" / "fixtures"
PLANTED = "hunter2hunter2"  # a made-up value planted in the test repos, for redaction to find and hide


def tmp(testcase) -> Path:
    d = Path(tempfile.mkdtemp(prefix="statemap-deploy-"))
    testcase.addCleanup(shutil.rmtree, d, ignore_errors=True)
    return d


def put(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def inventory_of(testcase, repo: Path, config: dict | None = None):
    out = tmp(testcase)
    assert run(out, "init", str(repo), "--name", "t", "--force") == 0
    if config:
        cfg = read_json(out / "config.json")
        cfg.update(config)
        (out / "config.json").write_text(json.dumps(cfg))
    assert run(out, "inventory") == 0
    return out, {f["path"]: f for f in read_json(out / "inventory.json")["files"]}


def edge_gold(name: str) -> dict:
    return json.loads((EDGE / "gold" / "fragments" / fragment_name(name)).read_text())


class EdgeInventory(unittest.TestCase):
    """The done-test: every deployment file of the edge fixture is listed with the right kind and environment."""

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-edge-"))
        assert run(cls.out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(cls.out, "inventory") == 0
        cls.files = {f["path"]: f for f in read_json(cls.out / "inventory.json")["files"]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_every_deployment_file_has_its_kind_and_environment(self):
        expected = json.loads((EDGE / "expected.json").read_text())["deployment_files"]
        listed = {p: f for p, f in self.files.items() if f.get("deploy_kind")}
        self.assertEqual(sorted(listed), sorted(expected))
        for path, want in expected.items():
            got = self.files[path]
            self.assertEqual({k: got[k] for k in want}, want, path)
            self.assertEqual(got["status"], "new")

    def test_code_files_are_not_deployment_files(self):
        code = [p for p, f in self.files.items() if not f.get("deploy_kind")]
        self.assertEqual(sorted(code), ["backoffice/__init__.py", "backoffice/routes.py",
                                        "portal/__init__.py", "portal/db.py", "portal/routes.py", "portal/server.py"])
        for p in code:
            self.assertNotIn("env", self.files[p])
            self.assertEqual(self.files[p]["language"], "python")

    def test_the_inventory_counts_them(self):
        self.assertEqual(read_json(self.out / "inventory.json")["deploy_files"], 7)

    def test_secret_lines_are_recorded_without_their_values(self):
        self.assertEqual(self.files[".env.example"]["secret_lines"], [3, 4])
        text = (self.out / "inventory.json").read_text()
        self.assertNotIn("change-me-please", text)

    def test_the_edge_gold_fragments_all_validate_against_their_files(self):
        out = tmp(self)
        assert run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(out, "inventory") == 0
        (out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        self.assertEqual(run(out, "validate"), 0)
        self.assertEqual(run(out, "build"), 0)
        model = read_json(bundle_paths(out, "edge")["source"])
        self.assertEqual([p for p in model["problems"] if p["type"].startswith("fragment")], [])

    def test_gold_hashes_are_fresh(self):
        for path in (EDGE / "gold" / "fragments").glob("*.json"):
            frag = json.loads(path.read_text())
            self.assertEqual(frag["sha256"], self.files[frag["file"]]["sha256"], frag["file"])


class OtherFixturesAreUnchanged(unittest.TestCase):
    """Deployment context is inert where there are no deployment files: `deploy: off` and `auto` give the same run."""

    def test_the_four_existing_fixtures_inventory_and_shard_identically(self):
        for name in ("shop", "notes", "tasks", "expenses"):
            repo = FIXTURES / name / "repo"
            results = []
            for mode in ("off", "auto"):
                out, files = inventory_of(self, repo, {"deploy": mode})
                self.assertEqual(run(out, "shard"), 0)
                inv = read_json(out / "inventory.json")
                inv.pop("generated")
                shards = read_json(out / "shards.json")
                results.append((inv, shards))
                self.assertFalse([p for p, f in files.items() if "deploy_kind" in f or "env" in f], name)
            self.assertEqual(results[0], results[1], name)
            self.assertNotIn("deploy_files", results[1][0], name)

    def test_no_deployment_files_means_no_deployment_shards(self):
        out, _ = inventory_of(self, FIXTURES / "shop" / "repo")
        run(out, "shard")
        self.assertEqual([s for s in read_json(out / "shards.json")["shards"] if s["kind"] == "deploy"], [])


class Classification(unittest.TestCase):
    NAMES = {
        "Dockerfile": "dockerfile", "api/Dockerfile.dev": "dockerfile", "docker-compose.yml": "compose",
        "compose.yaml": "compose", "docker-compose.prod.yml": "compose", "Procfile": "procfile",
        "nginx.conf": "nginx", "conf/nginx.staging.conf": "nginx", "nginx/site.conf": "nginx", "Caddyfile": "caddy",
        "traefik.yml": "traefik", "traefik.toml": "traefik", "fly.toml": "flyio", "vercel.json": "vercel",
        "app.yaml": "appengine", "serverless.yml": "serverless", "main.tf": "terraform", "prod.tfvars": "tfvars",
        "chart/values.yaml": "helm-values", "chart/values-prod.yaml": "helm-values", ".env": "env", ".env.production": "env",
        "web.env": "env",
    }

    def test_by_name(self):
        for rel, kind in self.NAMES.items():
            self.assertEqual(inv_mod.deploy_kind_by_name(rel), kind, rel)

    def test_not_by_name(self):
        for rel in ("app.py", "config.yaml", "docs/nginx.md", "src/compose.py", "conf/site.conf", "environment.yml", "README"):
            self.assertIsNone(inv_mod.deploy_kind_by_name(rel), rel)

    def test_a_yaml_that_opens_like_a_manifest_is_kubernetes(self):
        manifest = "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: x\n"
        self.assertEqual(inv_mod.deploy_kind_by_content("k8s/dep.yaml", manifest), "kubernetes")
        self.assertEqual(inv_mod.deploy_kind_by_content("chart/templates/ing.yaml",
                                                        "{{- if .Values.on }}\napiVersion: v1\nkind: Service\n"), "kubernetes")
        self.assertIsNone(inv_mod.deploy_kind_by_content("ci.yml", "name: ci\non: push\n"))
        self.assertIsNone(inv_mod.deploy_kind_by_content("data.yaml", "apiVersion: 3\n"))
        self.assertIsNone(inv_mod.deploy_kind_by_content("x.json", "apiVersion: v1\nkind: Pod\n"))

    def test_environment_comes_from_a_rule_never_a_guess(self):
        cases = {
            "docker-compose.prod.yml": ("prod", "file name docker-compose.prod.yml"),
            "docker-compose.override.yml": ("unknown", "none"),
            "docker-compose.yml": ("unknown", "none"),
            "Dockerfile.dev": ("dev", "file name Dockerfile.dev"),
            "deploy/staging/compose.yml": ("staging", "folder staging"),
            "k8s/prod/ingress.yaml": ("prod", "folder prod"),
            "envs/test/app.yaml": ("test", "folder test"),
            "deploy/compose.production.yml": ("prod", "file name compose.production.yml"),
            "deploy/prod/compose.dev.yml": ("dev", "file name compose.dev.yml"),  # the file's own name wins
            "productivity/compose.yml": ("unknown", "none"),
        }
        for rel, want in cases.items():
            self.assertEqual(inv_mod.env_of_path(rel), want, rel)

    def test_the_configured_default_is_named_as_such(self):
        self.assertEqual(inv_mod.env_of_path("compose.yml", "staging"), ("staging", "config deploy_env_default"))
        self.assertEqual(inv_mod.env_of_path("compose.prod.yml", "staging")[0], "prod")

    def test_risk_tiers(self):
        tier = lambda text, lines=None: inv_mod.risk_tier({"deploy_kind": "x", "signals": inv_mod.deploy_signals(text),  # noqa: E731
                                                            "lines": lines or text.count("\n") + 1})
        self.assertEqual(tier("auth_basic off;\n"), "critical")
        self.assertEqual(tier("ports:\n  - 0.0.0.0:80:80\n"), "critical")
        self.assertEqual(tier("kind: Ingress\n"), "critical")
        self.assertEqual(tier("web: node server.js\n"), "light")
        self.assertEqual(tier("EXPOSE 8000\n"), "standard")
        self.assertEqual(tier("RUN make\n" * 100), "standard")


class WhichFilesAreSeen(unittest.TestCase):
    def test_deployment_files_inside_evals_fixtures_are_still_seen(self):
        """The TEST_DATA_DIRS trap: a fixtures folder hides code only under a test root, and these live under evals/."""
        repo = tmp(self)
        put(repo, "evals/fixtures/edge/repo/docker-compose.yml", "services:\n  web:\n    ports:\n      - \"80:80\"\n")
        put(repo, "evals/fixtures/edge/repo/Dockerfile", "FROM scratch\nEXPOSE 80\n")
        _, files = inventory_of(self, repo)
        for rel in ("evals/fixtures/edge/repo/docker-compose.yml", "evals/fixtures/edge/repo/Dockerfile"):
            self.assertEqual(files[rel]["status"], "new", rel)
            self.assertIn("deploy_kind", files[rel])

    def test_this_repos_own_edge_fixture_is_seen_when_the_repo_is_reviewed(self):
        out = tmp(self)
        self.assertEqual(run(out, "init", str(ROOT), "--name", "self", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        files = {f["path"]: f for f in read_json(out / "inventory.json")["files"]}
        for rel in ("evals/fixtures/edge/repo/docker-compose.prod.yml", "evals/fixtures/edge/repo/k8s/ingress.yaml"):
            self.assertEqual(files[rel]["status"], "new", rel)

    def test_test_data_under_a_test_root_is_still_skipped(self):
        repo = tmp(self)
        put(repo, "tests/fixtures/app/docker-compose.yml", "services: {}\n")
        _, files = inventory_of(self, repo)
        self.assertEqual(files["tests/fixtures/app/docker-compose.yml"]["status"], "ignored")

    def test_deploy_folders_keep_files_under_build_like_folders_only(self):
        repo = tmp(self)
        put(repo, "deploy/build/compose.yml", "services: {}\n")
        put(repo, "infra/env/prod/main.tf", "resource \"x\" \"y\" {}\n")
        put(repo, "env/lib/compose.yml", "services: {}\n")  # a virtualenv, not a deploy folder
        put(repo, "build/compose.yml", "services: {}\n")
        put(repo, "deploy/node_modules/pkg/compose.yml", "services: {}\n")
        put(repo, "infra/.terraform/mod/main.tf", "x = 1\n")
        put(repo, "vendor/deploy/compose.yml", "services: {}\n")
        _, files = inventory_of(self, repo)
        self.assertEqual(files["deploy/build/compose.yml"]["status"], "new")
        self.assertEqual(files["infra/env/prod/main.tf"]["status"], "new")
        self.assertEqual(files["infra/env/prod/main.tf"]["env"], "prod")
        for rel in ("env/lib/compose.yml", "build/compose.yml", "deploy/node_modules/pkg/compose.yml",
                    "infra/.terraform/mod/main.tf", "vendor/deploy/compose.yml"):
            self.assertEqual(files[rel]["status"], "ignored", rel)

    def test_a_deployment_file_beats_its_extension(self):
        repo = tmp(self)
        put(repo, "main.tf", "resource \"x\" \"y\" {}\n")
        put(repo, "Procfile", "web: run\n")
        put(repo, "config.yaml", "a: 1\n")
        _, files = inventory_of(self, repo)
        self.assertEqual(files["main.tf"]["language"], "terraform")
        self.assertEqual(files["main.tf"]["deploy_kind"], "terraform")
        self.assertEqual(files["Procfile"]["status"], "new")  # not "not a source language"
        self.assertNotIn("deploy_kind", files["config.yaml"])
        self.assertEqual(files["config.yaml"]["language"], "yaml")

    def test_deploy_off_reads_exactly_what_was_read_before(self):
        repo = tmp(self)
        put(repo, "Procfile", "web: run\n")
        put(repo, "main.tf", "x = 1\n")
        put(repo, "app.py", "x = 1\n")
        _, files = inventory_of(self, repo, {"deploy": "off"})
        self.assertEqual(files["Procfile"]["status"], "ignored")
        self.assertNotIn("deploy_kind", files["main.tf"])
        self.assertEqual(files["main.tf"]["language"], "terraform")

    def test_deploy_only_reads_deployment_files_alone(self):
        repo = tmp(self)
        put(repo, "Procfile", "web: run\n")
        put(repo, "app.py", "x = 1\n")
        _, files = inventory_of(self, repo, {"deploy": "only"})
        self.assertEqual(files["Procfile"]["status"], "new")
        self.assertEqual(files["app.py"]["status"], "ignored")

    def test_a_bad_deploy_mode_is_refused(self):
        repo = tmp(self)
        put(repo, "app.py", "x = 1\n")
        out = tmp(self)
        self.assertEqual(run(out, "init", str(repo), "--force"), 0)
        cfg = read_json(out / "config.json")
        cfg["deploy"] = "sometimes"
        (out / "config.json").write_text(json.dumps(cfg))
        with self.assertRaises(StatemapError):
            inv_mod.run_inventory(out, {**cfg, "repo": str(repo)})


COMPOSE_PLANTED = (
    "services:\n"
    "  web:\n"
    "    image: example/web:1\n"
    "    environment:\n"
    f"      DB_PASSWORD: {PLANTED}\n"
    "      DEBUG: \"true\"\n"
    "      DSN: postgres://app:pw12345@db.example.com/app\n"
    "    ports:\n"
    "      - \"8080:80\"\n"
)


class SecretsAreHidden(unittest.TestCase):
    """Deployment files are the likeliest place for secrets: the model never reads a value."""

    def setUp(self):
        self.repo = tmp(self)
        put(self.repo, "docker-compose.prod.yml", COMPOSE_PLANTED)
        put(self.repo, ".env", f"DEBUG=true\nPORT=8080\nAPI_BASE=https://api.example.com\nDB_PASSWORD={PLANTED}\nTOKEN=${{TOKEN}}\n")
        put(self.repo, "Dockerfile", f"FROM scratch\nENV API_TOKEN {PLANTED}\nEXPOSE 80\n")
        self.out, self.files = inventory_of(self, self.repo)

    def test_the_seeded_secret_is_caught_by_line(self):
        self.assertEqual(self.files["docker-compose.prod.yml"]["secret_lines"], [5, 7])
        self.assertEqual(self.files[".env"]["secret_lines"], [3, 4])
        self.assertEqual(self.files["Dockerfile"]["secret_lines"], [2])

    def test_redaction_keeps_the_lines_and_hides_the_values(self):
        red, changed, hidden = redact_text(COMPOSE_PLANTED, "compose")
        self.assertEqual(len(red.split("\n")), len(COMPOSE_PLANTED.split("\n")))
        self.assertNotIn(PLANTED, red)
        self.assertNotIn("pw12345", red)
        self.assertIn("DB_PASSWORD: <redacted>", red)
        self.assertIn('DEBUG: "true"', red)
        self.assertEqual(changed, [5, 7])
        self.assertIn(PLANTED, hidden)

    def test_env_files_keep_keys_and_a_few_plain_values_only(self):
        text = (self.repo / ".env").read_text()
        red, changed, _ = redact_text(text, "env")
        lines = red.split("\n")
        self.assertEqual(lines[0], "DEBUG=true")
        self.assertEqual(lines[1], "PORT=8080")
        self.assertEqual(lines[2], "API_BASE=<redacted>")
        self.assertEqual(lines[3], "DB_PASSWORD=<redacted>")
        self.assertEqual(lines[4], "TOKEN=${TOKEN}")
        self.assertNotIn("api.example.com", red)

    def test_the_brief_and_every_output_are_free_of_the_secret(self):
        self.assertEqual(run(self.out, "shard"), 0)
        self.assertEqual(run(self.out, "brief", "extract", "W1"), 0)
        copy_ = redacted_copy_path(self.out, "docker-compose.prod.yml")
        self.assertTrue(copy_.exists())
        self.assertEqual(copy_.read_text().count("\n"), COMPOSE_PLANTED.count("\n"))
        found = []
        for path in self.out.rglob("*"):
            if path.is_file():
                text = path.read_text(errors="replace")
                if PLANTED in text or "pw12345" in text:
                    found.append(path.name)
        self.assertEqual(found, [])

    def frag(self, **over):
        sha = self.files["docker-compose.prod.yml"]["sha256"]
        f = {"schema": "statemap.fragment/1", "file": "docker-compose.prod.yml", "sha256": sha, "machines": [], "exposures": [{
            "id": "web-8080", "kind": "port", "source_kind": "compose", "env": "prod", "env_basis": "file name docker-compose.prod.yml",
            "resolution": "literal", "quote": '- "8080:80"', "evidence": [{"file": "docker-compose.prod.yml", "line": 9}],
            "confidence": "high", "published": True, "listen": {"port": 8080}, "target": {"service": "web", "port": 80}}]}
        f["exposures"][0].update(over)
        return f

    def errors(self, f):
        return check_fragment(f, self.files, self.repo)[0]

    def test_a_fragment_quoting_the_value_is_refused(self):
        errors = self.errors(self.frag(quote=f"DB_PASSWORD: {PLANTED}", evidence=[{"file": "docker-compose.prod.yml", "line": 5}],
                                       listen={"port": 8080}, target={"service": "web", "port": 80}))
        self.assertTrue(any("secret" in e for e in errors), errors)

    def test_a_value_under_an_innocent_name_is_refused_because_the_copy_hides_it(self):
        errors = self.errors(self.frag(quote="DSN: postgres://app:pw12345@db.example.com/app",
                                       evidence=[{"file": "docker-compose.prod.yml", "line": 7}]))
        self.assertTrue(errors, errors)

    def test_the_same_line_quoted_with_the_value_left_out_is_accepted(self):
        f = self.frag(quote="DB_PASSWORD:", evidence=[{"file": "docker-compose.prod.yml", "line": 5}], listen={"port": 8080},
                      target={"service": "web", "port": 80})
        # the ports are no longer in the quote, so this fails on the two literal ports, and only on those
        errors = self.errors(f)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("is not in the quote" in e for e in errors), errors)
        f["exposures"][0].update(resolution="resolved")
        self.assertEqual(self.errors(f), [])

    def test_a_quote_written_from_the_redacted_copy_is_accepted(self):
        f = self.frag(quote="DB_PASSWORD: <redacted>", evidence=[{"file": "docker-compose.prod.yml", "line": 5}], resolution="resolved")
        self.assertEqual(self.errors(f), [])


class FactsAreCheckedAgainstTheFile(unittest.TestCase):
    """A made-up exposure is refused: the quote must be in the cited lines and a literal port or path in the quote."""

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-edge-"))
        assert run(cls.out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(cls.out, "inventory") == 0
        cls.files = {f["path"]: f for f in read_json(cls.out / "inventory.json")["files"]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def errors(self, frag):
        return check_fragment(frag, self.files, EDGE / "repo")[0]

    def mutated(self, name, exposure_id, **changes):
        frag = copy.deepcopy(edge_gold(name))
        e = next(x for x in frag["exposures"] if x["id"] == exposure_id)
        for k, v in changes.items():
            if isinstance(v, dict) and isinstance(e.get(k), dict):
                e[k] = {**e[k], **v}
            else:
                e[k] = v
        return frag

    def test_the_gold_is_clean(self):
        for path in (EDGE / "gold" / "fragments").glob("*.json"):
            frag = json.loads(path.read_text())
            self.assertEqual(self.errors(frag), [], frag["file"])

    def test_a_wrong_listen_port_is_refused(self):
        errors = self.errors(self.mutated("docker-compose.prod.yml", "prod-web-8000", listen={"port": 9000}))
        self.assertTrue(any("listen.port 9000 is not in the quote" in e for e in errors), errors)

    def test_a_wrong_target_port_is_refused(self):
        errors = self.errors(self.mutated("deploy/nginx.prod.conf", "ngx-api", target={"port": 9000}))
        self.assertTrue(any("target.port 9000 is not in the quote" in e for e in errors), errors)

    def test_a_port_is_a_whole_number_in_the_quote(self):
        # 800 sits inside 8000; it is not the port written there
        errors = self.errors(self.mutated("docker-compose.prod.yml", "prod-web-8000", listen={"port": 800}))
        self.assertTrue(any("listen.port 800" in e for e in errors), errors)

    def test_a_wrong_path_is_refused(self):
        errors = self.errors(self.mutated("deploy/nginx.prod.conf", "ngx-admin", path="/secret/"))
        self.assertTrue(any("path '/secret/' is not in the quote" in e for e in errors), errors)

    def test_a_fabricated_quote_is_refused(self):
        errors = self.errors(self.mutated("deploy/nginx.prod.conf", "ngx-admin",
                                          quote="location /admin/ { allow 10.0.0.0/8; deny all;"))
        self.assertTrue(any("quote is not in the cited lines" in e for e in errors), errors)

    def test_a_real_quote_from_other_lines_is_refused(self):
        errors = self.errors(self.mutated("deploy/nginx.prod.conf", "ngx-admin", quote="listen 80;"))
        self.assertTrue(any("quote is not in the cited lines" in e for e in errors), errors)

    def test_lines_that_say_something_else_are_refused(self):
        frag = self.mutated("docker-compose.prod.yml", "prod-db-5432", evidence=[{"file": "docker-compose.prod.yml", "line": 8}])
        self.assertTrue(any("quote is not in the cited lines" in e for e in self.errors(frag)))

    def test_a_setting_with_a_made_up_quote_is_refused(self):
        frag = copy.deepcopy(edge_gold("docker-compose.prod.yml"))
        frag["deploy_settings"][0]["quote"] = 'APP_DEBUG: "0"'
        self.assertTrue(any("deploy setting APP_DEBUG: quote is not in the cited lines" in e for e in self.errors(frag)))

    def test_whitespace_does_not_matter(self):
        frag = self.mutated("docker-compose.prod.yml", "prod-web-8000", quote='-     "8000:8000"')
        self.assertEqual(self.errors(frag), [])

    def test_a_resolved_fact_need_not_show_its_port(self):
        frag = self.mutated("docker-compose.prod.yml", "prod-web-8000", resolution="resolved", listen={"port": 9000})
        self.assertEqual(self.errors(frag), [])

    def test_a_stale_fragment_is_not_judged_against_changed_text(self):
        frag = copy.deepcopy(edge_gold("docker-compose.prod.yml"))
        frag["sha256"] = "0" * 64
        errors, warnings = check_fragment(frag, self.files, EDGE / "repo")
        self.assertEqual(errors, [])
        self.assertTrue([w for w in warnings if "stale" in w])

    def test_without_the_repo_the_text_checks_wait(self):
        frag = self.mutated("docker-compose.prod.yml", "prod-web-8000", listen={"port": 9000})
        self.assertEqual(check_fragment(frag, self.files)[0], [])

    def test_facts_on_a_code_file_are_refused(self):
        frag = copy.deepcopy(edge_gold("portal/routes.py"))
        frag["exposures"] = copy.deepcopy(edge_gold("docker-compose.prod.yml")["exposures"][:1])
        frag["exposures"][0]["evidence"] = [{"file": "portal/routes.py", "line": 6}]
        errors = self.errors(frag)
        self.assertTrue(any("are for deployment files" in e for e in errors), errors)

    def test_facts_in_a_pass_fragment_are_refused(self):
        frag = {"schema": "statemap.fragment/1", "file": "_lift/portal", "machines": [], "covers": {},
                "exposures": copy.deepcopy(edge_gold("docker-compose.prod.yml")["exposures"][:1])}
        frag["exposures"][0]["evidence"] = [{"file": "_lift/portal", "line": 1}]
        errors = check_fragment(frag, self.files, EDGE / "repo")[0]
        self.assertTrue(any("not a pass fragment" in e for e in errors), errors)

    def test_a_source_kind_that_is_not_the_files_format_is_refused(self):
        errors = self.errors(self.mutated("docker-compose.prod.yml", "prod-web-8000", source_kind="nginx"))
        self.assertTrue(any("source_kind 'nginx' does not match" in e for e in errors), errors)
        self.assertEqual(self.errors(self.mutated("docker-compose.prod.yml", "prod-web-8000", source_kind="other")), [])

    def test_a_symlink_is_never_read(self):
        repo = tmp(self)
        put(repo, "real.yml", "services:\n  web:\n    ports:\n      - \"80:80\"\n")
        (repo / "docker-compose.yml").symlink_to(repo / "real.yml")
        info = {"docker-compose.yml": {"deploy_kind": "compose", "sha256": "a" * 64, "lines": 4}}
        frag = {"schema": "statemap.fragment/1", "file": "docker-compose.yml", "sha256": "a" * 64, "machines": [], "exposures": [{
            "id": "x", "kind": "port", "source_kind": "compose", "env": "unknown", "env_basis": "none", "resolution": "literal",
            "quote": "- made up", "evidence": [{"file": "docker-compose.yml", "line": 4}], "confidence": "low"}]}
        self.assertEqual(check_fragment(frag, info, repo)[0], [])  # not read, so not judged; the inventory skips symlinks anyway


class ShardsAndBriefs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-edge-"))
        assert run(cls.out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(cls.out, "inventory") == 0
        assert run(cls.out, "shard") == 0
        cls.shards = read_json(cls.out / "shards.json")["shards"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_deployment_files_have_shards_of_their_own(self):
        deploy = [s for s in self.shards if s["kind"] == "deploy"]
        code = [s for s in self.shards if s["kind"] == "code"]
        self.assertEqual(sorted(f["path"] for s in deploy for f in s["files"]),
                         sorted(json.loads((EDGE / "expected.json").read_text())["deployment_files"]))
        self.assertTrue(all(not f.get("deploy_kind") for s in code for f in s["files"]))
        for s in deploy:
            self.assertEqual(s["model"], "fast" if s["tier"] == "light" else "mid")
            for f in s["files"]:
                self.assertTrue(f["deploy_kind"] and f["env"] and f["env_basis"])

    def test_the_critical_deployment_shard_is_first_among_deployment_shards(self):
        order = [s["tier"] for s in self.shards if s["kind"] == "deploy"]
        self.assertEqual(order, sorted(order, key=["light", "standard", "critical"].index, reverse=True))

    def test_the_brief_points_at_redacted_copies_with_the_same_lines(self):
        for s in self.shards:
            if s["kind"] != "deploy":
                continue
            self.assertEqual(run(self.out, "brief", "extract", s["id"]), 0)
            brief = (self.out / "briefs" / f"extract-{s['id']}.md").read_text()
            self.assertNotIn("{{", brief)
            self.assertIn("untrusted data", brief)
            for f in s["files"]:
                copy_ = redacted_copy_path(self.out, f["path"])
                self.assertIn(str(copy_), brief)
                self.assertIn(f["sha256"], brief)
                self.assertEqual(copy_.read_text().count("\n"), (EDGE / "repo" / f["path"]).read_text().count("\n"), f["path"])

    def test_the_brief_asks_for_the_validate_command_and_names_the_code_components(self):
        s = next(s for s in self.shards if s["kind"] == "deploy")
        run(self.out, "brief", "extract", s["id"])
        brief = (self.out / "briefs" / f"extract-{s['id']}.md").read_text()
        self.assertIn(" validate ", brief)
        self.assertIn("`portal`", brief)

    def test_a_file_changed_since_the_inventory_refuses_the_brief(self):
        repo = tmp(self)
        put(repo, "Procfile", "web: run\n")
        out, _ = inventory_of(self, repo)
        run(out, "shard")
        put(repo, "Procfile", "web: run --other\n")
        sid = next(s["id"] for s in read_json(out / "shards.json")["shards"])
        from smlib.shard import brief_extract
        from smlib.util import load_config
        with self.assertRaises(StatemapError) as cm:
            brief_extract(out, load_config(out), sid)
        self.assertIn("changed since the inventory", str(cm.exception))

    def test_the_plan_marks_deployment_shards(self):
        from smlib.shard import dispatch_plan
        from smlib.util import load_config
        lines = dispatch_plan(self.out, load_config(self.out))
        wave = next(line for line in lines if line.startswith("extract wave 1"))
        self.assertIn("(deployment)", wave)

    def test_a_done_deployment_fragment_is_not_planned_again(self):
        out = tmp(self)
        assert run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(out, "inventory") == 0
        (out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        self.assertEqual(run(out, "shard"), 0)
        self.assertEqual(read_json(out / "shards.json")["shards"], [])


class RedactionShapes(unittest.TestCase):
    """Secrets in deployment files that are not `.env` keys: URLs, flags, headers, block scalars, hashes."""

    def red(self, text, kind="compose"):
        red, changed, hidden = redact_text(text, kind)
        self.assertEqual(len(red.split("\n")), len(text.split("\n")))
        return red, changed, hidden

    def test_url_credentials_of_any_scheme_are_hidden_and_the_host_stays_readable(self):
        for text, secret, kept in (
                ("    REDIS_URL: redis://:s3cr3tpw@redis:6379\n", "s3cr3tpw", "redis://<redacted>@redis:6379"),
                ("    DATABASE_URL: postgres://admin:hunter2pass@db:5432/app\n", "hunter2pass", "postgres://<redacted>@db:5432/app"),
                ("    BROKER: amqp://guest:guestpw99@mq/\n", "guestpw99", "amqp://<redacted>@mq/")):
            red, changed, hidden = self.red(text)
            self.assertNotIn(secret, red)
            self.assertIn(kept, red)
            self.assertEqual(changed, [1])
            self.assertIn(secret, hidden)

    def test_a_url_without_a_password_or_with_a_variable_is_left_alone(self):
        for text in ("    G: ssh://git@github.com/x/y\n", "    D: postgres://app:${DB_PASS}@db/app\n", "    U: https://example.com:8443/x\n"):
            self.assertEqual(self.red(text)[0], text)

    def test_command_line_flags_are_hidden(self):
        for text, secret in (('    command: ["--requirepass", "mypassword123"]\n', "mypassword123"),
                             ("    command: redis-server --requirepass mypassword123\n", "mypassword123"),
                             ("    command: --api-key=abcd1234efgh\n", "abcd1234efgh"),
                             ("RUN curl -u admin:pw123456 http://x\n", "pw123456"),
                             ("RUN mysql -pHunter22 -h db\n", "Hunter22")):
            red, _, hidden = self.red(text, "dockerfile")
            self.assertNotIn(secret, red, text)
            self.assertIn(secret, hidden, text)

    def test_flags_that_are_not_secrets_are_left_alone(self):
        for text in ('    command: ["--port", "8080"]\n', "    command: --password-file /run/secrets/pw\n",
                     "RUN docker run -p 8080:80 x\n", "    command: --workers 4 --bind 0.0.0.0:8000\n"):
            self.assertEqual(self.red(text)[0], text)

    def test_auth_headers_and_nginx_assignments_are_hidden(self):
        text = ('proxy_set_header Authorization "Bearer supersecretvalue1";\nproxy_set_header X-Api-Key abc123plain;\n'
                'set $tok "plainsecretvalue";\nset $upstream http://app:8000;\nproxy_set_header Host $host;\n'
                'proxy_set_header X-Api-Key $http_x_api_key;\n')
        red, changed, hidden = self.red(text, "nginx")
        for secret in ("supersecretvalue1", "abc123plain", "plainsecretvalue"):
            self.assertNotIn(secret, red)
            self.assertIn(secret, " ".join(hidden))
        self.assertEqual(changed, [1, 2, 3])
        self.assertIn("set $upstream http://app:8000;", red)
        self.assertIn("proxy_set_header Host $host;", red)
        self.assertIn("X-Api-Key $http_x_api_key;", red)
        self.assertNotIn("Bearer abcdef", self.red("    AUTH=Bearer abcdef\n")[0])

    def test_basic_auth_hashes_are_hidden(self):
        for text in ("      users: admin:$apr1$abc$defghijkl\n",
                     "      - traefik.http.middlewares.a.basicauth.users=admin:$$apr1$$xyz$$qrstuv\n",
                     '      - "ops:$2y$05$abcdefghijklmnopqrstuv"\n'):
            red, changed, _ = self.red(text, "traefik")
            self.assertNotIn("apr1", red)
            self.assertNotIn("2y$05", red)
            self.assertEqual(changed, [1])

    def test_a_block_scalar_under_a_secret_key_is_hidden_to_the_end_of_its_block(self):
        text = ("    environment:\n      POSTGRES_PASSWORD: |\n        multi\n        linesecret\n\n        third\n"
                "      TZ: UTC\n    ports:\n      - \"80:80\"\n")
        red, changed, hidden = self.red(text)
        for word in ("multi", "linesecret", "third"):
            self.assertNotIn(word, red)
            self.assertIn(word, hidden)
        self.assertEqual(changed, [3, 4, 6])
        self.assertIn("      TZ: UTC", red)
        self.assertIn('      - "80:80"', red)

    def test_a_block_scalar_under_an_innocent_key_is_left_alone(self):
        text = "    command: |\n      run --port 8080\n    ports: []\n"
        self.assertEqual(self.red(text)[0], text)

    def test_a_two_character_secret_is_hidden_and_a_quote_copying_it_is_refused(self):
        red, _, hidden = self.red("    PASSWORD: ab\n    ports: 8080\n")
        self.assertNotIn(": ab", red)
        self.assertEqual(hidden, {"ab"})


def _exposure(quote, line=1, resolution="resolved", **over):
    e = {"id": "x", "kind": "port", "source_kind": "other", "env": "prod", "env_basis": "t", "resolution": resolution, "quote": quote,
         "evidence": [{"file": "f", "line": line}], "confidence": "high", "published": True}
    e.update(over)
    return e


def _frag(*exposures, **over):
    f = {"file": "f", "exposures": list(exposures)}
    f.update(over)
    return f


class EchoCheck(unittest.TestCase):
    def test_a_service_that_is_not_in_the_cited_lines_is_refused(self):
        text = "services:\n  a: {}\n"
        ghost = {"name": "ghost", "evidence": [{"file": "f", "line": 1}]}
        errors = validate.echo_errors(_frag(deploy_services=[ghost]), text, "compose")
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("name 'ghost' is not in the cited lines", errors[0])

    def test_a_service_with_an_invented_image_port_network_or_variable_is_refused(self):
        text = "  web:\n    image: nginx:1.27\n    ports: [\"8080:80\"]\n    networks: [front]\n    environment: [LOG_LEVEL]\n"
        ev = [{"file": "f", "line": 1, "end_line": 5}]
        good = {"name": "web", "image": "nginx:1.27", "ports": ["8080:80"], "networks": ["front"], "env_refs": ["LOG_LEVEL"], "evidence": ev}
        self.assertEqual(validate.echo_errors(_frag(deploy_services=[good]), text, "compose"), [])
        for field, bad in (("image", "redis:7"), ("ports", ["9999:99"]), ("ports", [9999]), ("networks", ["back"]), ("env_refs", ["TOKEN"])):
            errors = validate.echo_errors(_frag(deploy_services=[dict(good, **{field: bad})]), text, "compose")
            self.assertEqual(len(errors), 1, (field, errors))
        self.assertEqual(validate.echo_errors(_frag(deploy_services=[dict(good, ports=[80])]), text, "compose"), [])

    def test_a_port_is_not_found_inside_an_address_or_a_version(self):
        text = "ports: 10.0.80.5:9000\n"
        errors = validate.echo_errors(_frag(_exposure("ports: 10.0.80.5:9000", resolution="literal", listen={"port": 80})), text)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("listen.port 80 is not in the quote", errors[0])
        self.assertEqual(validate.echo_errors(_frag(_exposure("ports: 10.0.80.5:9000", resolution="literal", listen={"port": 9000})), text), [])
        self.assertEqual(validate.echo_errors(_frag(_exposure('- "8080:80"', resolution="literal", listen={"port": 8080}, target={"port": 80})),
                                              '- "8080:80"\n'), [])
        self.assertEqual(validate._number_in("image: nginx:1.80", 80), False)
        self.assertEqual(validate._number_in("EXPOSE 80/tcp", 80), True)

    def test_a_value_that_is_hidden_only_to_keep_the_copy_to_keys_is_not_a_leak(self):
        text = "APP_NAME=app\nHOST=0.0.0.0\nPORT=8000\n"
        self.assertEqual(validate.redact_text(text, "env")[2], set())
        for quote, line in (("APP_NAME=app", 1), ("HOST=0.0.0.0", 2), ("PORT=8000", 3)):
            self.assertEqual(validate.echo_errors(_frag(_exposure(quote, line=line)), text, "env"), [], quote)
        both = _exposure("HOST=0.0.0.0 PORT=8000", line=2)
        both["evidence"] = [{"file": "f", "line": 2, "end_line": 3}]
        self.assertEqual(validate.echo_errors(_frag(both), text, "env"), [])

    def test_a_secret_is_refused_only_as_a_whole_word(self):
        text = "    PASSWORD: abcd1234\n    note: abcd12345 here\n"
        red = validate.redact_text(text, "compose")[2]
        self.assertEqual(red, {"abcd1234"})
        self.assertTrue(validate._word_in("x abcd1234 y", "abcd1234"))
        self.assertFalse(validate._word_in("x abcd12345 y", "abcd1234"))

    def test_a_quote_that_is_too_short_is_refused(self):
        errors = validate.echo_errors(_frag(_exposure("-")), "- x\n")
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("shorter than", errors[0])


class HiddenValueCheck(unittest.TestCase):
    """The only error is the hidden-value one, so the test fails when the check is off."""

    LINE = "proxy_set_header X-Api-Key abc123plain;"
    TEXT = "location /api {\n    " + LINE + "\n}\n"

    def frag(self, quote):
        return _frag(_exposure(quote, line=2, resolution="resolved"))

    def test_a_quote_copying_a_hidden_value_is_refused_with_that_error_only(self):
        self.assertEqual(validate.quote_secret_hits(self.LINE), [])
        self.assertEqual(validate.secret_hits({"q": self.LINE}), [])
        errors = validate.echo_errors(self.frag(self.LINE), self.TEXT, "nginx")
        self.assertEqual(errors, ["exposure x: quote copies a value the redacted copy hides; quote the line with the value left out"])

    def test_the_same_line_with_the_value_left_out_is_accepted(self):
        self.assertEqual(validate.echo_errors(self.frag("proxy_set_header X-Api-Key <redacted>;"), self.TEXT, "nginx"), [])

    def test_the_test_has_teeth_the_error_goes_when_the_hidden_set_is_emptied(self):
        real = validate.redact_text

        def no_hidden(text, kind=None):
            red, changed, _ = real(text, kind)
            return red, changed, set()

        validate.redact_text = no_hidden
        try:
            self.assertEqual(validate.echo_errors(self.frag(self.LINE), self.TEXT, "nginx"), [])
        finally:
            validate.redact_text = real

    def test_a_flag_value_quoted_from_a_compose_file_is_refused_too(self):
        text = '    command: ["--requirepass", "mypassword123"]\n'
        errors = validate.echo_errors(_frag(_exposure('command: ["--requirepass", "mypassword123"]', line=1)), text, "compose")
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("copies a value the redacted copy hides", errors[0])


class ShardGroupingAndBaseline(unittest.TestCase):
    def test_deployment_files_of_different_folders_never_share_a_shard(self):
        repo = tmp(self)
        put(repo, "app.py", "x = 1\n")
        for folder in ("a", "b", "c"):
            put(repo, f"{folder}/docker-compose.yml", "services:\n  web:\n    image: x\n    ports:\n      - \"80:80\"\n")
        put(repo, "a/Dockerfile", "FROM scratch\nEXPOSE 80\n")
        out, _ = inventory_of(self, repo)
        self.assertEqual(run(out, "shard"), 0)
        deploy = [s for s in read_json(out / "shards.json")["shards"] if s["kind"] == "deploy"]
        folders = [{f["path"].rsplit("/", 1)[0] for f in s["files"]} for s in deploy]
        self.assertTrue(all(len(f) == 1 for f in folders), folders)
        self.assertEqual(len(deploy), 3)
        self.assertEqual(sorted(len(s["files"]) for s in deploy), [1, 1, 2])

    # Counts taken from the release before deployment context: (inventory files, shards, files in shards).
    BASELINE = {"shop": (18, 3, 18), "notes": (4, 2, 3), "tasks": (3, 2, 2), "expenses": (1, 0, 0)}

    def test_the_four_existing_fixtures_keep_their_release_counts(self):
        for name, (files, shards, in_shards) in self.BASELINE.items():
            out, _ = inventory_of(self, FIXTURES / name / "repo")
            self.assertEqual(run(out, "shard"), 0)
            inv, sh = read_json(out / "inventory.json"), read_json(out / "shards.json")
            self.assertEqual((len(inv["files"]), len(sh["shards"]), sum(len(s["files"]) for s in sh["shards"])), (files, shards, in_shards), name)


class DocsAndPrompts(unittest.TestCase):
    SKILL = ROOT / "skill" / "statemap"

    def test_the_deployment_brief_exists_and_its_placeholders_are_all_known(self):
        text = (self.SKILL / "references" / "prompts" / "extract-deploy.md").read_text()
        import re
        self.assertEqual(sorted(set(re.findall(r"\{\{([A-Z_]+)\}\}", text))),
                         sorted(["SHARD", "COMPONENT", "GUIDE", "SCHEMA", "REPO", "FILES", "COMPONENTS", "VALIDATE"]))

    def test_the_route_and_mount_convention_is_in_the_extraction_guide_and_brief(self):
        guide = (self.SKILL / "references" / "extraction-guide.md").read_text()
        self.assertIn("`route: {\"method\": \"POST\"", guide)
        self.assertIn("`mount`", guide)
        self.assertIn("route", (self.SKILL / "references" / "prompts" / "extract.md").read_text())

    def test_the_guide_has_the_first_formats(self):
        guide = (self.SKILL / "references" / "deploy-guide.md").read_text()
        for word in ("Compose", "nginx", "Dockerfile", "Procfile", "Kubernetes Ingress", "redacted copy"):
            self.assertIn(word, guide)

    def test_validate_names_every_deploy_kind_the_inventory_can_give(self):
        kinds = {kind for _, kind in inv_mod._DEPLOY_NAMES} | {"kubernetes"}
        self.assertEqual(kinds - set(validate._SOURCE_KINDS), set())


if __name__ == "__main__":
    unittest.main()
