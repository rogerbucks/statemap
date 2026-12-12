"""Deployment context, milestone M2: the join. Every exposure the deployment files publish is matched to the
handlers it reaches, its scope is derived from raw fields, and the checks at the edge are accounted for.

The unit tests drive the pure functions in smlib.deploy with small made-up inputs; the integration tests build
the edge fixture from its gold fragments and pin which handler each exposure reaches.
"""

import copy
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib import cli, deploy
from smlib.checks import proven_rank
from smlib.util import read_json

EDGE = ROOT / "evals" / "fixtures" / "edge"


def X(xid, kind="route", **kw):
    """An exposure as the stitched model holds it."""
    x = {"id": xid, "kind": kind, "source_kind": "nginx", "env": "prod", "env_basis": "file name x.prod.conf",
         "resolution": "literal", "quote": "q", "evidence": [{"file": "x.conf", "line": 1}], "confidence": "high", "file": "x.conf"}
    x.update(kw)
    return x


def handler_machine(mid, component, routes, auth=None, requires=None, fuzzy=False, extra=None):
    """A machine with one entry move per route, in the shape `build` produces."""
    states = [{"id": "received", "kind": "initial"}, {"id": "answered", "kind": "terminal"}]
    if requires:
        states[1]["requires"] = requires
    trans = []
    for i, (method, path) in enumerate(routes):
        t = {"id": f"t{i}", "from": "received", "to": "answered", "event": f"{method} {path}", "channel": "http",
             "entry": True, "sources": ["observed"], "evidence": [{"file": "h.py", "line": 10 + i}]}
        if not fuzzy:
            t["route"] = {"method": method, "path": path}
        if auth:
            t["auth"] = auth
        t.update(extra or {})
        trans.append(t)
    return {"id": mid, "layer": "code", "kind": "function", "component": component, "initial": ["received"],
            "states": states, "transitions": trans, "files": [], "evidence": []}


def model_of(machines, exposures=(), services=(), settings=()):
    comps = {}
    for m in machines:
        comps.setdefault(m["component"], {"files": [], "machines": []})["machines"].append(m["id"])
    return {"machines": machines, "components": comps, "privilege_order": ["anonymous", "user", "admin", "system"],
            "exposures": list(exposures), "deploy_services": list(services), "deploy_settings": list(settings)}


def svc(name, hint=None, **kw):
    s = {"name": name, "evidence": [{"file": "x.conf", "line": 1}], "file": "x.conf"}
    if hint:
        s["component_hint"] = hint
    s.update(kw)
    return s


def joined(machines, exposures, services=(), cfg=None, inventory=None):
    return deploy.join(model_of(machines, exposures, services), cfg, inventory, proven_rank)


def reach(j, xid):
    return {m["route"]: m["quality"] for r in j["exposures"] if r["id"] == xid for m in r["matches"]}


class Paths(unittest.TestCase):
    def test_every_way_of_writing_a_parameter_gives_the_same_path(self):
        for written in ("/users/{id}", "/users/{id:int}", "/users/:id", "/users/<id>", "/users/<int:id>", "/users/[id]"):
            self.assertEqual(deploy.normalise_path(written), ["users", "{}"], written)

    def test_a_catch_all_is_the_rest_of_the_path(self):
        for written in ("/docs/*", "/docs/**", "/docs/[...slug]", "/docs/[[...slug]]", "/docs/{*rest}"):
            self.assertEqual(deploy.normalise_path(written), ["docs", "{*}"], written)

    def test_slashes_and_query_strings_do_not_make_a_different_path(self):
        self.assertEqual(deploy.normalise_path("//a//b/?x=1#top"), ["a", "b"])
        self.assertEqual(deploy.normalise_path("/a/b/"), deploy.normalise_path("/a/b"))
        self.assertEqual(deploy.normalise_path("/"), [])
        self.assertEqual(deploy.normalise_path(None), [])

    def test_case_is_kept(self):
        self.assertNotEqual(deploy.normalise_path("/Admin"), deploy.normalise_path("/admin"))

    def test_an_event_name_is_split_into_method_and_path(self):
        self.assertEqual(deploy.split_route_event("get /a/b"), ("GET", "/a/b"))
        self.assertEqual(deploy.split_route_event("* /x"), ("*", "/x"))
        self.assertIsNone(deploy.split_route_event("order.created"))
        self.assertIsNone(deploy.split_route_event("GET"))


