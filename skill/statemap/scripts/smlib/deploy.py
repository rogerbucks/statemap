"""Deployment context: the contract (names and tables) the rest of statemap shares, and the join.

The tables (check ids with their category and base severity, the words a fragment may use) are read by
the docs tests, so the docs and the code cannot disagree. The join is pure functions: it takes the
stitched model, matches every exposure the deployment files publish to the handlers in the code model,
derives each exposure's scope itself, and accounts for the checks at the edge. It never runs or renders
anything and never asks a model. Its result is `model["exposure_join"]`; the `dx-` checks read it.
See references/deploy-guide.md and the plan in docs/plans/deployment-context.md.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Callable

CATEGORY = "deployment"

# id -> (base severity, one-line meaning). Severity applies only when the environment is prod or unknown
# (lower for unknown) and the value is literal or resolved; partial or unrendered caps at uncertain.
DEPLOY_CHECKS: dict[str, tuple[str, str]] = {
    "dx-exposed-privileged-route": ("critical", "a public route reaches a handler that needs a privilege, with no check in code or at the edge"),
    "dx-internal-published": ("high", "a component meant to be internal is published to the public"),
    "dx-debug-in-prod": ("high", "a debug or verbose-errors setting in a production file that the code reads"),
    "dx-ops-endpoint-exposed": ("high", "a public route reaches an operations endpoint that gives data away"),
    "dx-edge-auth-bypass": ("critical", "a check at the edge protects one way in, and another way in skips it"),
    "dx-forwarded-identity-spoofable": ("high", "a handler trusts a forwarded identity header that a way in does not set or strip"),
    "dx-tls-off": ("medium", "a public listener serves plain HTTP, or the proxy skips TLS to its upstream"),
    "dx-unmatched-exposure": ("info", "a coverage note: an exposure with no handler, or a handler named by config that does not exist"),
    "dx-env-divergence": ("medium", "the same listener or setting is more open in production than in staging"),
}

# Severity as data, so a test pins it and the docs can be held to it: check -> rule -> severity. The base severity
# in DEPLOY_CHECKS is the most any rule of the check gives. The environment lowers it (ENV_STEPS) and the
# resolution, an ambiguous match or an assumed outside control caps the finding at `uncertain` (checks_deploy).
SEVERITY: dict[str, dict[str, str]] = {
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
}
# The environments that raise a finding, and how many steps down the scale each puts it. A `dev`, `test` or
# `staging` fact raises nothing; an unlabelled one is not proven to be the real thing, so it is a step lower.
ENV_STEPS = {"prod": 0, "unknown": 1}

# Images that are a datastore, cache or queue: a service running one is internal by what it is, not by its name.
DATASTORE_IMAGES = (
    "postgres", "postgresql", "mysql", "mariadb", "mongo", "mongodb", "redis", "valkey", "memcached", "rabbitmq",
    "kafka", "zookeeper", "cassandra", "couchdb", "influxdb", "clickhouse", "elasticsearch", "opensearch", "etcd",
    "nats", "neo4j", "cockroach", "cockroachdb", "mssql",
)
# A component whose stages all sit in one of these trust zones is marked internal by its own code model.
INTERNAL_ZONES = ("internal", "private", "backend")

EXPOSURE_KINDS = ("route", "port", "listener")
SCOPES = ("public", "cluster", "host-local", "unknown")
RESOLUTIONS = ("literal", "resolved", "partial", "unrendered")
# A fact in these resolutions can only ever give an uncertain finding.
CAPPED_RESOLUTIONS = ("partial", "unrendered")

# What a deployment report may not claim (references/checks.md, "What a report must never claim").
NEVER_CLAIM = (
    "reachable from the internet",
    "not exposed",
    "safe",
    "production",
)


# ---------- the join ----------

JOIN_SCHEMA = "statemap.exposure_join/1"
QUALITIES = ("exact", "prefix", "pattern", "ambiguous")
OPENNESS = {"unknown": -1, "host-local": 0, "cluster": 1, "public": 2}
# Servers whose prefix match is a plain string prefix (`/metrics` also covers `/metricsx`); the rest match whole path elements.
STRING_PREFIX = ("nginx", "traefik", "caddy", "other")
LOOPBACK_NAMES = ("localhost", "ip6-localhost")
MAX_PATH = 400
MAX_REGEX = 200
MAX_QUANTIFIERS = 3
MAX_REGEX_TEXT = 100  # a longer path is not tested against a regex
ROUTE_EVENT = re.compile(r"^\s*([A-Za-z]+|\*)\s+(/\S*)\s*$")
SAMPLES = ("1", "a")  # a handler's path parameter is tried as a number and as a word

WILD = "{}"       # one path element, any value
WILD_REST = "{*}"  # the rest of the path


def normalise_path(path: Any) -> list[str]:
    """A path as a list of elements, with every parameter written the same way.

    `{id}`, `{id:int}`, `:id`, `<id>`, `<int:id>` and `[id]` become `{}` (one element, any value); `*`, `**`,
    `{*rest}`, `[...slug]` and `[[...slug]]` become `{*}` (the rest of the path). The query string, a doubled
    slash and the trailing slash are dropped; case is kept, because paths are case-sensitive.
    """
    text = str(path or "").split("?", 1)[0].split("#", 1)[0][:MAX_PATH]
    out = []
    for seg in text.split("/"):
        if not seg:
            continue
        if seg in ("*", "**") or re.fullmatch(r"\{\*[A-Za-z0-9_]*\}|\[\[?\.\.\.[^\]]*\]\]?|\*[A-Za-z0-9_]+", seg):
            out.append(WILD_REST)
        elif re.fullmatch(r"\{[^{}/]*\}|:[A-Za-z_][A-Za-z0-9_]*\??|<[^<>/]*>|\[[^\[\]/]*\]", seg):
            out.append(WILD)
        else:
            out.append(seg)
    return out


def _is_wild(seg: str) -> bool:
    return seg in (WILD, WILD_REST)


def split_route_event(event: Any) -> tuple[str, str] | None:
    """`GET /path` as the extraction guide writes an entry event: (METHOD, path), else None."""
    m = ROUTE_EVENT.match(str(event or ""))
    return (m.group(1).upper(), m.group(2)) if m else None


def safe_regex(pattern: Any) -> tuple[Any, str]:
    """(compiled, "") when a path regex may be run, else (None, why not). A hostile pattern is never run."""
    if not isinstance(pattern, str) or not pattern:
        return None, "empty pattern"
    if len(pattern) > MAX_REGEX:
        return None, f"pattern longer than {MAX_REGEX} characters"
    if re.search(r"\\[1-9]|\(\?[=!<]|\(\?P=", pattern):
        return None, "back-reference or lookaround"
    # Backtracking is exponential or high-degree polynomial whenever a repeat sits inside a repeat or several
    # repeats chain on the same text, so a pattern that could do that is not run: no repeated group at all, and
    # at most MAX_QUANTIFIERS repeats in the whole pattern (escapes, classes and group prefixes do not count).
    bare = re.sub(r"\\.", "e", pattern)
    bare = re.sub(r"\[(?:[^\]\\]|\\.)*\]?", "c", bare)
    bare = re.sub(r"\(\?(?:P?<[^>]*>|[:a-zA-Z-]*[:)]?)", "(", bare)
    if re.search(r"\)\s*[*+{]", bare):
        return None, "nested quantifier: a group that is repeated"
    if len(re.findall(r"[*+?]|\{\d*,?\d*\}", bare)) > MAX_QUANTIFIERS:
        return None, f"more than {MAX_QUANTIFIERS} repeats"
    try:
        return re.compile(pattern), ""
    except (re.error, RecursionError, OverflowError):
        return None, "does not compile"


def _bind_scope(bind: Any) -> tuple[str, str]:
    b = str(bind or "").strip().strip("[]")
    if b in ("", "0.0.0.0", "::", "*"):
        return "public", "published on all interfaces" + ("" if b else " (no address given)")
    if b in LOOPBACK_NAMES:
        return "host-local", f"bound to {b}"
    try:
        ip = ipaddress.ip_address(b)
    except ValueError:
        return "unknown", f"bound to {b}, an address that is not read"
    if ip.is_unspecified:
        return "public", "published on all interfaces"
    if ip.is_loopback:
        return "host-local", f"bound to loopback {b}"
    if ip.is_private:
        return "cluster", f"bound to private address {b}"
    return "public", f"bound to {b}"


def _cidr_private(cidr: Any) -> bool | None:
    """True when every source range is private or loopback, False when one is wider, None when none is given or read."""
    if not isinstance(cidr, list) or not cidr:
        return None
    for c in cidr:
        try:
            net = ipaddress.ip_network(str(c), strict=False)
        except ValueError:
            return None
        if net.prefixlen == 0 or not (net.is_private or net.is_loopback):
            return False
    return True


def _worst(scopes: list[str]) -> str:
    """The most open of several scopes; unknown only when none is known."""
    return max(scopes, key=lambda s: OPENNESS[s]) if scopes else "unknown"


def derive_scope(x: dict[str, Any], by_id: dict[str, dict[str, Any]], _seen: tuple[str, ...] = ()) -> tuple[str, str]:
    """(scope, basis) from the raw fields only. The reader's own opinion (`scope_claimed`) is never used here.

    A route takes the most open scope of the listeners it passes through (`via`). A published port or listener
    takes its scope from its bind address. An Ingress rule, a LoadBalancer and a NodePort are public-facing
    mechanisms unless every source range is private. A port nothing publishes is `cluster`.
    """
    xid = x.get("id", "")
    kind = x.get("kind")
    st = x.get("service_type")
    private = _cidr_private(x.get("cidr"))
    if kind == "route" and x.get("via"):
        seen = _seen + (xid,)
        parts = []
        for v in x["via"]:
            if v in seen or v not in by_id:
                parts.append(("unknown", f"`{v}` is not an exposure that was read"))
            else:
                parts.append(derive_scope(by_id[v], by_id, seen))
        scope = _worst([p[0] for p in parts])
        return scope, "through " + "; ".join(f"`{v}`: {p[0]} ({p[1]})" for v, p in zip(x["via"], parts))
    if st:
        if st in ("LoadBalancer", "NodePort"):
            if private:
                return "cluster", f"{st}, limited to private source ranges"
            return "public", f"{st} service" + ("" if private is None else ", with a source range that is not private")
        if st in ("ClusterIP", "none"):
            return "cluster", f"{st} service: reachable inside the cluster only"
        return "unknown", f"service type {st} is not read"
    if x.get("source_kind") in ("kubernetes", "helm") and kind == "route":
        if private:
            return "cluster", "an Ingress rule limited to private source ranges"
        return "public", "an Ingress rule is a public-facing mechanism; the ingress class is not read"
    published = x.get("published")
    if published is True:
        scope, why = _bind_scope((x.get("listen") or {}).get("bind"))
        if scope == "public" and private:
            return "cluster", why + ", limited to private source ranges"
        return scope, why
    if published is False:
        return "cluster", "not published: other services on the network can reach it, nothing outside"
    return "unknown", "the file does not say whether this is published"


def service_component(name: str, services: list[dict[str, Any]], components: set[str],
                      deploy_map: dict[str, str] | None) -> tuple[str | None, str]:
    """(component, how) for a service name, or (None, why not). The config map wins, then the file's own hint."""
    low = {c.lower(): c for c in components}
    if deploy_map and name in deploy_map:
        mapped = deploy_map[name]
        if mapped in components:
            return mapped, f"config deploy_map maps `{name}` to `{mapped}`"
        return None, f"config deploy_map maps `{name}` to `{mapped}`, which is not a component"
    svc = next((s for s in services if s.get("name") == name), None)
    if svc and svc.get("component_hint"):
        hint = str(svc["component_hint"])
        if hint in components or hint.lower() in low:
            comp = hint if hint in components else low[hint.lower()]
            return comp, f"the file says service `{name}` runs `{comp}`"
        return None, f"service `{name}` says it runs `{hint}`, which is not a component of the code model"
    if name in components or name.lower() in low:
        return (name if name in components else low[name.lower()]), f"service `{name}` has the name of a component"
    if svc:
        image = f" (image `{svc['image']}`)" if svc.get("image") else ""
        return None, f"service `{name}`{image} runs no component of the code model"
    return None, f"service `{name}` is not defined by any deployment file read and is not a component"


