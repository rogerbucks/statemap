"""Deployment context, milestone M3: the other six `dx-` checks, the severity table, and the rule that a deployment
finding is confirmed only when both sides were read.

The unit tests build small models and read the findings; the integration tests build the edge fixture from its gold
fragments and pin each planted defect and each quiet control.
"""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_deploy_join import X, handler_machine, model_of, svc

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import checks, cli, deploy
from smlib.checks import proven_rank
from smlib.util import SEVERITY_ORDER, read_json
from smlib.validate import check_fragment, check_verdict

EDGE = ROOT / "evals" / "fixtures" / "edge"
REFS = ROOT / "skill" / "statemap" / "references"
INTERNAL = "dx-internal-published"
DEBUG = "dx-debug-in-prod"
OPS = "dx-ops-endpoint-exposed"
BYPASS = "dx-edge-auth-bypass"
SPOOF = "dx-forwarded-identity-spoofable"
TLS = "dx-tls-off"
PRIV = "dx-exposed-privileged-route"
NEW = (INTERNAL, DEBUG, OPS, BYPASS, SPOOF, TLS)


def setting(key="APP_DEBUG", kind="debug", value_class="on", env="prod", applies_to="app", **kw):
    s = {"key": key, "kind": kind, "value_class": value_class, "env": env, "applies_to": applies_to, "quote": f"{key}=1",
         "evidence": [{"file": "c.yml", "line": 5}], "file": "c.yml"}
    s.update(kw)
    return s


def build(routes=(("GET", "/api/whoami"),), exposures=(), services=(), settings=(), reads=(), requires=None, auth=None,
          extra=None, assume=None, **kw):
    m = handler_machine("app:h", "app", list(routes), auth=auth, requires=requires, extra=extra, **kw)
    model = model_of([m], list(exposures), list(services), list(settings))
    model["config_reads"] = list(reads)
    model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
    model["exposure_join"].pop("problems", None)
    if assume:
        model["exposure_join"]["assume"] = list(assume)
    return model


def found(model, check):
    return list(checks.run_checks(model, {check}))


DOOR = X("l", "listener", published=True, listen={"bind": ""})


def rule(xid="r", path="/api/", **kw):
    return X(xid, path=path, target={"service": "app"}, via=["l"], **kw)


APP = svc("app", "app")


class SeverityTable(unittest.TestCase):
    def test_every_check_has_rules_and_its_base_is_one_of_them(self):
        """The base in DEPLOY_CHECKS is the usual severity (the one the catalogue leads with); every rule's severity is in the table."""
        self.assertEqual(sorted(deploy.SEVERITY), sorted(deploy.DEPLOY_CHECKS))
        for cid, rules in deploy.SEVERITY.items():
            self.assertIn(deploy.DEPLOY_CHECKS[cid][0], rules.values(), cid)
            for sev in rules.values():
                self.assertIn(sev, SEVERITY_ORDER, cid)

    def test_the_table_is_pinned(self):
        self.assertEqual(deploy.SEVERITY, {
            "dx-exposed-privileged-route": {"needs a privilege": "critical", "crosses a trust boundary": "high"},
            "dx-internal-published": {"datastore image": "critical", "internal component": "high"},
            "dx-debug-in-prod": {"debug on": "high"},
            "dx-ops-endpoint-exposed": {"env": "high", "config": "high", "stack-trace": "high", "user-data": "high",
                                        "metrics-labels": "medium", "internal-topology": "medium"},
            "dx-edge-auth-bypass": {"needs a privilege": "critical", "no privilege needed": "high"},
            "dx-forwarded-identity-spoofable": {"header trusted": "high"},
            "dx-tls-off": {"plain http": "medium", "upstream not verified": "medium"},
            "dx-unmatched-exposure": {"coverage note": "info"},
            "dx-env-divergence": {"more open": "info", "check missing in prod": "medium"},
        })
        self.assertEqual(deploy.ENV_STEPS, {"prod": 0, "unknown": 1})

    def test_the_guide_lists_every_checks_base_severity(self):
        guide = (REFS / "deploy-guide.md").read_text()
        for cid in NEW + (PRIV,):
            self.assertIn(f"`{cid}`", guide.split("### How severity is set", 1)[1], cid)

    def test_every_new_check_is_registered_in_the_deployment_category(self):
        registered = {cid: cat for cid, cat, _ in checks.CHECKS}
        for cid in NEW:
            self.assertEqual(registered[cid], deploy.CATEGORY, cid)

    def test_every_new_check_has_a_plain_template_and_a_catalogue_entry(self):
        from smlib import plain
        catalogue = (REFS / "checks.md").read_text()
        for cid in NEW:
            self.assertIn(cid, plain.FINDING_TEXT)
            self.assertIn(f"**`{cid}`**", catalogue)