class Regexes(unittest.TestCase):
    def test_an_ordinary_path_regex_may_be_run(self):
        rx, why = deploy.safe_regex(r"^/api/v[0-9]+/items$")
        self.assertIsNotNone(rx, why)

    def test_a_hostile_regex_is_never_run(self):
        for pattern in (r"^(a+)+$", r"^(.*)*$", r"(a|aa)+$", r"(x+x+)+y", "a" * 300, r"^(a)\1$", r"(?=a)b", "([", "",
                        r"^/((a+)a?)+$", r"^/(a?){30}a{30}$", r"(a|a)*b", "/" + ".*" * 10 + "Z", r"/\w*\w*\w*\w*Z", r"a?" * 30 + "a" * 30):
            rx, why = deploy.safe_regex(pattern)
            self.assertIsNone(rx, pattern)
            self.assertTrue(why, pattern)

    def test_a_hostile_regex_path_costs_no_time_and_is_reported_ambiguous(self):
        x = X("x", path=r"^(a+)+$", match="regex")
        start = time.monotonic()
        q, why = deploy.match_path(x, "/" + "a" * 60 + "!")
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(q, "ambiguous")
        self.assertIn("not run", why)


    def test_the_regexes_that_hang_the_re_module_come_back_quickly_as_ambiguous(self):
        start = time.monotonic()
        for pattern, text in ((r"^/((a+)a?)+$", "/" + "a" * 32 + "/b"), (r"^/(a?){30}a{30}$", "/" + "a" * 30 + "!"),
                              (r"/(a|a)*b", "/" + "a" * 40), ("/" + ".*" * 10 + "Z", "/" + "a" * 40),
                              (r"/.*.*.*.*.*.*.*.*.*.*Z", "/" + "a" * 40)):
            q, why = deploy.match_path(X("x", path=pattern, match="regex"), text)
            self.assertEqual(q, "ambiguous", pattern)
            self.assertIn("not run", why)
        self.assertLess(time.monotonic() - start, 1.0)

    def test_a_long_path_is_not_tested_against_a_regex_at_all(self):
        q, why = deploy.match_path(X("x", path=r"^/a.*b$", match="regex"), "/" + "a" * 150)
        self.assertEqual(q, "ambiguous")
        self.assertIn("longer than", why)

    def test_the_worst_pattern_the_limits_allow_is_still_fast(self):
        rx, why = deploy.safe_regex(r"/.*.*.*Z")
        self.assertIsNotNone(rx, why)
        start = time.monotonic()
        rx.search("/" + "a" * (deploy.MAX_REGEX_TEXT - 1))
        self.assertLess(time.monotonic() - start, 1.0)


class Scope(unittest.TestCase):
    def scope(self, x, others=()):
        by_id = {o["id"]: o for o in others} | {x["id"]: x}
        return deploy.derive_scope(x, by_id)[0]

    def test_a_published_port_takes_its_scope_from_its_bind_address(self):
        cases = {"": "public", "0.0.0.0": "public", "::": "public", "127.0.0.1": "host-local", "::1": "host-local",
                 "localhost": "host-local", "10.1.2.3": "cluster", "192.168.0.5": "cluster", "8.8.8.8": "public",
                 "db.internal": "unknown"}
        for bind, want in cases.items():
            x = X("p", "port", source_kind="compose", published=True, listen={"port": 80, "bind": bind})
            self.assertEqual(self.scope(x), want, bind)

    def test_a_port_nothing_publishes_is_cluster_and_an_unsaid_one_unknown(self):
        self.assertEqual(self.scope(X("p", "port", source_kind="dockerfile", published=False)), "cluster")
        self.assertEqual(self.scope(X("p", "port", source_kind="compose")), "unknown")

    def test_service_types(self):
        for st, want in (("LoadBalancer", "public"), ("NodePort", "public"), ("ClusterIP", "cluster"), ("none", "cluster"),
                         ("ExternalName", "unknown")):
            self.assertEqual(self.scope(X("s", "port", source_kind="kubernetes", service_type=st)), want, st)

    def test_source_ranges_that_are_all_private_close_a_public_mechanism(self):
        lb = X("s", "port", source_kind="kubernetes", service_type="LoadBalancer")
        self.assertEqual(self.scope(dict(lb, cidr=["10.0.0.0/8", "192.168.0.0/16"])), "cluster")
        self.assertEqual(self.scope(dict(lb, cidr=["10.0.0.0/8", "0.0.0.0/0"])), "public")
        self.assertEqual(self.scope(dict(lb, cidr=["not a range"])), "public")

    def test_an_ingress_rule_is_a_public_facing_mechanism(self):
        self.assertEqual(self.scope(X("i", source_kind="kubernetes", path="/x")), "public")
        self.assertEqual(self.scope(X("i", source_kind="kubernetes", path="/x", cidr=["10.0.0.0/8"])), "cluster")

    def test_a_route_takes_the_most_open_scope_of_its_listeners(self):
        lo = X("lo", "listener", published=True, listen={"bind": "127.0.0.1"})
        pub = X("pub", "listener", published=True, listen={"bind": ""})
        self.assertEqual(self.scope(X("r", via=["lo"], path="/a"), [lo]), "host-local")
        self.assertEqual(self.scope(X("r", via=["lo", "pub"], path="/a"), [lo, pub]), "public")

    def test_a_route_through_a_listener_that_was_not_read_is_unknown_and_a_loop_does_not_hang(self):
        self.assertEqual(self.scope(X("r", via=["gone"], path="/a")), "unknown")
        a, b = X("a", via=["b"], path="/a"), X("b", via=["a"], path="/b")
        self.assertEqual(self.scope(a, [b]), "unknown")

    def test_the_readers_own_claim_never_changes_the_derived_scope(self):
        x = X("p", "port", source_kind="compose", published=True, listen={"bind": "127.0.0.1"}, scope_claimed="public")
        self.assertEqual(self.scope(x), "host-local")