# ----- rewrite: what the public path becomes before the handler sees it -----

NOMATCH = "nomatch"  # the handler's path cannot come out of this rewrite
UNKNOWN = "unknown"  # the rewrite is not in a form this join reads


def _prefix_swap(h: str, new: str, old: str) -> str:
    """The public path P such that rewriting P (which starts with `old`) gives `new` + the rest, for handler path h."""
    new_n, old_n = new.rstrip("/"), old.rstrip("/")
    if new_n and not (h == new_n or h.startswith(new_n + "/")):
        return NOMATCH
    return (old_n + h[len(new_n):]) or "/"


def public_path(x: dict[str, Any], handler_path: str) -> str:
    """The path a caller sends for the exposure to reach a handler at `handler_path`, or NOMATCH or UNKNOWN.

    Read forms of `rewrite` (as the file writes it): `strip /api`, `add /v2`, `/old -> /new`, nginx
    `rewrite ^/old/(.*)$ /new/$1 [flag]`, and nginx `proxy_pass http://host:port/uri` (the uri replaces the
    matched location prefix). Any other form is UNKNOWN, so the match is reported as ambiguous.
    """
    rw = str(x.get("rewrite") or "").strip()
    h = "/" + "/".join(normalise_path(handler_path))
    if not rw:
        return handler_path
    m = re.fullmatch(r"strip(?:_prefix)?\s+(/\S*)", rw)
    if m:
        return (m.group(1).rstrip("/") + h) if h != "/" else (m.group(1).rstrip("/") or "/")
    m = re.fullmatch(r"add(?:_prefix)?\s+(/\S*)", rw)
    if m:
        pre = m.group(1).rstrip("/")
        if not (h == pre or h.startswith(pre + "/")):
            return NOMATCH
        return h[len(pre):] or "/"
    m = re.fullmatch(r"(/\S*)\s*->\s*(/\S*)", rw)
    if m:
        return _prefix_swap(h, m.group(2), m.group(1))
    m = re.fullmatch(r"rewrite\s+\^?(/[^\s()]*?)/?\(\.\*\)\$?\s+(/[^\s$]*?)/?\$1(?:\s+\w+)?;?", rw)
    if m:
        return _prefix_swap(h, m.group(2), m.group(1))
    m = re.fullmatch(r"proxy_pass\s+\w+://[^/\s;]+(/\S*?);?", rw)
    if m and x.get("match", "prefix") == "prefix" and x.get("path"):
        loc, uri = str(x["path"]), m.group(1)
        uri_n = uri.rstrip("/")
        if uri_n and not (h == uri_n or h.startswith(uri_n + "/")):
            return NOMATCH
        return (loc.rstrip("/") + h[len(uri_n):]) or "/"
    return UNKNOWN