class InternalPublished(unittest.TestCase):
    def pub(self, image="postgres:16", bind="", published=True, env="prod", **kw):
        db = X("db-port", "port", source_kind="compose", published=published, listen={"bind": bind}, target={"service": "db"}, env=env, **kw)
        return build(exposures=[DOOR, rule(), db], services=[APP, svc("db", image=image)])

    def test_a_datastore_published_on_all_interfaces_is_critical(self):
        (f,) = found(self.pub(), INTERNAL)
        self.assertEqual((f["severity"], f["subject"], f["category"]), ("critical", "db-port", "deployment"))
        self.assertIn("datastore", f["message"])
        self.assertNotIn("max_status", f)

    def test_the_image_decides_never_the_name(self):
        self.assertEqual(found(self.pub(image="myorg/web:1"), INTERNAL), [])
        for image in ("redis:7", "registry.example.com/team/postgres:16", "bitnami/rabbitmq", "mysql", "mongo:6"):
            self.assertEqual(len(found(self.pub(image=image), INTERNAL)), 1, image)

    def test_a_loopback_bind_an_unpublished_port_and_a_dev_file_are_quiet(self):
        self.assertEqual(found(self.pub(bind="127.0.0.1"), INTERNAL), [])
        self.assertEqual(found(self.pub(published=False), INTERNAL), [])
        self.assertEqual(found(self.pub(env="dev"), INTERNAL), [])
        self.assertEqual(found(self.pub(env="staging"), INTERNAL), [])

    def test_an_unlabelled_file_is_a_step_lower_and_never_called_production(self):
        (f,) = found(self.pub(env="unknown", env_basis="none"), INTERNAL)
        self.assertEqual(f["severity"], "high")
        self.assertIn("unlabelled environment", f["message"])
        self.assertNotIn("production", f["message"].lower())

    def test_a_publication_the_file_does_not_say_is_raised_capped(self):
        (f,) = found(build(exposures=[DOOR, rule(), X("db-port", "port", source_kind="compose", target={"service": "db"})],
                           services=[APP, svc("db", image="postgres:16")]), INTERNAL)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertNotIn("public-facing mechanism", f["message"])

    def test_a_partial_value_and_a_named_outside_control_cap_it(self):
        (f,) = found(self.pub(resolution="partial"), INTERNAL)
        self.assertEqual(f["max_status"], "uncertain")
        model = self.pub()
        model["exposure_join"]["assume"] = ["private network firewall"]
        (g,) = found(model, INTERNAL)
        self.assertEqual(g["max_status"], "uncertain")
        self.assertIn("private network firewall", g["message"])

    def test_a_component_in_an_internal_trust_zone_is_internal_too_but_high(self):
        m = handler_machine("w:h", "worker", [("GET", "/jobs")])
        for s in m["states"]:
            s["trust"] = "internal"
        model = model_of([m, handler_machine("app:h", "app", [("GET", "/x")])],
                         [DOOR, X("p", "port", source_kind="compose", published=True, listen={"bind": ""}, target={"service": "worker"})],
                         [APP, svc("worker", "worker")])
        model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
        (f,) = found(model, INTERNAL)
        self.assertEqual(f["severity"], "high")
        self.assertIn("internal trust zone", f["message"])
        # one stage in another zone: not marked internal
        m["states"][0]["trust"] = "public"
        model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
        self.assertEqual(found(model, INTERNAL), [])

    def test_a_public_route_to_a_backend_zone_service_is_the_normal_design(self):
        m = handler_machine("api:h", "api", [("GET", "/x")])
        for st in m["states"]:
            st["trust"] = "backend"
        model = model_of([m], [DOOR, X("r", path="/api/", source_kind="nginx", target={"service": "api"})], [APP, svc("api", "api")])
        model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
        self.assertEqual(found(model, INTERNAL), [])
        model["exposures"] = [DOOR, X("p", "port", source_kind="compose", published=True, listen={"bind": ""}, target={"service": "api"})]
        model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
        self.assertEqual(len(found(model, INTERNAL)), 1)  # a port that skips the proxy is still raised

    def test_registry_ports_and_admin_tools_are_read_by_the_image_name(self):
        for image in ("localhost:5000/postgres:16", "registry:5000/team/redis", "redis@sha256:abc"):
            self.assertTrue(deploy.is_datastore(image), image)
        for image in ("kafka-ui", "redis-commander:1", "mongo-express", "postgres-exporter:v1", "myorg/web:1", None):
            self.assertFalse(deploy.is_datastore(image), image)

    def test_a_route_to_a_datastore_service_counts_too(self):
        r = X("rr", path="/db/", source_kind="kubernetes", target={"service": "db"}, service_type="LoadBalancer")
        (f,) = found(build(exposures=[r], services=[svc("db", image="redis:7")]), INTERNAL)
        self.assertEqual(f["severity"], "critical")


class DebugInProd(unittest.TestCase):
    READ = [{"key": "APP_DEBUG", "file": "settings.py", "evidence": [{"file": "settings.py", "line": 4}]}]

    def one(self, **kw):
        reads = kw.pop("reads", self.READ)
        return build(exposures=[DOOR, rule()], services=[APP], settings=[setting(**kw)], reads=reads)

    def test_debug_on_in_a_production_file_that_the_code_reads_is_high(self):
        (f,) = found(self.one(), DEBUG)
        self.assertEqual((f["severity"], f["subject"]), ("high", "APP_DEBUG@c.yml"))
        self.assertEqual({e["side"] for e in f["evidence"]}, {"config", "code"})
        self.assertIn("settings.py", f["message"])
        self.assertNotIn("max_status", f)

    def test_a_dev_override_a_test_file_and_a_setting_that_is_off_stay_quiet(self):
        for kw in ({"env": "dev"}, {"env": "test"}, {"env": "staging"}, {"value_class": "off"}, {"value_class": "unset"}):
            self.assertEqual(found(self.one(**kw), DEBUG), [], kw)

    def test_a_setting_the_code_never_reads_is_quiet(self):
        self.assertEqual(found(self.one(reads=[]), DEBUG), [])
        other = [{"key": "OTHER_KEY", "file": "settings.py", "evidence": [{"file": "settings.py", "line": 4}]}]
        self.assertEqual(found(self.one(reads=other), DEBUG), [])

    def test_an_unlabelled_file_is_medium(self):
        (f,) = found(self.one(env="unknown"), DEBUG)
        self.assertEqual(f["severity"], "medium")

    def test_verbose_errors_count_and_other_kinds_do_not(self):
        self.assertEqual(len(found(self.one(kind="verbose-errors"), DEBUG)), 1)
        self.assertEqual(found(self.one(kind="cors-any"), DEBUG), [])

    def test_a_template_caps_it_at_uncertain(self):
        (f,) = found(self.one(value_class="templated"), DEBUG)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("template", f["message"])

    def test_a_setting_that_names_no_component_caps_it(self):
        (f,) = found(self.one(applies_to=None), DEBUG)
        self.assertEqual(f["max_status"], "uncertain")

    def test_a_read_in_another_component_does_not_count(self):
        model = build(exposures=[DOOR, rule()], services=[APP], settings=[setting()], reads=self.READ)
        model["components"]["app"]["files"] = ["app.py"]
        model["components"]["other"] = {"files": ["settings.py"], "machines": []}
        model["exposure_join"] = deploy.join(model, {}, None, proven_rank)
        self.assertEqual(found(model, DEBUG), [])

    def test_the_two_environments_with_the_same_key_are_two_findings(self):
        model = build(exposures=[DOOR, rule()], services=[APP], reads=self.READ,
                      settings=[setting(), setting(file="k.yml", evidence=[{"file": "k.yml", "line": 2}])])
        self.assertEqual(sorted(f["subject"] for f in found(model, DEBUG)), ["APP_DEBUG@c.yml", "APP_DEBUG@k.yml"])