class Matching(unittest.TestCase):
    def q(self, written, public, match="prefix", source="nginx", **kw):
        return deploy.match_path(X("x", path=written, match=match, source_kind=source, **kw), public)[0]

    def test_exact_prefix_and_pattern(self):
        self.assertEqual(self.q("/healthz", "/healthz", "exact"), "exact")
        self.assertIsNone(self.q("/healthz", "/healthz/deep", "exact"))
        self.assertEqual(self.q("/api/", "/api/orders"), "prefix")
        self.assertEqual(self.q("/metrics", "/metrics"), "exact")
        self.assertEqual(self.q("/items/", "/items/{id}"), "prefix")
        self.assertEqual(self.q("/users/me/", "/users/{id}/posts"), "pattern")
        self.assertEqual(self.q("/users/me", "/users/{id}", "exact"), "pattern")
        self.assertIsNone(self.q("/api/", "/other"))

    def test_nginx_prefix_is_a_string_prefix_and_kubernetes_prefix_is_whole_elements(self):
        self.assertEqual(self.q("/api", "/apix/y", source="nginx"), "prefix")
        self.assertIsNone(self.q("/api", "/apix/y", source="kubernetes"))
        self.assertEqual(self.q("/api", "/api/y", source="kubernetes"), "prefix")
        self.assertIsNone(self.q("/api/", "/apix", source="nginx"))

    def test_a_string_prefix_that_is_not_the_whole_element_is_a_prefix_never_exact(self):
        self.assertEqual(self.q("/api", "/apiary"), "prefix")
        self.assertEqual(self.q("/api", "/api"), "exact")
        self.assertEqual(self.q("/api", "/apiary", source="traefik"), "prefix")

    def test_a_trailing_wildcard_is_a_prefix(self):
        self.assertEqual(self.q("/api/*", "/api/orders", "exact"), "prefix")

    def test_the_root_reaches_everything(self):
        self.assertEqual(self.q("/", "/anything/at/all"), "prefix")

    def test_a_trailing_slash_is_reported_ambiguous_never_forced(self):
        q, why = deploy.match_path(X("x", path="/admin/", match="prefix"), "/admin")
        self.assertEqual(q, "ambiguous")
        self.assertIn("trailing slash", why)
        q, _ = deploy.match_path(X("x", path="/admin", match="exact"), "/admin/")
        self.assertEqual(q, "ambiguous")
        # whole-element servers do not care
        self.assertEqual(self.q("/admin/", "/admin", source="kubernetes"), "exact")

    def test_a_regex_is_run_on_a_number_and_on_a_word_and_disagreement_is_ambiguous(self):
        self.assertEqual(self.q(r"^/api/v[0-9]+/", "/api/v2/x", "regex"), "pattern")
        self.assertIsNone(self.q(r"^/api/v[0-9]+/", "/other", "regex"))
        q, why = deploy.match_path(X("x", path=r"^/items/[0-9]+$", match="regex"), "/items/{id}")
        self.assertEqual(q, "ambiguous")
        self.assertIn("some values", why)

    def test_the_default_match_is_a_prefix(self):
        self.assertEqual(deploy.match_path({"path": "/a/", "source_kind": "other"}, "/a/b")[0], "prefix")


class EdgeCredit(unittest.TestCase):
    def cover(self, source, scope, public, **auth):
        r = X("r", path="/zzz", source_kind=source, edge_auth=dict({"kind": "basic", "applies_to": scope}, **auth))
        return deploy.edge_auth_for(r, {"r": r}, public)

    def test_a_string_prefix_server_covers_a_longer_name_and_a_whole_element_server_does_not(self):
        self.assertEqual(len(self.cover("nginx", "/staff", "/staffx")[0]), 1)
        self.assertEqual(len(self.cover("kubernetes", "/staff", "/staffx")[0]), 0)

    def test_a_scope_with_a_trailing_slash_does_not_cover_the_path_without_one_on_nginx(self):
        self.assertEqual(self.cover("nginx", "/admin/", "/admin")[0], [])
        self.assertEqual(len(self.cover("nginx", "/admin/", "/admin/x")[0]), 1)
        self.assertEqual(len(self.cover("kubernetes", "/admin/", "/admin")[0]), 1)

    def test_a_listener_wide_check_with_no_stated_scope_is_not_credited(self):
        listener = X("l", "listener", published=True, edge_auth={"kind": "basic"})
        r = X("r", path="/admin/", via=["l"])
        covering, skipped = deploy.edge_auth_for(r, {"l": listener, "r": r}, "/admin/x")
        self.assertEqual(covering, [])
        self.assertTrue(skipped[0]["unshown"])


class Rewrites(unittest.TestCase):
    def pub(self, rewrite, handler, **kw):
        return deploy.public_path(X("x", rewrite=rewrite, **kw), handler)

    def test_no_rewrite_is_the_same_path(self):
        self.assertEqual(self.pub("", "/orders"), "/orders")

    def test_strip_and_add(self):
        self.assertEqual(self.pub("strip /api", "/orders"), "/api/orders")
        self.assertEqual(self.pub("add /v2", "/v2/orders"), "/orders")
        self.assertEqual(self.pub("add /v2", "/orders"), deploy.NOMATCH)

    def test_a_prefix_swap(self):
        self.assertEqual(self.pub("/old -> /new", "/new/x"), "/old/x")
        self.assertEqual(self.pub("/old -> /new", "/other"), deploy.NOMATCH)

    def test_nginx_rewrite_and_proxy_pass_uri(self):
        self.assertEqual(self.pub("rewrite ^/api/(.*)$ /$1 break;", "/orders"), "/api/orders")
        self.assertEqual(self.pub("proxy_pass http://web:8000/", "/orders", path="/api/", match="prefix"), "/api/orders")
        self.assertEqual(self.pub("proxy_pass http://web:8000/v1/", "/v1/orders", path="/api/", match="prefix"), "/api/orders")
        self.assertEqual(self.pub("proxy_pass http://web:8000/v1/", "/other", path="/api/", match="prefix"), deploy.NOMATCH)

    def test_a_form_not_read_is_unknown(self):
        self.assertEqual(self.pub("lua_magic()", "/orders"), deploy.UNKNOWN)