# ----- path match -----

def _segments_match(exp: list[str], got: list[str], string_prefix: bool, trailing: bool) -> str | None:
    """How `got` (the public path's elements) sits under the prefix `exp`: exact, prefix, pattern or None."""
    if len(got) < len(exp) and not (got and got[-1] == WILD_REST):
        return None
    wild = loose = False
    for i, es in enumerate(exp):
        gs = got[i] if i < len(got) else WILD_REST
        if _is_wild(gs) or _is_wild(es):
            wild = True
            continue
        if i == len(exp) - 1 and string_prefix and not trailing:
            if not gs.startswith(es):
                return None
            loose = gs != es  # matched only as a string prefix: `/api` under `/apiary`
        elif gs != es:
            return None
    if wild or (got and got[-1] == WILD_REST):
        return "pattern"
    return "exact" if len(got) == len(exp) and not loose else "prefix"


def match_path(x: dict[str, Any], public: str) -> tuple[str | None, str]:
    """(quality, why) for one exposure against one public path. quality None means no match.

    exact: the same path. prefix: the handler sits under the rule's prefix. pattern: the handler's path has a
    parameter, or the rule is a regex that matched. ambiguous: it cannot be told (a regex that disagrees across
    samples, a regex that is not run, a path that differs by a trailing slash).
    """
    written = str(x.get("path") or "")
    kind = x.get("match") or "prefix"
    got = normalise_path(public)
    if kind == "regex":
        rx, why = safe_regex(written)
        if rx is None:
            return "ambiguous", f"regex path not run: {why}"
        verdicts = []
        for sample in SAMPLES:
            text = "/" + "/".join(sample if s == WILD else (sample if s == WILD_REST else s) for s in got)
            if len(text) > MAX_REGEX_TEXT:
                return "ambiguous", f"regex path not run: the path is longer than {MAX_REGEX_TEXT} characters"
            verdicts.append(bool(rx.search(text)))
        if not any(verdicts):
            return None, ""
        if not all(verdicts):
            return "ambiguous", "the regex matches the path for some values of its parameter and not others"
        return "pattern", "regex path"
    exp = normalise_path(written)
    if exp and exp[-1] == WILD_REST:
        exp, kind = exp[:-1], "prefix"
    string_prefix = x.get("source_kind") in STRING_PREFIX
    slash_differs = bool(exp) and written.rstrip("*").endswith("/") != str(public).split("?", 1)[0].endswith("/")
    if kind == "exact":
        q = _segments_match(exp, got, False, False)
        if q is None or (q == "prefix"):
            return None, ""
        if slash_differs and got == exp:
            return "ambiguous", f"`{public}` and the rule `{written}` differ only by a trailing slash"
        return q, ""
    q = _segments_match(exp, got, string_prefix, written.endswith("/"))
    if q is None:
        return None, ""
    if q == "exact" and string_prefix and written.endswith("/") and not str(public).endswith("/"):
        return "ambiguous", f"`{public}` and the rule `{written}` differ only by a trailing slash"
    return q, ""