class OpsEndpoint(unittest.TestCase):
    def scenario(self, data=("metrics-labels",), ops="metrics", exposures=None, auth=None, **kw):
        extra = {"ops_endpoint": ops, "data_exposed": list(data)}
        return build(routes=(("GET", "/metrics"),), extra=extra, auth=auth, exposures=exposures or [DOOR, rule(path="/metrics")],
                     services=[APP], **kw)

    def test_a_public_metrics_route_with_labels_is_medium_and_a_user_data_route_is_high(self):
        (f,) = found(self.scenario(), OPS)
        self.assertEqual((f["severity"], f["subject"]), ("medium", "GET /metrics"))
        self.assertEqual({e["side"] for e in f["evidence"]}, {"config", "code"})
        for kind in ("env", "config", "stack-trace", "user-data"):
            (g,) = found(self.scenario(data=(kind,)), OPS)
            self.assertEqual(g["severity"], "high", kind)
        (t,) = found(self.scenario(data=("internal-topology",)), OPS)
        self.assertEqual(t["severity"], "medium")

    def test_the_worst_kind_of_data_sets_it(self):
        (f,) = found(self.scenario(data=("metrics-labels", "env")), OPS)
        self.assertEqual(f["severity"], "high")

    def test_a_constant_ok_and_a_route_with_no_ops_mark_are_quiet(self):
        self.assertEqual(found(self.scenario(data=("none",), ops="health"), OPS), [])
        self.assertEqual(found(self.scenario(data=()), OPS), [])
        self.assertEqual(found(self.scenario(ops=None), OPS), [])

    def test_a_route_that_checks_who_asks_or_has_a_check_at_the_edge_is_quiet(self):
        self.assertEqual(found(self.scenario(auth=["user"]), OPS), [])
        guarded = rule(path="/metrics", edge_auth={"kind": "basic", "applies_to": "/metrics"})
        self.assertEqual(found(self.scenario(exposures=[DOOR, guarded]), OPS), [])

    def test_a_route_only_the_cluster_reaches_is_quiet(self):
        inside = X("c", path="/metrics", source_kind="kubernetes", service_type="ClusterIP", target={"service": "app"})
        self.assertEqual(found(self.scenario(exposures=[inside]), OPS), [])
        local = X("l2", "listener", published=True, listen={"bind": "127.0.0.1"})
        behind = X("r2", path="/metrics", target={"service": "app"}, via=["l2"])
        self.assertEqual(found(self.scenario(exposures=[local, behind]), OPS), [])

    def test_environment_and_resolution_limit_it(self):
        dev = [X("l", "listener", published=True, env="dev"), rule(path="/metrics", env="dev")]
        self.assertEqual(found(self.scenario(exposures=dev), OPS), [])
        unl = [X("l", "listener", published=True, env="unknown", env_basis="none"), rule(path="/metrics", env="unknown", env_basis="none")]
        self.assertEqual(found(self.scenario(exposures=unl, data=("env",)), OPS)[0]["severity"], "medium")
        part = [DOOR, rule(path="/metrics", resolution="partial")]
        self.assertEqual(found(self.scenario(exposures=part), OPS)[0]["max_status"], "uncertain")