class Services(unittest.TestCase):
    comps = {"portal", "backoffice"}

    def test_the_config_map_wins_then_the_files_hint_then_the_name(self):
        services = [svc("web", "portal"), svc("bo")]
        self.assertEqual(deploy.service_component("web", services, self.comps, {"web": "backoffice"})[0], "backoffice")
        self.assertEqual(deploy.service_component("web", services, self.comps, None)[0], "portal")
        self.assertEqual(deploy.service_component("backoffice", [], self.comps, None)[0], "backoffice")

    def test_each_failure_says_why(self):
        c, why = deploy.service_component("web", [], self.comps, {"web": "nowhere"})
        self.assertIsNone(c)
        self.assertIn("not a component", why)
        c, why = deploy.service_component("web", [svc("web", "ghost")], self.comps, None)
        self.assertIsNone(c)
        self.assertIn("ghost", why)
        c, why = deploy.service_component("db", [svc("db", image="postgres:16")], self.comps, None)
        self.assertIsNone(c)
        self.assertIn("postgres:16", why)
        c, why = deploy.service_component("billing", [], self.comps, None)
        self.assertIsNone(c)
        self.assertIn("not defined", why)


class EdgeAuth(unittest.TestCase):
    def covers(self, x, public, others=()):
        by_id = {o["id"]: o for o in others} | {x["id"]: x}
        return deploy.edge_auth_for(x, by_id, public)

    def test_a_check_covers_the_path_it_is_shown_to_cover(self):
        x = X("r", path="/api/", edge_auth={"kind": "basic", "applies_to": "/api/"})
        covering, skipped = self.covers(x, "/api/orders")
        self.assertEqual([c["kind"] for c in covering], ["basic"])
        self.assertEqual(skipped, [])
        covering, skipped = self.covers(x, "/other")
        self.assertEqual(covering, [])
        self.assertIn("does not include", skipped[0]["why"])

    def test_a_path_the_check_skips_is_not_covered(self):
        x = X("r", path="/", edge_auth={"kind": "jwt", "applies_to": "/", "except": ["/public"]})
        self.assertEqual(self.covers(x, "/public/x")[0], [])
        self.assertIn("skips", self.covers(x, "/public/x")[1][0]["why"])
        self.assertEqual(len(self.covers(x, "/private")[0]), 1)

    def test_a_route_check_with_no_scope_is_credited_for_its_own_path_only(self):
        x = X("r", path="/staff/", edge_auth={"kind": "basic"})
        self.assertEqual(len(self.covers(x, "/staff/reports")[0]), 1)
        self.assertEqual(self.covers(x, "/elsewhere")[0], [])

    def test_a_check_on_a_listener_the_route_passes_through_counts(self):
        door = X("door", "listener", edge_auth={"kind": "mtls", "applies_to": "/"})
        route = X("r", path="/a/", via=["door"])
        self.assertEqual([c["exposure"] for c in self.covers(route, "/a/b", [door])[0]], ["door"])

    def test_a_port_has_no_checks_unless_it_carries_one(self):
        self.assertEqual(self.covers(X("p", "port", source_kind="compose"), "/anything"), ([], []))