# ----- services and settings -----

def image_name(image: Any) -> str:
    """The bare name of an image: `registry.example.com/team/postgres:16` -> `postgres`."""
    last = str(image or "").strip().lower().split("/")[-1]  # the tag sits on the last segment: `host:5000/redis` has none
    return re.split(r"[:@]", last)[0]


def is_datastore(image: Any) -> bool:
    name = image_name(image)
    return name in DATASTORE_IMAGES  # exact names only: `redis-commander` and `kafka-ui` are admin tools, not stores


def _internal_zone(model: dict[str, Any], component: str | None) -> bool:
    """True when every trust zone a component's stages name is an internal one (and at least one is named)."""
    if not component:
        return False
    ids = set(model.get("components", {}).get(component, {}).get("machines", []))
    zones = {s["trust"] for m in model["machines"] if m["id"] in ids for s in m["states"] if s.get("trust")}
    return bool(zones) and all(str(z).lower() in INTERNAL_ZONES for z in zones)


def service_records(model: dict[str, Any], components: set[str], deploy_map: dict[str, str] | None) -> list[dict[str, Any]]:
    """Each service a deployment file defines, with the component it runs and whether it is internal by what it is."""
    services = model.get("deploy_services", [])
    out = []
    for s in services:
        comp, basis = service_component(s["name"], services, components, deploy_map)
        if is_datastore(s.get("image")):
            kind, why = "datastore image", f"its image `{s['image']}` is a datastore, cache or queue"
        elif _internal_zone(model, comp):
            kind, why = "internal component", f"every stage of component `{comp}` is in an internal trust zone"
        else:
            kind, why = "", ""
        out.append({"name": s["name"], "file": s["file"], "image": s.get("image"), "component": comp, "component_basis": basis,
                    "internal": kind, "internal_reason": why, "evidence": s["evidence"]})
    return out