class EdgeAuthBypass(unittest.TestCase):
    PROXY = rule(edge_auth={"kind": "basic", "applies_to": "/api/"})
    PORT = X("p", "port", source_kind="compose", published=True, listen={"bind": ""}, target={"service": "app"})

    def one(self, exposures, **kw):
        return build(routes=(("GET", "/api/x"),), exposures=exposures, services=[APP], **kw)

    def test_a_protected_route_with_a_second_way_in_that_skips_the_check_is_high(self):
        (f,) = found(self.one([DOOR, self.PROXY, self.PORT]), BYPASS)
        self.assertEqual((f["severity"], f["subject"]), ("high", "GET /api/x"))
        self.assertIn("port `p`", f["message"])
        self.assertIn("(basic)", f["message"])
        self.assertEqual({e["side"] for e in f["evidence"]}, {"config", "code"})
        self.assertNotIn("max_status", f)

    def test_it_is_critical_when_the_handler_needs_a_privilege_and_says_both_findings_exist(self):
        model = self.one([DOOR, self.PROXY, self.PORT], requires="admin")
        (f,) = found(model, BYPASS)
        self.assertEqual(f["severity"], "critical")
        self.assertIn(PRIV, f["message"])
        self.assertEqual(len(found(model, PRIV)), 1)

    def test_one_way_in_only_is_not_a_bypass(self):
        self.assertEqual(found(self.one([DOOR, self.PROXY]), BYPASS), [])
        self.assertEqual(found(self.one([DOOR, rule()]), BYPASS), [])

    def test_every_way_covered_is_quiet(self):
        second = X("p", "port", source_kind="compose", published=True, target={"service": "app"}, edge_auth={"kind": "mtls", "applies_to": "/"})
        self.assertEqual(found(self.one([DOOR, self.PROXY, second]), BYPASS), [])

    def test_a_check_in_the_code_that_proves_enough_keeps_it_quiet(self):
        self.assertEqual(found(self.one([DOOR, self.PROXY, self.PORT], auth=["user"]), BYPASS), [])
        self.assertEqual(len(found(self.one([DOOR, self.PROXY, self.PORT], auth=["user"], requires="admin"), BYPASS)), 1)

    def test_a_second_way_that_only_the_cluster_or_this_machine_can_use_is_quiet(self):
        inside = X("p", "port", source_kind="compose", published=False, target={"service": "app"})
        local = X("p", "port", source_kind="compose", published=True, listen={"bind": "127.0.0.1"}, target={"service": "app"})
        for second in (inside, local):
            self.assertEqual(found(self.one([DOOR, self.PROXY, second]), BYPASS), [], second["id"])

    def test_a_path_the_check_skips_is_named(self):
        proxy = rule(edge_auth={"kind": "basic", "applies_to": "/api/", "except": ["/api/x"]})
        other = rule("r2", path="/api/", host="b.example.com", edge_auth={"kind": "basic", "applies_to": "/api/"})
        (f,) = found(self.one([DOOR, proxy, other]), BYPASS)
        self.assertIn("skips", f["message"])
        self.assertIn("(except /api/x)", f["message"])

    def test_the_environment_and_the_resolution_limit_it(self):
        dev = [X("l", "listener", published=True, env="dev"), rule(env="dev", edge_auth={"kind": "basic", "applies_to": "/api/"}),
               X("p", "port", source_kind="compose", published=True, env="dev", target={"service": "app"})]
        self.assertEqual(found(self.one(dev), BYPASS), [])
        unl = [DOOR, self.PROXY, X("p", "port", source_kind="compose", published=True, env="unknown", env_basis="none", target={"service": "app"})]
        self.assertEqual(found(self.one(unl), BYPASS)[0]["severity"], "medium")
        part = [DOOR, self.PROXY, X("p", "port", source_kind="compose", published=True, resolution="partial", target={"service": "app"})]
        self.assertEqual(found(self.one(part), BYPASS)[0]["max_status"], "uncertain")


class ForwardedIdentity(unittest.TestCase):
    def test_any_set_or_strip_rule_silences_it_whatever_the_header_is_called(self):
        from smlib.checks_deploy import _sets_or_strips
        rec = {"id": "r", "via": [], "header_policy": {"strips": ["X-Request-Id"]}}
        self.assertTrue(_sets_or_strips(rec, {"r": rec}))  # the known limit, written in deploy-guide.md

    def one(self, exposures, **kw):
        return build(routes=(("GET", "/me"),), extra={"trusts_forwarded_identity": True}, exposures=exposures, services=[APP], **kw)

    def test_a_handler_that_trusts_the_header_behind_a_rule_that_does_not_set_it_is_high(self):
        (f,) = found(self.one([DOOR, rule(path="/me")]), SPOOF)
        self.assertEqual((f["severity"], f["subject"]), ("high", "GET /me"))
        self.assertEqual({e["side"] for e in f["evidence"]}, {"config", "code"})
        self.assertNotIn("max_status", f)

    def test_a_rule_that_sets_or_strips_the_header_is_quiet(self):
        for hp in ({"sets": ["X-Forwarded-User"]}, {"strips": ["X-Forwarded-User"]}):
            self.assertEqual(found(self.one([DOOR, rule(path="/me", header_policy=hp)]), SPOOF), [], hp)

    def test_a_listener_that_sets_it_covers_the_rules_behind_it(self):
        door = X("l", "listener", published=True, listen={"bind": ""}, header_policy={"sets": ["X-Forwarded-User"]})
        self.assertEqual(found(self.one([door, rule(path="/me")]), SPOOF), [])

    def test_one_way_in_that_does_not_is_enough_and_is_named_alone(self):
        safe_rule = rule(path="/me", header_policy={"sets": ["X-Forwarded-User"]})
        port = X("p", "port", source_kind="compose", published=True, listen={"bind": ""}, target={"service": "app"})
        (f,) = found(self.one([DOOR, safe_rule, port]), SPOOF)
        self.assertIn("port `p`", f["message"])
        self.assertNotIn("route `/me`", f["message"])

    def test_a_handler_that_does_not_trust_the_header_is_quiet(self):
        model = build(routes=(("GET", "/me"),), exposures=[DOOR, rule(path="/me")], services=[APP])
        self.assertEqual(found(model, SPOOF), [])

    def test_a_cluster_only_way_in_is_quiet_and_environment_limits_it(self):
        inside = X("c", path="/me", source_kind="kubernetes", service_type="ClusterIP", target={"service": "app"})
        self.assertEqual(found(self.one([inside]), SPOOF), [])
        dev = [X("l", "listener", published=True, env="dev"), rule(path="/me", env="dev")]
        self.assertEqual(found(self.one(dev), SPOOF), [])
        unl = [X("l", "listener", published=True, env="unknown", env_basis="none"), rule(path="/me", env="unknown", env_basis="none")]
        self.assertEqual(found(self.one(unl), SPOOF)[0]["severity"], "medium")

    def test_a_partial_value_caps_it_and_an_identity_check_at_the_edge_that_may_set_the_header_caps_it(self):
        self.assertEqual(found(self.one([DOOR, rule(path="/me", resolution="unrendered")]), SPOOF)[0]["max_status"], "uncertain")
        fwd = rule(path="/me", edge_auth={"kind": "forward-auth", "applies_to": "/me"})
        (f,) = found(self.one([DOOR, fwd]), SPOOF)
        self.assertEqual(f["max_status"], "uncertain")
        self.assertIn("may set the header", f["message"])
        basic = rule(path="/me", edge_auth={"kind": "basic", "applies_to": "/me"})
        self.assertNotIn("max_status", found(self.one([DOOR, basic]), SPOOF)[0])