class Join(unittest.TestCase):
    def web(self, routes, **kw):
        return handler_machine("web:h", "web", routes, **kw)

    def test_a_route_reaches_the_handlers_under_it_of_the_component_it_targets(self):
        m = [self.web([("GET", "/api/a"), ("GET", "/other")]), handler_machine("bo:h", "bo", [("GET", "/api/b")])]
        x = X("r", path="/api/", match="prefix", target={"service": "web"}, via=[])
        j = joined(m, [x], [svc("web", "web")])
        self.assertEqual(reach(j, "r"), {"GET /api/a": "prefix"})

    def test_the_longest_prefix_wins(self):
        m = [self.web([("GET", "/api/admin/x")])]
        short = X("short", path="/api/", target={"service": "web"}, via=["l"])
        long_ = X("long", path="/api/admin/", target={"service": "web"}, via=["l"])
        door = X("l", "listener", published=True, listen={"bind": ""})
        j = joined(m, [door, short, long_], [svc("web", "web")])
        self.assertEqual(reach(j, "long"), {"GET /api/admin/x": "prefix"})
        self.assertEqual(reach(j, "short"), {})

    def test_an_exact_rule_beats_a_longer_prefix_rule(self):
        m = [self.web([("GET", "/health")])]
        pre = X("pre", path="/health", match="prefix", target={"service": "web"}, via=["l"])
        exa = X("exa", path="/health", match="exact", target={"service": "web"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), pre, exa], [svc("web", "web")])
        self.assertEqual(reach(j, "exa"), {"GET /health": "exact"})
        self.assertEqual(reach(j, "pre"), {})

    def test_two_rules_of_equal_weight_to_different_services_are_ambiguous_never_forced(self):
        m = [self.web([("GET", "/a/x")]), handler_machine("b:h", "b", [("GET", "/a/x")])]
        one = X("one", path="/a/", target={"service": "web"}, via=["l"])
        two = X("two", path="/a/", target={"service": "b"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), one, two], [svc("web", "web"), svc("b", "b")])
        self.assertEqual(reach(j, "one"), {"GET /a/x": "ambiguous"})
        self.assertEqual(reach(j, "two"), {"GET /a/x": "ambiguous"})
        self.assertEqual(j["coverage"]["ambiguous"], 2)

    def test_a_heavier_rule_that_sends_a_path_to_another_component_takes_it_away(self):
        m = [self.web([("GET", "/api/admin/x"), ("GET", "/api/y")]), handler_machine("bo:h", "bo", [("GET", "/api/admin/x")])]
        wide = X("wide", path="/api/", target={"service": "web"}, via=["l"])
        narrow = X("narrow", path="/api/admin/", target={"service": "bo"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), wide, narrow], [svc("web", "web"), svc("bo", "bo")])
        self.assertEqual(reach(j, "wide"), {"GET /api/y": "prefix"})
        self.assertEqual(reach(j, "narrow"), {"GET /api/admin/x": "prefix"})

    def test_a_rule_that_cannot_be_evaluated_makes_the_others_ambiguous_too(self):
        m = [self.web([("GET", "/a/x")])]
        firm = X("firm", path="/a/", target={"service": "web"}, via=["l"])
        odd = X("odd", path="/a/", rewrite="lua_magic()", target={"service": "elsewhere"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), firm, odd], [svc("web", "web")])
        self.assertEqual(reach(j, "firm"), {"GET /a/x": "ambiguous"})

    def test_two_rules_of_equal_weight_to_the_same_service_are_one_match(self):
        m = [self.web([("GET", "/a/x")])]
        one = X("one", path="/a/", target={"service": "web"}, via=["l"])
        two = X("two", path="/a/", target={"service": "web"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), one, two], [svc("web", "web")])
        self.assertEqual(sum(len(r["matches"]) for r in j["exposures"]), 1)

    def test_a_regex_rule_and_a_prefix_rule_that_both_match_are_ambiguous(self):
        m = [self.web([("GET", "/api/v1/x")])]
        pre = X("pre", path="/api/", target={"service": "web"}, via=["l"])
        rgx = X("rgx", path=r"^/api/v[0-9]+/", match="regex", target={"service": "web"}, via=["l"])
        j = joined(m, [X("l", "listener", published=True), pre, rgx], [svc("web", "web")])
        self.assertEqual(reach(j, "pre"), {"GET /api/v1/x": "ambiguous"})
        self.assertEqual(reach(j, "rgx"), {"GET /api/v1/x": "ambiguous"})

    def test_rules_in_other_groups_are_independent_ways_in(self):
        m = [self.web([("GET", "/api/x")])]
        a = X("a", path="/api/", target={"service": "web"}, via=["l"], file="one.conf")
        b = X("b", path="/api/", target={"service": "web"}, file="two.yaml", source_kind="kubernetes")
        j = joined(m, [X("l", "listener", published=True, file="one.conf"), a, b], [svc("web", "web")])
        self.assertEqual(reach(j, "a"), {"GET /api/x": "prefix"})
        self.assertEqual(reach(j, "b"), {"GET /api/x": "prefix"})

    def test_a_published_port_reaches_every_route_of_its_component(self):
        m = [self.web([("GET", "/a"), ("POST", "/b")])]
        port = X("p", "port", source_kind="compose", published=True, listen={"port": 80, "bind": ""}, target={"service": "web"})
        j = joined(m, [port], [svc("web", "web")])
        self.assertEqual(sorted(reach(j, "p")), ["GET /a", "POST /b"])

    def test_methods_limit_the_match(self):
        m = [self.web([("GET", "/a/x"), ("POST", "/a/y")])]
        x = X("r", path="/a/", methods=["post"], target={"service": "web"})
        self.assertEqual(sorted(reach(joined(m, [x], [svc("web", "web")]), "r")), ["POST /a/y"])

    def test_a_rewrite_changes_which_handler_a_public_path_reaches(self):
        m = [self.web([("GET", "/orders")])]
        stripped = X("s", path="/api/", rewrite="strip /api", target={"service": "web"})
        j = joined(m, [stripped], [svc("web", "web")])
        match = j["exposures"][0]["matches"][0]
        self.assertEqual((match["route"], match["public_path"]), ("GET /orders", "/api/orders"))
        plain_rule = X("n", path="/api/", target={"service": "web"})
        self.assertEqual(reach(joined(m, [plain_rule], [svc("web", "web")]), "n"), {})

    def test_a_rewrite_that_is_not_read_is_ambiguous(self):
        m = [self.web([("GET", "/orders")])]
        x = X("r", path="/api/", rewrite="lua_magic()", target={"service": "web"})
        j = joined(m, [x], [svc("web", "web")])
        self.assertEqual(reach(j, "r"), {"GET /orders": "ambiguous"})

    def test_a_handler_known_only_by_its_event_name_is_marked_fuzzy(self):
        m = [self.web([("GET", "/api/x")], fuzzy=True)]
        j = joined(m, [X("r", path="/api/", target={"service": "web"})], [svc("web", "web")])
        match = j["exposures"][0]["matches"][0]
        self.assertTrue(match["fuzzy"])
        self.assertEqual(j["coverage"]["fuzzy_handlers"], 1)

    def test_a_mount_is_added_to_an_event_name_but_never_to_a_declared_route(self):
        fuzzy = self.web([("GET", "/x")], fuzzy=True, extra={"mount": "/api"})
        declared = handler_machine("w2:h", "web", [("GET", "/y")], extra={"mount": "/api"})
        j = joined([fuzzy, declared], [X("r", path="/", target={"service": "web"})], [svc("web", "web")])
        self.assertEqual(sorted(reach(j, "r")), ["GET /api/x", "GET /y"])

    def test_a_handler_that_needs_a_privilege_and_what_proves_it(self):
        m = [self.web([("GET", "/a")], auth=["admin"], requires="admin")]
        j = joined(m, [X("r", path="/a", target={"service": "web"})], [svc("web", "web")])
        h = j["handlers"][0]
        self.assertEqual((h["requires"], h["requires_rank"], h["code_rank"], h["code_auth"]), ("admin", 2, 2, ["admin"]))
        self.assertEqual(j["exposures"][0]["strongest_code_auth"], {"rank": 2, "checks": ["admin"]})

    def test_the_stage_a_move_reaches_later_counts_but_other_routes_do_not(self):
        m = self.web([("GET", "/a")])
        m["states"] += [{"id": "inner", "kind": "normal", "requires": "admin"}, {"id": "other", "kind": "normal", "requires": "admin"}]
        m["transitions"] += [
            {"id": "go", "from": "answered", "to": "inner", "event": "go", "sources": ["observed"], "evidence": [], "auth": ["admin"]},
            {"id": "t9", "from": "answered", "to": "other", "event": "GET /z", "channel": "http", "entry": True,
             "route": {"method": "GET", "path": "/z"}, "sources": ["observed"], "evidence": []}]
        j = joined([m], [X("r", path="/a", target={"service": "web"})], [svc("web", "web")])
        h = next(h for h in j["handlers"] if h["route"] == "GET /a")
        self.assertEqual((h["requires"], h["code_auth"]), ("admin", ["admin"]))

    def test_an_exposure_that_matches_nothing_says_why(self):
        m = [self.web([("GET", "/a")])]
        gone = X("gone", path="/zzz", target={"service": "web"})
        nobody = X("nobody", path="/a", target={"service": "billing"})
        noservice = X("noservice", "port", source_kind="dockerfile", published=False)
        nopath = X("nopath", target={"service": "web"})
        j = joined(m, [gone, nobody, noservice, nopath], [svc("web", "web")])
        why = {r["id"]: r["unresolved_reason"] for r in j["exposures"]}
        self.assertIn("no handler of component `web` answers `/zzz`", why["gone"])
        self.assertIn("billing", why["nobody"])
        self.assertIn("names no service", why["noservice"])
        self.assertIn("no path", why["nopath"])
        self.assertEqual(j["coverage"]["unmatched_routes"], 3)

    def test_a_component_with_no_http_entry_says_so(self):
        m = [handler_machine("w:h", "web", [("GET", "/a")], extra={"channel": "cron"})]
        m[0]["transitions"][0].pop("route")
        m[0]["transitions"][0]["event"] = "nightly"
        j = joined(m, [X("p", "port", source_kind="compose", published=True, target={"service": "web"})], [svc("web", "web")])
        self.assertIn("no HTTP entry", j["exposures"][0]["unresolved_reason"])

    def test_the_configs_service_map_is_used(self):
        m = [self.web([("GET", "/a")])]
        x = X("r", path="/a", target={"service": "front"})
        self.assertEqual(reach(joined(m, [x], [], {"deploy_map": {"front": "web"}}), "r"), {"GET /a": "exact"})

    def test_handlers_no_file_publishes_are_listed_and_never_called_safe(self):
        m = [self.web([("GET", "/a"), ("GET", "/b")])]
        j = joined(m, [X("r", path="/a", target={"service": "web"})], [svc("web", "web")])
        self.assertEqual(j["unreached"], ["web:h#t1"])
        self.assertNotIn("safe", json.dumps(j["message"]).lower())

    def test_a_claim_that_disagrees_with_the_raw_fields_is_reported_not_believed(self):
        port = X("p", "port", source_kind="compose", published=True, listen={"bind": "127.0.0.1"}, scope_claimed="public",
                 target={"service": "web"})
        ok = X("q", "port", source_kind="compose", published=True, listen={"bind": ""}, scope_claimed="public", target={"service": "web"})
        j = joined([self.web([("GET", "/a")])], [port, ok], [svc("web", "web")])
        by = {r["id"]: r for r in j["exposures"]}
        self.assertEqual((by["p"]["scope"], by["p"]["claim_agrees"]), ("host-local", False))
        self.assertTrue(by["q"]["claim_agrees"])
        self.assertEqual([p["exposure"] for p in j["problems"]], ["p"])
        self.assertEqual(j["problems"][0]["type"], "scope-claim-disagrees")

    def test_the_join_is_deterministic(self):
        m = [self.web([("GET", "/a/x"), ("GET", "/a/y")])]
        xs = [X("r", path="/a/", target={"service": "web"}), X("p", "port", source_kind="compose", published=True,
                                                               target={"service": "web"})]
        self.assertEqual(json.dumps(joined(copy.deepcopy(m), copy.deepcopy(xs), [svc("web", "web")]), sort_keys=True),
                         json.dumps(joined(copy.deepcopy(m), copy.deepcopy(xs), [svc("web", "web")]), sort_keys=True))