def setting_records(model: dict[str, Any], components: set[str], deploy_map: dict[str, str] | None,
                    inv_files: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each setting a deployment file makes, with the component it applies to and the lines of the code that read its key."""
    services = model.get("deploy_services", [])
    file_comp = {f: c for c, info in model.get("components", {}).items() for f in info.get("files", [])}
    out = []
    for st in model.get("deploy_settings", []):
        comp, cbasis = (service_component(st["applies_to"], services, components, deploy_map) if st.get("applies_to")
                        else (None, "the setting names no service"))
        entry = inv_files.get(st["file"]) or {}
        labelled = entry.get("env") == st["env"] and entry.get("env_basis") not in (None, "", "none")
        reads = [{"file": r["file"], "evidence": r["evidence"]} for r in model.get("config_reads", [])
                 if r["key"] == st["key"] and (not comp or file_comp.get(r["file"]) in (None, comp))]
        out.append({"key": st["key"], "kind": st["kind"], "value_class": st["value_class"], "env": st["env"],
                    "env_basis": entry["env_basis"] if labelled else "the setting's own label", "file": st["file"],
                    "applies_to": st.get("applies_to"), "component": comp, "component_basis": cbasis,
                    "resolution": "unrendered" if st["value_class"] == "templated" else "literal",
                    "reads": reads, "quote": st["quote"], "evidence": st["evidence"]})
    return out


def edge_cover_note(model: dict[str, Any], machine_id: str, transition_id: str) -> str:
    """For a code-only check: a sentence when every public way in to this entry move passes a check at the edge, else "".

    The edge check is never credited to the code model (the move's proven rank stays what the code proves); the
    note only tells the reader, so the same hole is not reported twice without a word."""
    j = model.get("exposure_join")
    if not isinstance(j, dict) or not j.get("assessed"):
        return ""
    key = f"{machine_id}#{transition_id}"
    h = next((x for x in j["handlers"] if x["key"] == key), None)
    if not h or not h["exposed_by"]:
        return ""
    recs = {r["id"]: r for r in j["exposures"]}
    ways = []
    for ex in h["exposed_by"]:
        rec = recs[ex["exposure"]]
        if rec["scope"] in ("public", "unknown"):
            ways.append(next(m for m in rec["matches"] if m["handler"] == key))
    if not ways or not all(m["edge_auth"] for m in ways):
        return ""
    kinds = sorted({e["kind"] for m in ways for e in m["edge_auth"]})
    return (f" Note: every way in that the deployment files show passes a check at the edge ({', '.join(kinds)}); the code itself "
            "checks nothing. The edge check is credited only in the deployment findings, never here.")


# ----- handlers in the code model -----

def _priv_rank(model: dict[str, Any], name: Any) -> int | None:
    order = model.get("privilege_order", [])
    return order.index(name) if name in order else None


def handler_entries(model: dict[str, Any], proven_rank: Callable[[dict[str, Any], list[str] | None], int]) -> list[dict[str, Any]]:
    """Every entry move that answers an HTTP route, with the route it is known by and what it needs.

    The route is the move's `route {method, path}` (the full path, mounts included). Without it the
    `METHOD /path` event is read instead and the handler is marked fuzzy.
    """
    out = []
    for m in model["machines"]:
        if m.get("generated") or m.get("layer") == "architecture":
            continue
        states = {s["id"]: s for s in m["states"]}
        succ: dict[str, list[dict[str, Any]]] = {}
        for t in m["transitions"]:
            succ.setdefault(t["from"], []).append(t)
        for t in m["transitions"]:
            if not t.get("entry"):
                continue
            route = t.get("route")
            fuzzy = False
            if isinstance(route, dict) and route.get("path"):
                method, path = str(route.get("method") or "*").upper(), str(route["path"])
            elif t.get("channel") == "http" and split_route_event(t.get("event")):
                method, path = split_route_event(t["event"])  # type: ignore[misc]
                if t.get("mount"):
                    path = "/" + "/".join(normalise_path(str(t["mount"]) + "/" + path))
                fuzzy = True
            else:
                continue
            # What the move reaches without going out through another entry move (each is its own route).
            seen: set[str] = {t["to"]}
            todo = [t["to"]]
            guards = list(t.get("auth") or [])
            crossings = bool(t.get("crosses_boundary"))
            while todo:
                for nxt in succ.get(todo.pop(), []):
                    if nxt.get("entry") or nxt["to"] in seen:
                        continue
                    seen.add(nxt["to"])
                    todo.append(nxt["to"])
                    guards += nxt.get("auth") or []
                    crossings = crossings or bool(nxt.get("crosses_boundary"))
            needs = [(r, states[s]["requires"]) for s in sorted(seen) if s in states
                     for r in [_priv_rank(model, states[s].get("requires"))] if r is not None and r > 0]
            top = max(needs, default=(0, None))
            out.append({
                "key": f"{m['id']}#{t['id']}", "machine": m["id"], "transition": t["id"], "component": m["component"],
                "method": method, "path": path, "route": f"{method} {path}", "fuzzy": fuzzy,
                "requires": top[1], "requires_rank": top[0], "crosses_boundary": crossings,
                "code_auth": sorted(set(guards)), "code_rank": proven_rank(model, guards),
                "ops_endpoint": t.get("ops_endpoint"), "data_exposed": t.get("data_exposed") or [],
                "trusts_forwarded_identity": bool(t.get("trusts_forwarded_identity")),
                "evidence": (t.get("evidence") or [])[:2],
            })
    return out


# ----- edge auth -----

def _path_under(public: str, scope: str, string_prefix: bool = False) -> bool:
    """Whether a check scoped to `scope` covers `public`. For a string-prefix server (nginx, Traefik) the last
    element of the scope is a string prefix (`/staff` covers `/staffx`) and a scope written with a trailing slash
    does not cover the same path without one (`/admin/` does not cover `/admin`)."""
    got, sc = normalise_path(public), normalise_path(scope)
    scope_slash = str(scope).split("?", 1)[0].rstrip("*").endswith("/")
    if sc and sc[-1] == WILD_REST:
        sc = sc[:-1]
    if len(got) < len(sc):
        return False
    for i, (g, s) in enumerate(zip(got, sc)):
        if _is_wild(g) or _is_wild(s):
            continue
        if string_prefix and i == len(sc) - 1 and not scope_slash:
            if not g.startswith(s):
                return False
        elif g != s:
            return False
    if string_prefix and scope_slash and len(got) == len(sc) and not str(public).split("?", 1)[0].endswith("/"):
        return False
    return True


def edge_auth_for(x: dict[str, Any], by_id: dict[str, dict[str, Any]], public: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(covering, not covering): the checks at the edge on the way in, and for each that does not cover this path, why.

    A check covers a path only when its path scope is shown: `applies_to`, or the route's own path. A listener or
    port check with no `applies_to` is not credited (`unshown`): a proxy rule is not assumed to cover a route unless
    its path scope is shown. A check that skips the path (`except`) does not cover it.
    """
    covering: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    chain, todo, seen = [], [x], set()
    while todo and len(chain) < 12:
        cur = todo.pop(0)
        if cur["id"] in seen:
            continue
        seen.add(cur["id"])
        chain.append(cur)
        todo += [by_id[v] for v in cur.get("via", []) if v in by_id]
    for cur in chain:
        a = cur.get("edge_auth")
        if not a:
            continue
        sp = cur.get("source_kind") in STRING_PREFIX
        scope = a.get("applies_to") or (cur.get("path") if cur["kind"] == "route" else "/") or "/"
        shown = bool(a.get("applies_to") or cur["kind"] == "route")
        rec = {"exposure": cur["id"], "kind": a["kind"], "name": a.get("name", ""), "applies_to": scope, "shown": shown}
        if not _path_under(public, scope, sp):
            skipped.append(dict(rec, why=f"its scope `{scope}` does not include `{public}`"))
        elif any(_path_under(public, e, sp) for e in a.get("except") or []):
            skipped.append(dict(rec, why=f"it skips `{public}` (except {', '.join(a['except'])})"))
        elif not shown:
            skipped.append(dict(rec, unshown=True, why="the file does not show which paths it covers, so it is not assumed to cover this one"))
        else:
            covering.append(rec)
    return covering, skipped


# ----- the join -----

def _group_key(x: dict[str, Any]) -> tuple:
    """Exposures that compete for the same request: one file's rules on one host through the same listeners."""
    if x["kind"] == "route":
        return (x["file"], x.get("host", ""), tuple(sorted(x.get("via", []))))
    return (x["file"], x["id"])


def _sort_key(c: dict[str, Any]) -> tuple:
    return (-c["rank"], -c["length"], c["x"]["id"])


def join(model: dict[str, Any], cfg: dict[str, Any] | None, inventory: dict[str, Any] | None,
         proven_rank: Callable[[dict[str, Any], list[str] | None], int]) -> dict[str, Any]:
    """Match every exposure to the handlers it reaches. Pure: reads the model, returns the join record."""
    cfg = cfg or {}
    exposures = [x for x in model.get("exposures", [])]
    services = model.get("deploy_services", [])
    files_found = sorted(f["path"] for f in (inventory or {}).get("files", [])
                         if f.get("deploy_kind") and f.get("status") in ("new", "changed", "unchanged"))
    files_read = sorted({x["file"] for x in exposures} | {s["file"] for s in services} | {s["file"] for s in model.get("deploy_settings", [])})
    base: dict[str, Any] = {"schema": JOIN_SCHEMA, "assessed": False, "message": "", "files_found": files_found,
                            "files_read": files_read, "exposures": [], "handlers": [], "services": [], "settings": [], "unreached": []}
    if cfg.get("deploy") == "off":
        base["message"] = "deployment not assessed: deploy is off in the config"
        return base
    if not exposures and not services and not model.get("deploy_settings"):
        base["message"] = ("deployment not assessed: no deployment files in the repo" if not files_found else
                           f"deployment not assessed: {len(files_found)} deployment file(s) found, none extracted yet")
        return base
    by_id = {x["id"]: x for x in exposures}
    components = {c for c, info in model.get("components", {}).items() if info.get("machines")}
    handlers = handler_entries(model, proven_rank)
    by_comp: dict[str, list[dict[str, Any]]] = {}
    for h in handlers:
        by_comp.setdefault(h["component"], []).append(h)
    vias = {v for x in exposures for v in x.get("via", [])}
    records: dict[str, dict[str, Any]] = {}
    problems: list[dict[str, Any]] = []
    for x in exposures:
        scope, basis = derive_scope(x, by_id)
        rec: dict[str, Any] = {
            "id": x["id"], "file": x["file"], "kind": x["kind"], "env": x["env"], "env_basis": x["env_basis"],
            "resolution": x["resolution"], "scope": scope, "scope_basis": basis, "scope_claimed": x.get("scope_claimed"),
            "claim_agrees": None if not x.get("scope_claimed") else x["scope_claimed"] == scope,
            "path": x.get("path"), "host": x.get("host"), "service": (x.get("target") or {}).get("service"),
            "via": list(x.get("via") or []), "listen": x.get("listen") or {}, "header_policy": x.get("header_policy") or {},
            "component": None, "component_basis": "", "matches": [], "edge_auth": x.get("edge_auth"),
            "strongest_code_auth": {"rank": 0, "checks": []}, "unresolved_reason": "", "evidence": x["evidence"],
        }
        if x.get("scope_claimed") and x["scope_claimed"] != scope:
            problems.append({"type": "scope-claim-disagrees", "file": x["file"], "exposure": x["id"],
                             "detail": f"the reader claimed scope {x['scope_claimed']!r}; the raw fields give {scope!r} ({basis})",
                             "evidence": x["evidence"][:1]})
        svc = rec["service"]
        if svc:
            rec["component"], rec["component_basis"] = service_component(svc, services, components, cfg.get("deploy_map"))
            if not rec["component"]:
                rec["unresolved_reason"] = rec["component_basis"]
        elif x["kind"] != "listener" or x["id"] not in vias:
            rec["unresolved_reason"] = "the exposure names no service"
        if x["kind"] == "listener" and x["id"] in vias:
            rec["unresolved_reason"] = ""  # a door other rules pass through; the rules carry the routes
        records[x["id"]] = rec
    # Which handlers each exposure reaches. A route competes with the other rules of its group for every handler
    # path, whatever service it sends the request to: a heavier rule that sends a path elsewhere takes it from this
    # component. A published port has no path rules; it reaches every handler of its own component.
    reach: dict[str, dict[tuple, list[dict[str, Any]]]] = {}  # handler key -> group -> candidates
    for x in exposures:
        rec = records[x["id"]]
        if x["kind"] == "listener" and x["id"] in vias:
            continue
        door = x["kind"] in ("port", "listener")
        if x["kind"] == "route" and not x.get("path"):
            if not rec["unresolved_reason"]:
                rec["unresolved_reason"] = "a route with no path"
            continue
        if rec["component"] and not by_comp.get(rec["component"]):
            rec["unresolved_reason"] = f"component `{rec['component']}` has no HTTP entry in the code model"
            continue
        for h in (by_comp.get(rec["component"], []) if door else handlers):
            if x.get("methods") and h["method"] not in ("*", "ANY") and h["method"] not in [m.upper() for m in x["methods"]]:
                continue
            common = {"x": x, "comp": rec["component"], "door": door, "length": len(normalise_path(x.get("path")))}
            if door:
                cand = dict(common, quality="prefix", why="a published port reaches every route of the component",
                            rank=1, public=h["path"])
            else:
                pub = public_path(x, h["path"])
                if pub == NOMATCH:
                    continue
                kind = x.get("match") or "prefix"
                rank = 3 if kind == "exact" else 2 if kind == "prefix" else 1
                if pub == UNKNOWN:
                    cand = dict(common, quality="ambiguous", why=f"rewrite `{x.get('rewrite')}` is not in a form the join reads",
                                rank=rank, public=h["path"])
                else:
                    q, why = match_path(x, pub)
                    if q is None:
                        continue
                    cand = dict(common, quality=q, why=why, rank=rank, public=pub)
            reach.setdefault(h["key"], {}).setdefault(_group_key(x), []).append(cand)
    hmap = {h["key"]: h for h in handlers}
    exposed_by: dict[str, list[dict[str, Any]]] = {}
    for key, groups in reach.items():
        h = hmap[key]
        for cands in groups.values():
            for chosen, quality, why in _winners(cands, h["component"]):
                x = chosen["x"]
                covering, skipped = edge_auth_for(x, by_id, chosen["public"])
                if quality == "ambiguous" and covering:  # which rule or path is meant is not known: no credit
                    skipped = skipped + [dict(c, why="the match is ambiguous, so this check is not credited") for c in covering]
                    covering = []
                rec = records[x["id"]]
                match = {"handler": key, "machine": h["machine"], "transition": h["transition"], "route": h["route"],
                         "quality": quality, "fuzzy": h["fuzzy"], "public_path": chosen["public"], "edge_auth": covering,
                         "edge_auth_skipped": skipped, "code_rank": h["code_rank"], "code_auth": h["code_auth"]}
                if why:
                    match["why"] = why
                rec["matches"].append(match)
                exposed_by.setdefault(key, []).append({"exposure": x["id"], "quality": quality})
                if h["code_rank"] >= rec["strongest_code_auth"]["rank"]:
                    rec["strongest_code_auth"] = {"rank": h["code_rank"], "checks": h["code_auth"]}
    for rec in records.values():
        if rec["component"] and not rec["matches"] and not rec["unresolved_reason"]:
            rec["unresolved_reason"] = (f"no handler of component `{rec['component']}` answers "
                                        + (f"`{rec['path']}`" if rec.get("path") else "this exposure"))
        rec["matches"].sort(key=lambda m: (m["route"], m["handler"]))
    out_handlers = []
    for h in handlers:
        reached = exposed_by.get(h["key"], [])
        out_handlers.append({k: h[k] for k in ("key", "machine", "transition", "component", "route", "fuzzy", "requires",
                                               "requires_rank", "crosses_boundary", "code_auth", "code_rank", "ops_endpoint",
                                               "data_exposed", "trusts_forwarded_identity", "evidence")}
                            | {"exposed_by": sorted(reached, key=lambda r: r["exposure"])})
    recs = [records[x["id"]] for x in exposures]
    inv_files = {f["path"]: f for f in (inventory or {}).get("files", [])}
    svc_recs = service_records(model, components, cfg.get("deploy_map"))
    set_recs = setting_records(model, components, cfg.get("deploy_map"), inv_files)
    matched = [r for r in recs if r["matches"]]
    routes = [r for r in recs if r["kind"] == "route"]
    out = dict(base)
    out.update({
        "assessed": True, "assume": [str(a) for a in cfg.get("deploy_assume") or []],
        "message": (f"deployment assessed from {len(files_read)} of {len(files_found) or len(files_read)} deployment file(s): "
                    f"{len(recs)} exposure(s), {len(matched)} matched to a handler"),
        "exposures": recs, "handlers": out_handlers, "services": svc_recs, "settings": set_recs,
        "unreached": sorted(h["key"] for h in handlers if h["key"] not in exposed_by),
        "problems": problems,
        "coverage": {
            "exposures": len(recs), "matched": len(matched), "unmatched_routes": len([r for r in routes if not r["matches"]]),
            "ambiguous": len([r for r in recs if any(m["quality"] == "ambiguous" for m in r["matches"])]),
            "handlers": len(handlers), "exposed_handlers": len(exposed_by), "fuzzy_handlers": len([h for h in handlers if h["fuzzy"]]),
        },
    })
    return out


def deploy_coverage(join: dict[str, Any] | None, inventory: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the deployment files gave: which were read, which only in part, which not at all, in one line.

    Read is a file a fragment holds facts from. Partial is a file whose facts are a template that was not rendered,
    or only partly known (so no finding from it can be better than `uncertain`). Not read is a deployment file the
    inventory found that no fragment has facts from yet, whatever the reason (not extracted, off in the config). With
    nothing read the line says "deployment not assessed", which is never a clean result."""
    inv_files = sorted(f["path"] for f in (inventory or {}).get("files", [])
                       if f.get("deploy_kind") and f.get("status") in ("new", "changed", "unchanged"))
    if not join:
        found = inv_files
        return {"assessed": False, "read": [], "partial": [], "not_read": found, "found": found,
                "line": "deployment not assessed" + (f": {len(found)} deployment file(s) found, none read yet" if found
                                                     else ": no deployment files, or no model built yet")}
    found = sorted(set(join.get("files_found", [])) | set(inv_files))
    read = sorted(set(join.get("files_read", [])))
    if not join.get("assessed"):
        return {"assessed": False, "read": [], "partial": [], "not_read": found, "found": found,
                "line": (join.get("message") or "deployment not assessed")}
    partial = sorted({r["file"] for r in join.get("exposures", []) if r.get("resolution") in CAPPED_RESOLUTIONS}
                     | {s["file"] for s in join.get("settings", []) if s.get("resolution") in CAPPED_RESOLUTIONS})
    not_read = sorted(set(found) - set(read))
    line = f"deploy coverage: {len(read)} of {len(found) or len(read)} deployment file(s) read"
    line += f"; partial (template or only partly known): {', '.join(partial)}" if partial else "; none partial"
    line += f"; not read: {', '.join(not_read)}" if not_read else "; none left unread"
    return {"assessed": True, "read": read, "partial": partial, "not_read": not_read, "found": found, "line": line}


def _winners(cands: list[dict[str, Any]], comp: str) -> list[tuple[dict[str, Any], str, str]]:
    """Among the rules of one group that match a handler of component `comp`, the ones the server would use for
    it: (rule, quality, why). The rules that send the path to other components compete but are not returned.

    An exact rule beats a prefix, the longest prefix beats a shorter one, and a heavier rule that sends the path
    to another component takes it away (nothing is returned). What cannot be decided is returned as `ambiguous`,
    never forced: a rule that cannot be evaluated, a regex and a prefix that both match (the order the server
    tries them in is not in the file), and rules of equal weight that send the path to different components.
    """
    mine = [c for c in cands if c["comp"] == comp]
    if not mine:
        return []
    door = [c for c in mine if c["door"]]
    if door:
        return [(c, c["quality"], c["why"]) for c in door]
    if any(c["quality"] == "ambiguous" for c in cands):
        return [(c, "ambiguous", c["why"] if c["quality"] == "ambiguous" else "another rule that may apply cannot be evaluated")
                for c in mine]
    kinds = {c["rank"] for c in cands}
    if 1 in kinds and 2 in kinds and 3 not in kinds:
        return [(c, "ambiguous", "a regex rule and a prefix rule both match; which the server uses is not in the file") for c in mine]
    top = sorted(cands, key=_sort_key)
    best = [c for c in top if (c["rank"], c["length"]) == (top[0]["rank"], top[0]["length"])]
    ours = [c for c in best if c["comp"] == comp]
    if not ours:
        return []  # a heavier rule sends this path to another component
    if {c["comp"] for c in best} != {comp}:
        return [(c, "ambiguous", "two rules of equal weight match and send the request to different services") for c in ours]
    return [(ours[0], ours[0]["quality"], ours[0]["why"])]