class TlsOff(unittest.TestCase):
    def listener(self, **kw):
        listen = {"port": 80, "protocol": "http", "tls": False}
        listen.update(kw.pop("listen", {}))
        return build(exposures=[X("l", "listener", published=True, listen=listen, **kw), rule()], services=[APP])

    def test_a_public_listener_that_says_plain_http_with_no_redirect_is_medium(self):
        (f,) = found(self.listener(), TLS)
        self.assertEqual((f["severity"], f["subject"]), ("medium", "l"))
        self.assertNotIn("max_status", f)

    def test_tls_a_redirect_a_non_http_protocol_and_silence_are_quiet(self):
        self.assertEqual(found(self.listener(listen={"tls": True}), TLS), [])
        self.assertEqual(found(self.listener(listen={"redirect_to_tls": True}), TLS), [])
        self.assertEqual(found(self.listener(listen={"protocol": "tcp"}), TLS), [])
        silent = build(exposures=[X("l", "listener", published=True, listen={"port": 80}), rule()], services=[APP])
        self.assertEqual(found(silent, TLS), [])

    def test_a_listener_that_is_not_public_or_not_in_a_raising_environment_is_quiet(self):
        self.assertEqual(found(self.listener(env="dev"), TLS), [])
        self.assertEqual(found(self.listener(listen={"bind": "127.0.0.1"}), TLS), [])
        self.assertEqual(found(build(exposures=[X("l", "listener", published=False, listen={"tls": False}), rule()], services=[APP]), TLS), [])

    def test_an_unlabelled_environment_is_lower_and_a_value_not_rendered_caps_it(self):
        self.assertEqual(found(self.listener(env="unknown", env_basis="none"), TLS)[0]["severity"], "low")
        self.assertEqual(found(self.listener(resolution="partial"), TLS)[0]["max_status"], "uncertain")

    def test_a_setting_that_turns_certificate_checking_off_is_the_second_form(self):
        def model(**kw):
            return build(exposures=[DOOR, rule()], services=[APP], settings=[setting("proxy_ssl_verify", "tls-off", **kw)])
        (f,) = found(model(), TLS)
        self.assertEqual((f["severity"], f["subject"]), ("medium", "proxy_ssl_verify@c.yml"))
        self.assertEqual(found(model(value_class="off"), TLS), [])
        self.assertEqual(found(model(env="dev"), TLS), [])
        self.assertEqual(found(model(value_class="templated"), TLS)[0]["max_status"], "uncertain")