class NotAssessed(unittest.TestCase):
    """No deployment files must read as "not assessed", never as a clean result."""

    def test_nothing_read_and_nothing_in_the_repo(self):
        j = joined([handler_machine("w:h", "w", [("GET", "/a")])], [], inventory={"files": [{"path": "a.py", "status": "new"}]})
        self.assertFalse(j["assessed"])
        self.assertIn("deployment not assessed", j["message"])
        self.assertIn("no deployment files", j["message"])

    def test_files_in_the_repo_that_were_never_extracted(self):
        inv = {"files": [{"path": "Dockerfile", "status": "new", "deploy_kind": "dockerfile"}]}
        j = joined([], [], inventory=inv)
        self.assertFalse(j["assessed"])
        self.assertIn("1 deployment file(s) found, none extracted yet", j["message"])
        self.assertEqual(j["files_found"], ["Dockerfile"])

    def test_deploy_off_is_said(self):
        j = joined([], [X("r", path="/a")], cfg={"deploy": "off"})
        self.assertFalse(j["assessed"])
        self.assertIn("deploy is off", j["message"])

    def test_the_cli_prints_it(self):
        lines = cli.deploy_lines({"assessed": False, "message": "deployment not assessed: no deployment files in the repo"})
        self.assertEqual(lines, ["deployment not assessed: no deployment files in the repo"])
        self.assertIn("not assessed", cli.deploy_lines(None)[0])


class EdgeFixture(unittest.TestCase):
    """The done-test on the edge fixture's gold fragments, end to end through the CLI."""

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix="statemap-edge-join-"))
        assert run(cls.out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
        assert run(cls.out, "inventory") == 0
        (cls.out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, cls.out / "fragments" / frag.name)
        assert run(cls.out, "validate") == 0
        assert run(cls.out, "build") == 0
        assert run(cls.out, "analyse") == 0
        cls.model = read_json(cls.out / "edge.statemap.json")
        cls.join = cls.model["exposure_join"]
        cls.by_id = {r["id"]: r for r in cls.join["exposures"]}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_join_is_assessed_and_reads_every_deployment_file(self):
        self.assertTrue(self.join["assessed"])
        self.assertEqual(self.join["files_read"], self.join["files_found"])

    def test_every_planted_exposure_reaches_the_expected_handlers(self):
        """The reached-count assertion: a join regression fails here even when no check fires."""
        want = {
            "ngx-api": {"GET /api/orders": "prefix", "GET /api/whoami": "prefix"},
            "ngx-admin": {"GET /admin/export": "prefix", "GET /admin/audit": "prefix"},
            "ngx-staff": {"GET /staff/reports": "prefix"},
            "ngx-healthz": {"GET /healthz": "exact"},
            "ngx-metrics": {"GET /metrics": "exact"},
            "ngx-legacy": {},
            "ing-api": {"GET /api/orders": "prefix", "GET /api/whoami": "prefix"},
            "ing-reports": {},
            "prod-web-8000": {"GET /api/orders": "prefix", "GET /api/whoami": "prefix", "GET /healthz": "prefix",
                              "GET /metrics": "prefix"},
            "procfile-web": {"GET /api/orders": "prefix", "GET /api/whoami": "prefix", "GET /healthz": "prefix",
                             "GET /metrics": "prefix"},
            "prod-db-5432": {}, "prod-proxy-80": {}, "ngx-listen-80": {}, "dockerfile-expose-8000": {},
            # M3 grew the fixture: a proxy rule for the header-trusting back-office route, a redirect-only listener, and a
            # cluster-only back-office port that reaches every back-office route.
            "ngx-staff-me": {"GET /staff/me": "exact"}, "ngx-listen-8080": {},
            "prod-backoffice-9100": {"GET /admin/export": "prefix", "GET /admin/audit": "prefix", "GET /staff/reports": "prefix",
                                     "GET /staff/me": "prefix", "GET /internal/stats": "prefix"},
        }
        for xid, routes in want.items():
            self.assertEqual({m["route"]: m["quality"] for m in self.by_id[xid]["matches"]}, routes, xid)
        self.assertEqual(self.join["coverage"]["handlers"], 9)
        self.assertEqual(self.join["coverage"]["exposed_handlers"], 9)
        self.assertEqual(self.join["unreached"], [])

    def test_the_scopes_are_derived_from_the_raw_fields(self):
        want = {"prod-web-8000": "public", "prod-db-5432": "public", "dev-web-8000": "host-local", "dev-db-5432": "host-local",
                "ngx-admin": "public", "ing-api": "public", "dockerfile-expose-8000": "cluster", "procfile-web": "public"}
        for xid, scope in want.items():
            self.assertEqual(self.by_id[xid]["scope"], scope, xid)
            self.assertTrue(self.by_id[xid]["scope_basis"], xid)

    def test_edge_auth_is_accounted_where_it_is_shown(self):
        edge = {m["route"]: [e["kind"] for e in m["edge_auth"]] for m in self.by_id["ngx-api"]["matches"]}
        self.assertEqual(edge, {"GET /api/orders": ["basic"], "GET /api/whoami": ["basic"]})
        self.assertEqual([e["kind"] for m in self.by_id["ing-api"]["matches"] for e in m["edge_auth"]], ["forward-auth"] * 2)
        self.assertEqual([m["edge_auth"] for m in self.by_id["ngx-admin"]["matches"]], [[], []])
        self.assertEqual([m["edge_auth"] for m in self.by_id["prod-web-8000"]["matches"]], [[]] * 4)

    def test_the_strongest_code_auth_is_recorded_per_exposure(self):
        self.assertEqual(self.by_id["ngx-api"]["strongest_code_auth"], {"rank": 1, "checks": ["user"]})
        self.assertEqual(self.by_id["ngx-admin"]["strongest_code_auth"], {"rank": 2, "checks": ["admin"]})
        self.assertEqual(self.by_id["ngx-staff"]["strongest_code_auth"], {"rank": 0, "checks": []})

    def test_unmatched_exposures_say_why(self):
        self.assertIn("billing", self.by_id["ngx-legacy"]["unresolved_reason"])
        self.assertIn("/reports", self.by_id["ing-reports"]["unresolved_reason"])
        self.assertEqual(self.by_id["ing-reports"]["resolution"], "unrendered")

    def test_the_deploy_list_names_every_exposure_and_its_handlers(self):
        text = "\n".join(cli.deploy_lines(self.join))
        for xid in self.by_id:
            self.assertIn(xid, text)
        self.assertIn("-> GET /admin/export", text)
        self.assertIn("unresolved: service `billing`", text)

    def test_a_join_never_leaks_a_secret_or_a_verdict_word(self):
        text = json.dumps(self.join)
        self.assertNotIn("hunter2", text)
        for word in ("safe", "production", "reachable from the internet"):
            self.assertNotIn(word, text.lower())

    def test_a_wrong_scope_claim_in_a_fragment_is_caught(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-edge-claim-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        self.assertEqual(run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force"), 0)
        self.assertEqual(run(out, "inventory"), 0)
        (out / "fragments").mkdir()
        for frag in (EDGE / "gold" / "fragments").glob("*.json"):
            shutil.copy(frag, out / "fragments" / frag.name)
        path = out / "fragments" / "docker-compose.dev.yml.json"
        frag = json.loads(path.read_text())
        next(x for x in frag["exposures"] if x["id"] == "dev-db-5432")["scope_claimed"] = "public"
        path.write_text(json.dumps(frag))
        self.assertEqual(run(out, "build"), 0)
        model = read_json(out / "edge.statemap.json")
        rec = next(r for r in model["exposure_join"]["exposures"] if r["id"] == "dev-db-5432")
        self.assertEqual((rec["scope"], rec["scope_claimed"], rec["claim_agrees"]), ("host-local", "public", False))
        problems = [p for p in model["problems"] if p["type"] == "scope-claim-disagrees"]
        self.assertEqual([p["exposure"] for p in problems], ["dev-db-5432"])
        self.assertIn("CLAIM DISAGREES", "\n".join(cli.deploy_lines(model["exposure_join"])))


class Inert(unittest.TestCase):
    """With no deployment files the join is inert: no deployment finding, the other findings are exactly the
    pinned set, and the one new model key is `exposure_join`, which says not assessed."""

    SHOP_FINDINGS = {"auth-bypass-path": 2, "cannot-finish": 1, "dead-end-state": 2, "declared-not-implemented": 1,
                     "no-failure-state": 2, "nondeterministic-transition": 2, "orphan-component": 2, "orphan-consume": 2,
                     "orphan-emit": 1, "privilege-escalation": 1, "retry-not-idempotent": 1, "secret-in-code": 1,
                     "taint-to-sink": 1, "uncovered-case": 1, "undeclared-transition": 4, "unguarded-shared-write": 1,
                     "unhandled-failure": 2, "unreachable-state": 2, "unresolved-ref": 1, "wait-without-timeout": 1}

    def test_a_review_with_no_deployment_files_gets_no_deployment_findings_and_says_so(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-shop-join-"))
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
        self.assertFalse(model["exposure_join"]["assessed"])
        self.assertIn("deployment not assessed", model["exposure_join"]["message"])
        self.assertEqual([f for f in model["findings"] if f["category"] == "deployment"], [])
        for key in ("exposures", "deploy_services", "deploy_settings"):
            self.assertNotIn(key, model)
        counts = {}
        for f in model["findings"]:
            counts[f["check"]] = counts.get(f["check"], 0) + 1
        self.assertEqual(counts, self.SHOP_FINDINGS)
        self.assertEqual(sorted(k for k in model if "expos" in k or "deploy" in k), ["exposure_join"])


if __name__ == "__main__":
    unittest.main()