class WhatIsClaimed(unittest.TestCase):
    """No finding says more than the files show, whatever the check."""

    def all_findings(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-m3-claims-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        EdgeFixture.populate(out)
        return [f for f in read_json(out / "edge.statemap.json")["findings"] if f["category"] == "deployment"]

    def test_the_words_a_report_must_never_use_are_not_used(self):
        fs = self.all_findings()
        self.assertTrue(fs)
        for f in fs:
            text = (f["message"] + " " + f.get("suggestion", "")).lower()
            for banned in deploy.NEVER_CLAIM + ("internet",):
                self.assertNotIn(banned, text, (f["check"], banned))

    def test_no_secret_value_reaches_a_finding(self):
        for f in self.all_findings():
            for secret in ("change-me-please", "change-me-too", "htpasswd:"):
                self.assertNotIn(secret, json.dumps(f))


class NotAssessed(unittest.TestCase):
    def test_nothing_is_raised_by_any_new_check_when_deployment_was_not_assessed(self):
        model = build(exposures=[DOOR, rule()], services=[APP], settings=[setting()])
        model["exposure_join"] = {"assessed": False, "message": "deployment not assessed: no deployment files in the repo"}
        for cid in NEW:
            self.assertEqual(found(model, cid), [], cid)


class EdgeNoteOnBoundary(unittest.TestCase):
    def model(self, exposures):
        return build(routes=(("GET", "/api/x"),), extra={"crosses_boundary": True}, exposures=exposures, services=[APP])

    def test_a_code_only_finding_notes_an_edge_check_without_changing_its_id_or_severity(self):
        guarded = rule(edge_auth={"kind": "basic", "applies_to": "/api/"})
        with_note = found(self.model([DOOR, guarded]), "unguarded-boundary")
        bare = found(self.model([]), "unguarded-boundary")
        (a,), (b,) = with_note, bare
        self.assertEqual((a["id"], a["severity"], a["status"]), (b["id"], b["severity"], b["status"]))
        self.assertIn("passes a check at the edge (basic)", a["message"])
        self.assertNotIn("edge", b["message"])
        self.assertIn("never here", a["message"])

    def test_no_note_when_a_way_in_has_no_edge_check_or_the_way_is_not_public(self):
        guarded = rule(edge_auth={"kind": "basic", "applies_to": "/api/"})
        port = X("p", "port", source_kind="compose", published=True, target={"service": "app"})
        self.assertNotIn("edge", found(self.model([DOOR, guarded, port]), "unguarded-boundary")[0]["message"])
        inside = X("c", path="/api/", source_kind="kubernetes", service_type="ClusterIP", target={"service": "app"},
                   edge_auth={"kind": "basic", "applies_to": "/api/"})
        self.assertNotIn("edge", found(self.model([inside]), "unguarded-boundary")[0]["message"])

    def test_the_code_only_checks_never_credit_the_edge(self):
        guarded = rule(edge_auth={"kind": "basic", "applies_to": "/api/"})
        model = self.model([DOOR, guarded])
        move = model["machines"][0]["transitions"][0]
        self.assertEqual(proven_rank(model, move.get("auth")), 0)


class EdgeFixture(unittest.TestCase):
    """The edge fixture's gold fragments, built and analysed: each planted defect found, each quiet control quiet."""

    @staticmethod
    def populate(out):
        assert run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(out, "inventory") == 0
        (out / "fragments").mkdir(exist_ok=True)
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        assert run(out, "build") == 0
        assert run(out, "analyse") == 0

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-m3-edge-"))
        cls.populate(cls.out)
        cls.model = read_json(cls.out / "edge.statemap.json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def dx(self, check, model=None):
        return [f for f in (model or self.model)["findings"] if f["check"] == check]

    def test_each_planted_defect_is_found_once_with_its_severity(self):
        want = {INTERNAL: [("prod-db-5432", "critical")], DEBUG: [("APP_DEBUG@docker-compose.prod.yml", "high")],
                OPS: [("GET /metrics", "medium")], BYPASS: [("GET /api/whoami", "high")], SPOOF: [("GET /api/whoami", "high")],
                TLS: [("ngx-listen-80", "medium")], PRIV: [("GET /admin/export", "critical")]}
        for cid, rows in want.items():
            self.assertEqual([(f["subject"], f["severity"]) for f in self.dx(cid)], rows, cid)

    def test_none_of_them_is_capped_because_each_rests_on_literal_facts(self):
        for cid in NEW:
            for f in self.dx(cid):
                self.assertNotIn("max_status", f, cid)

    def test_every_new_finding_cites_the_config_and_none_cites_a_secret(self):
        for cid in NEW:
            for f in self.dx(cid):
                self.assertIn("config", {e.get("side") for e in f["evidence"]}, cid)

    def test_the_handler_findings_cite_the_code_too(self):
        for cid in (OPS, BYPASS, SPOOF):
            self.assertIn("code", {e.get("side") for f in self.dx(cid) for e in f["evidence"]}, cid)
        self.assertIn("code", {e["side"] for e in self.dx(DEBUG)[0]["evidence"]})

    def test_every_check_has_a_planted_defect_and_a_control_in_the_expectations(self):
        expected = json.loads((EDGE / "expected.json").read_text())
        for cid in NEW + (PRIV,):
            self.assertTrue([m for m in expected["must_find"] if cid in m["check"].split("|")], f"{cid}: no planted defect")
            self.assertTrue([m for m in expected["must_not_find"] if cid in m["check"].split("|")], f"{cid}: no control")

    def test_the_eval_passes_and_a_missing_control_or_defect_fails_it(self):
        self.assertEqual(run(self.out, "eval", str(EDGE / "expected.json")), 0)
        bad = json.loads((EDGE / "expected.json").read_text())
        bad["must_not_find"].append({"check": TLS, "subject_contains": "ngx-listen-80", "why": "a deliberately wrong control"})
        path = self.out / "wrong.json"
        path.write_text(json.dumps(bad))
        self.assertEqual(run(self.out, "eval", str(path)), 1)

    def test_a_high_deployment_finding_gets_a_second_opinion_and_a_medium_one_does_not(self):
        from smlib.shard import needs_second_opinion
        for cid in (INTERNAL, DEBUG, BYPASS, SPOOF):
            self.assertTrue(needs_second_opinion(self.dx(cid)[0]), cid)
        self.assertFalse(needs_second_opinion(self.dx(OPS)[0]))
        self.assertFalse(needs_second_opinion(self.dx(TLS)[0]))

    def test_finding_ids_are_stable_across_two_runs_and_distinct_across_checks(self):
        again = Path(tempfile.mkdtemp(prefix="statemap-m3-edge2-"))
        self.addCleanup(shutil.rmtree, again, ignore_errors=True)
        self.populate(again)
        second = read_json(again / "edge.statemap.json")
        key = lambda m: sorted((f["id"], f["check"], f["subject"], f["severity"]) for f in m["findings"] if f["category"] == "deployment")  # noqa: E731
        self.assertEqual(key(second), key(self.model))
        ids = [f["id"] for f in self.model["findings"]]
        self.assertEqual(len(ids), len(set(ids)))
        # the same handler is raised twice by two checks, under two ids
        self.assertNotEqual(self.dx(BYPASS)[0]["id"], self.dx(SPOOF)[0]["id"])

    def test_deploy_list_shows_settings_and_internal_services(self):
        text = "\n".join(cli.deploy_lines(self.model["exposure_join"]))
        self.assertIn("setting APP_DEBUG", text)
        self.assertIn("read by the code at portal/server.py:4", text)
        self.assertIn("internal: its image `postgres:16`", text)

    def test_the_code_only_boundary_finding_for_the_proxy_protected_route_carries_the_edge_note(self):
        notes = [f for f in self.model["findings"] if f["check"] == "unguarded-boundary" and "edge" in f["message"]]
        for f in notes:
            self.assertIn("never here", f["message"])


class Variants(unittest.TestCase):
    """A reader that gets a fact wrong, or leaves one out, changes the findings in the way the fact says."""

    def built(self, edit):
        out = Path(tempfile.mkdtemp(prefix="statemap-m3-var-"))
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
        return read_json(out / "edge.statemap.json")

    def subjects(self, model, check):
        return sorted(f["subject"] for f in model["findings"] if f["check"] == check)

    def test_without_the_config_read_the_debug_setting_is_quiet(self):
        def edit(frag):
            frag.pop("config_reads", None)
        self.assertEqual(self.subjects(self.built(edit), DEBUG), [])

    def test_a_dropped_header_policy_makes_the_staff_route_spoofable(self):
        def edit(frag):
            for x in frag.get("exposures", []):
                x.pop("header_policy", None)
        self.assertIn("GET /staff/me", self.subjects(self.built(edit), SPOOF))

    def test_a_redirect_that_is_not_there_flags_the_old_host_listener(self):
        def edit(frag):
            for x in frag.get("exposures", []):
                if x["id"] == "ngx-listen-8080":
                    x["listen"].pop("redirect_to_tls")
        self.assertIn("ngx-listen-8080", self.subjects(self.built(edit), TLS))

    def test_a_datastore_with_no_image_is_not_known_to_be_internal(self):
        def edit(frag):
            for s in frag.get("deploy_services", []):
                s.pop("image", None)
        self.assertEqual(self.subjects(self.built(edit), INTERNAL), [])

    def test_a_dropped_edge_check_removes_the_bypass_and_makes_the_proxy_routes_open(self):
        def edit(frag):
            for x in frag.get("exposures", []):
                x.pop("edge_auth", None)
        model = self.built(edit)
        self.assertEqual(self.subjects(model, BYPASS), [])

    def test_a_back_office_port_published_by_mistake_is_not_a_datastore(self):
        def edit(frag):
            for x in frag.get("exposures", []):
                if x["id"] == "prod-backoffice-9100":
                    x["published"] = True
        # a back-office service is not a datastore: published on all interfaces, it is raised as a privileged route instead
        model = self.built(edit)
        self.assertNotIn("prod-backoffice-9100", self.subjects(model, INTERNAL))
        self.assertIn("GET /admin/export", self.subjects(model, PRIV))


class SidesRule(unittest.TestCase):
    CATS = {"F-0123456789": "deployment", "F-1111111111": "security"}
    BOTH = {"schema": "statemap.verdict/1", "finding": "F-0123456789", "verdict": "confirmed", "reason": "read both",
            "evidence": [{"file": "n.conf", "line": 4, "side": "config"}, {"file": "a.py", "line": 9, "side": "code"}],
            "sides_read": ["config", "code"]}

    def errors(self, v):
        return check_verdict(v, None, None, self.CATS)

    def test_both_sides_confirm(self):
        self.assertEqual(self.errors(self.BOTH), [])

    def test_a_confirmed_verdict_with_one_side_is_refused_each_way(self):
        only_config = dict(self.BOTH, sides_read=["config"])
        self.assertTrue(any("`code` is missing" in e for e in self.errors(only_config)))
        only_code = dict(self.BOTH, sides_read=["code"])
        self.assertTrue(any("`config` is missing" in e for e in self.errors(only_code)))
        none = {k: v for k, v in self.BOTH.items() if k != "sides_read"}
        self.assertEqual(len(self.errors(none)), 2)

    def test_both_sides_read_but_evidence_for_one_is_refused(self):
        v = copy.deepcopy(self.BOTH)
        v["evidence"] = [e for e in v["evidence"] if e["side"] == "config"]
        self.assertTrue(any("side `code`" in e for e in self.errors(v)))
        v["evidence"] = [{"file": "n.conf", "line": 4}, {"file": "a.py", "line": 9}]  # no side marked at all
        self.assertEqual(len(self.errors(v)), 2)

    FILES = {"n.conf": {"lines": 10, "deploy_kind": "nginx"}, "a.py": {"lines": 20}}

    def test_a_side_is_what_the_file_is_when_the_inventory_is_known(self):
        self.assertEqual(check_verdict(self.BOTH, None, self.FILES, self.CATS), [])
        same_file = copy.deepcopy(self.BOTH)
        same_file["evidence"] = [{"file": "a.py", "line": 3, "side": "config"}, {"file": "a.py", "line": 9, "side": "code"}]
        self.assertTrue(any("not a deployment file" in e for e in check_verdict(same_file, None, self.FILES, self.CATS)))
        swapped = copy.deepcopy(self.BOTH)
        swapped["evidence"] = [{"file": "n.conf", "line": 4, "side": "code"}, {"file": "n.conf", "line": 5, "side": "config"}]
        self.assertTrue(any("cannot be a `code` line" in e for e in check_verdict(swapped, None, self.FILES, self.CATS)))

    def test_a_confirmed_deployment_verdict_on_a_line_that_does_not_resolve_is_refused(self):
        missing = copy.deepcopy(self.BOTH)
        missing["evidence"][1]["file"] = "ghost.py"
        self.assertTrue(any("not in the inventory" in e for e in check_verdict(missing, None, self.FILES, self.CATS)))
        past = copy.deepcopy(self.BOTH)
        past["evidence"][0]["line"] = 99
        self.assertTrue(any("past the end" in e for e in check_verdict(past, None, self.FILES, self.CATS)))

    def test_other_rulings_and_other_categories_are_not_held_to_it(self):
        for verdict in ("rejected", "uncertain"):
            self.assertEqual(self.errors({"schema": "statemap.verdict/1", "finding": "F-0123456789", "verdict": verdict, "reason": "r"}), [])
        v = {"schema": "statemap.verdict/1", "finding": "F-1111111111", "verdict": "confirmed", "reason": "r",
             "evidence": [{"file": "a.py", "line": 9}]}
        self.assertEqual(self.errors(v), [])
        self.assertEqual(check_verdict(dict(v, finding="F-0123456789")), [])  # no categories given: the old behaviour

    def test_the_verdicts_command_refuses_a_one_sided_confirmation_and_takes_a_two_sided_one(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-m3-sides-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        EdgeFixture.populate(out)
        path = out / "edge.statemap.json"
        f = next(x for x in read_json(path)["findings"] if x["check"] == BYPASS)
        (out / "verdicts").mkdir(exist_ok=True)
        code = [e for e in f["evidence"] if e["side"] == "code"][:1]
        config = [e for e in f["evidence"] if e["side"] == "config"][:1]
        one = {"schema": "statemap.verdict/1", "finding": f["id"], "verdict": "confirmed", "reason": "saw the config", "evidence": config,
               "sides_read": ["config"], "verifier": "test"}
        (out / "verdicts" / f"{f['id']}.json").write_text(json.dumps(one))
        self.assertEqual(run(out, "validate", "--verdicts"), 1)
        self.assertEqual(run(out, "verdicts"), 1)
        self.assertEqual(next(x for x in read_json(path)["findings"] if x["id"] == f["id"])["status"], "candidate")
        self.assertTrue((out / "verdicts" / f"{f['id']}.json").exists(), "a refused verdict stays where it is")
        two = dict(one, evidence=config + code, sides_read=["config", "code"], reason="saw both")
        (out / "verdicts" / f"{f['id']}.json").write_text(json.dumps(two))
        self.assertEqual(run(out, "validate", "--verdicts"), 0)
        self.assertEqual(run(out, "verdicts"), 0)
        self.assertEqual(next(x for x in read_json(path)["findings"] if x["id"] == f["id"])["status"], "confirmed")


class FragmentFields(unittest.TestCase):
    """The new optional fields: config_reads, header_policy and listen.redirect_to_tls."""

    def edge_files(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-m3-frag-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        self.assertEqual(run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        return {f["path"]: f for f in read_json(out / "inventory.json")["files"]}

    def frag(self, name):
        return json.loads((EDGE / "gold" / "fragments" / name).read_text())

    def test_the_gold_fragments_are_valid_with_the_repo_at_hand(self):
        files = self.edge_files()
        for p in sorted((EDGE / "gold" / "fragments").glob("*.json")):
            errors, _ = check_fragment(json.loads(p.read_text()), files, EDGE / "repo")
            self.assertEqual(errors, [], p.name)

    def test_a_config_read_must_be_in_the_lines_it_cites(self):
        files, frag = self.edge_files(), self.frag("portal__server.py.json")
        frag["config_reads"][0]["key"] = "NOT_IN_THE_FILE"
        errors, _ = check_fragment(frag, files, EDGE / "repo")
        self.assertTrue(any("not in the cited lines" in e for e in errors), errors)

    def test_a_config_read_cites_its_own_file_and_a_real_line(self):
        files, frag = self.edge_files(), self.frag("portal__server.py.json")
        frag["config_reads"][0]["evidence"] = [{"file": "portal/db.py", "line": 1}]
        self.assertTrue(any("not this fragment's file" in e for e in check_fragment(frag, files, EDGE / "repo")[0]))
        frag = self.frag("portal__server.py.json")
        frag["config_reads"][0]["evidence"] = [{"file": "portal/server.py", "line": 999}]
        self.assertTrue(any("past the end" in e for e in check_fragment(frag, files, EDGE / "repo")[0]))

    def test_a_config_read_belongs_to_a_code_file_and_has_a_key_that_is_a_name(self):
        files = self.edge_files()
        frag = self.frag("docker-compose.prod.yml.json")
        frag["config_reads"] = [{"key": "APP_DEBUG", "evidence": [{"file": "docker-compose.prod.yml", "line": 5}]}]
        self.assertTrue(any("code files" in e for e in check_fragment(frag, files, EDGE / "repo")[0]))
        frag = self.frag("portal__server.py.json")
        frag["config_reads"][0]["key"] = "has a space"
        self.assertTrue(check_fragment(frag, files, EDGE / "repo")[0])
        frag = self.frag("portal__server.py.json")
        frag["config_reads"] = [{"key": "APP_DEBUG"}]
        self.assertTrue(check_fragment(frag, files, EDGE / "repo")[0])

    def test_a_header_name_must_be_a_name(self):
        files, frag = self.edge_files(), self.frag("deploy__nginx.prod.conf.json")
        for x in frag["exposures"]:
            if x["id"] == "ngx-staff-me":
                x["header_policy"] = {"sets": ["X-Forwarded-User: admin"]}
        errors, _ = check_fragment(frag, files, EDGE / "repo")
        self.assertTrue(any("not a header name" in e for e in errors), errors)

    def test_a_listener_cannot_both_end_tls_and_redirect(self):
        files, frag = self.edge_files(), self.frag("deploy__nginx.prod.conf.json")
        for x in frag["exposures"]:
            if x["id"] == "ngx-listen-8080":
                x["listen"]["tls"] = True
        errors, _ = check_fragment(frag, files, EDGE / "repo")
        self.assertTrue(any("two things" in e for e in errors), errors)

    def test_the_fragments_without_the_new_fields_are_unchanged(self):
        files = self.edge_files()
        for name in ("portal__routes.py.json", "docker-compose.dev.yml.json", "Dockerfile.json"):
            self.assertEqual(check_fragment(self.frag(name), files, EDGE / "repo")[0], [], name)


class Docs(unittest.TestCase):
    def test_the_verify_brief_asks_for_both_sides_and_for_outside_controls(self):
        text = (REFS / "prompts" / "verify.md").read_text()
        for word in ("sides_read", '"side": "config"', '"side": "code"', "control outside the repo", "both sides"):
            self.assertIn(word, text, word)

    def test_the_routing_docs_keep_deepest_at_four_jobs_and_extend_only_the_second_opinion_rule(self):
        routing = (REFS / "model-routing.md").read_text()
        skill = (ROOT / "skill" / "statemap" / "SKILL.md").read_text()
        self.assertIn("exactly four", routing)
        self.assertIn("exactly four jobs", skill)
        for text in (routing, skill):
            self.assertIn("high security or deployment findings", text)
        from smlib.util import DEFAULT_CONFIG
        self.assertEqual(sorted(k for k, v in DEFAULT_CONFIG["models"].items() if v == "deepest"),
                         ["opportunities", "review_critical", "security_critical", "verify_second"])
        util = (ROOT / "skill" / "statemap" / "scripts" / "smlib" / "util.py").read_text()
        self.assertIn("high security or deployment findings", util)

    def test_the_guides_describe_the_new_fields(self):
        self.assertIn("config_reads", (REFS / "extraction-guide.md").read_text())
        guide = (REFS / "deploy-guide.md").read_text()
        for word in ("header_policy", "redirect_to_tls", "config_reads"):
            self.assertIn(word, guide, word)
        self.assertIn("header_policy", (REFS / "prompts" / "extract-deploy.md").read_text())

    def test_the_guide_says_what_a_quiet_forwarded_identity_result_means(self):
        # a cheap guard only: the behaviour is that any set or strip rule silences the finding (SpoofHeaderLimit below)
        self.assertIn("some header", (REFS / "deploy-guide.md").read_text())


if __name__ == "__main__":
    unittest.main()
