"""The `dx-` checks: what the deployment files publish, read against the code model.

These read `model["exposure_join"]`, which `build` derives (deploy.join). They run only when the join was
assessed, so a repo with no deployment files gets no findings from here and the report says "deployment not
assessed" instead of passing it. Edge auth is credited only here, never in `auth-bypass-path` or
`unguarded-boundary`: it never raises a move's proven rank in the code model.

Severity comes from the table deploy.SEVERITY (the most any rule of a check gives is its base in
deploy.DEPLOY_CHECKS). It applies only when the environment is `prod` or `unknown` (one step lower for `unknown`,
deploy.ENV_STEPS); a `dev`, `test` or `staging` fact raises nothing. A fact that is `partial` or `unrendered`, a
match that is ambiguous, or a control the config says is assumed outside the repo caps the finding at `uncertain`
(field `max_status`): it can be raised for a person to read, never confirmed. The cap is enforced where a verdict
is applied (`statemap verdicts`): a `confirmed` ruling becomes `uncertain`. A confirmed deployment finding needs
both sides read, the config and the code (`sides_read` in the verdict, enforced by `validate`).
The catalogue with examples lives in references/deploy-guide.md and references/checks.md.
"""

from __future__ import annotations

from typing import Any, Iterator

from . import deploy
from .checks import Finding, check, finding
from .util import SEVERITY_ORDER

RAISING_ENVS = tuple(deploy.ENV_STEPS)
Way = tuple[dict[str, Any], dict[str, Any]]  # (the exposure's join record, its match to one handler)


def _assessed(model: dict[str, Any]) -> dict[str, Any] | None:
    j = model.get("exposure_join")
    return j if isinstance(j, dict) and j.get("assessed") else None


def lower(severity: str, steps: int) -> str:
    """The severity `steps` places down the scale, never below info."""
    return SEVERITY_ORDER[min(SEVERITY_ORDER.index(severity) + steps, len(SEVERITY_ORDER) - 1)]


def gate_env(severity: str, env: str) -> str | None:
    """The severity an environment allows, or None when it raises nothing."""
    if env not in deploy.ENV_STEPS:
        return None
    return lower(severity, deploy.ENV_STEPS[env])


def gate(severity: str, rec: dict[str, Any]) -> str | None:
    """The severity this exposure's environment allows, or None when it raises nothing."""
    return gate_env(severity, rec["env"])


def _config_ev(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(e, side="config") for e in rec["evidence"][:2]]


def _code_ev(h: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(e, side="code") for e in (h.get("evidence") or [])[:2]]


def _where(rec: dict[str, Any]) -> str:
    what = f"route `{rec['path']}`" if rec.get("path") else f"{rec['kind']} `{rec['id']}`"
    return f"{what} in `{rec['file']}`"


def _env_words(rec: dict[str, Any]) -> str:
    return _env_phrase(rec["env"], rec["env_basis"])


def _env_phrase(env: str, basis: str) -> str:
    return f"environment `{env}`, by {basis}" if env != "unknown" else "an unlabelled environment"


def _cap(f: Finding, why: list[str]) -> Finding:
    if why:
        f["max_status"] = "uncertain"
        f["message"] += " It can only be rated uncertain: " + "; ".join(why) + "."
    return f


def _ways(h: dict[str, Any], recs: dict[str, dict[str, Any]]) -> list[Way]:
    """Every exposure that reaches this handler, with its match."""
    return [(recs[e["exposure"]], next(m for m in recs[e["exposure"]]["matches"] if m["handler"] == h["key"]))
            for e in h["exposed_by"]]


def _facing(rec: dict[str, Any]) -> bool:
    """A way in that the files publish, or do not say they do not: public, or unknown (raised, capped)."""
    return rec["scope"] in ("public", "unknown")


def _code_enough(h: dict[str, Any]) -> bool:
    """The code's own check proves at least what the handler needs (a privilege, or just a signed-in caller)."""
    return h["code_rank"] >= (h["requires_rank"] if h["requires_rank"] > 0 else 1)


def _open_ways(h: dict[str, Any], recs: dict[str, dict[str, Any]], base: str) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """(severity, exposure, match) for each way in that faces the public, in an environment that raises, with no check at
    the edge covering this handler's path. Most severe first."""
    out = []
    for rec, match in _ways(h, recs):
        sev = gate(base, rec)
        if _facing(rec) and not match["edge_auth"] and sev is not None:
            out.append((sev, rec, match))
    out.sort(key=lambda w: (SEVERITY_ORDER.index(w[0]), w[1]["id"]))
    return out


def _cap_reasons(ways: list[Way], j: dict[str, Any], edge: bool = False) -> list[str]:
    """Why a finding resting on these ways can only be uncertain. EDGE: a check at the edge is part of the claim."""
    why = []
    if all(r["resolution"] in deploy.CAPPED_RESOLUTIONS for r, _m in ways):
        why.append("every way in is read from a value that is " + "/".join(sorted({r["resolution"] for r, _m in ways})))
    if all(r["scope"] == "unknown" for r, _m in ways):
        why.append("the files do not say whether any way in is published")
    if edge and any(sk.get("unshown") for _r, m in ways for sk in m["edge_auth_skipped"]):
        why.append("a check at the edge exists but the file does not show which paths it covers")
    if all(m["quality"] == "ambiguous" for _r, m in ways):
        why.append("which handler the rule reaches is ambiguous")
    if j.get("assume"):
        why.append("the config names controls outside the repo (" + ", ".join(j["assume"]) + ")")
    return why


def _published_words(ways: list[Way]) -> str:
    return ("It is published by this config on a public-facing mechanism and not blocked by anything in the repo: "
            if any(r["scope"] == "public" for r, _m in ways) else
            "The config does not say whether it is published, and nothing in the repo blocks it: ")


def _fuzzy_words(h: dict[str, Any]) -> str:
    return " The match is by the route written in the event name, not by a declared route." if h["fuzzy"] else ""


@check("dx-exposed-privileged-route", "deployment")
def _exposed_privileged(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    recs = {r["id"]: r for r in j["exposures"]}
    layers = {m["id"]: m["layer"] for m in model["machines"]}
    rules = deploy.SEVERITY["dx-exposed-privileged-route"]
    for h in j["handlers"]:
        privileged = h["requires_rank"] > 0
        if not privileged and not h["crosses_boundary"]:
            continue
        if _code_enough(h):
            continue
        open_ways = _open_ways(h, recs, rules["needs a privilege" if privileged else "crosses a trust boundary"])
        if not open_ways:
            continue
        sev = open_ways[0][0]
        ways = "; ".join(f"{_where(r)}, {_env_words(r)}" for _, r, _m in open_ways[:3])
        needs = f"needs `{h['requires']}`" if privileged else "crosses a trust boundary"
        pairs = [(r, m) for _, r, m in open_ways]
        f = finding(
            "dx-exposed-privileged-route", "deployment", sev,
            f"`{h['route']}` {needs} but nothing checks who calls it: no check in the code, none at the edge. "
            + _published_words(pairs) + f"{ways}.{_fuzzy_words(h)}",
            machine=h["machine"], subject=h["route"], layer=layers.get(h["machine"]),
            evidence=_code_ev(h) + [e for _, r, _m in open_ways[:3] for e in _config_ev(r)],
            suggestion="Add an authentication check to the handler, or an auth rule on this route in the config, "
                       "or stop publishing the route.")
        yield _cap(f, _cap_reasons(pairs, j, edge=True))


@check("dx-internal-published", "deployment")
def _internal_published(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    rules = deploy.SEVERITY["dx-internal-published"]
    services = j.get("services", [])
    for rec in j["exposures"]:
        name = rec.get("service")
        if not name or rec["scope"] not in ("public", "unknown"):
            continue
        # A proxy route to a service in a backend trust zone is the normal design; ports and listeners bypass the
        # proxy. A route to a datastore image is still a fault, so only the zone reading is skipped for routes.
        mine = [s for s in services if s["name"] == name and s["internal"]
                and not (rec.get("kind") == "route" and s["internal"] == "internal component")]
        # A service is internal by what it is (an image, a trust zone), never by its name. The file of the
        # exposure speaks first: `db` in a dev override is not `db` in the production file.
        svc = next((s for s in sorted(mine, key=lambda s: s["file"] != rec["file"])), None)
        if svc is None:
            continue
        sev = gate(rules[svc["internal"]], rec)
        if sev is None:
            continue
        pair = [(rec, {"quality": "exact"})]
        f = finding(
            "dx-internal-published", "deployment", sev,
            f"Service `{name}` is internal ({svc['internal_reason']}), yet {_where(rec)} publishes it ({_env_words(rec)}). "
            + ("It is published by this config on a public-facing mechanism and not blocked by anything in the repo: "
               if rec["scope"] == "public" else "The config does not say whether it is published, and nothing in the repo blocks it: ")
            + f"{rec['scope_basis']}.",
            subject=rec["id"], layer="architecture",
            evidence=_config_ev(rec) + [dict(e, side="config") for e in svc["evidence"][:1]],
            suggestion="Stop publishing the port, or bind it to 127.0.0.1, or put it on a network only the services that need "
                       "it can reach.")
        yield _cap(f, _cap_reasons(pair, j))


@check("dx-debug-in-prod", "deployment")
def _debug_in_prod(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    base = deploy.SEVERITY["dx-debug-in-prod"]["debug on"]
    for st in j.get("settings", []):
        if st["kind"] not in ("debug", "verbose-errors") or st["value_class"] not in ("on", "templated"):
            continue
        sev = gate_env(base, st["env"])
        # The key must be one the code reads; a setting nothing reads changes nothing.
        if sev is None or not st["reads"]:
            continue
        why = []
        if st["value_class"] == "templated":
            why.append("the value is a template this tool does not render, so whether it is on is not known")
        if not st["component"]:
            why.append("the setting does not say which component it applies to, so the code that reads the key may belong to another")
        read = st["reads"][0]["evidence"][0]
        f = finding(
            "dx-debug-in-prod", "deployment", sev,
            f"`{st['key']}` is set {'on' if st['value_class'] == 'on' else 'to a template'} in `{st['file']}` "
            f"({_env_phrase(st['env'], st['env_basis'])}), and the code reads that key at `{read['file']}` line {read['line']}. "
            f"A {st['kind'].replace('-', ' ')} setting can show callers stack traces, settings or an interactive console.",
            subject=f"{st['key']}@{st['file']}", layer="architecture",
            evidence=[dict(e, side="config") for e in st["evidence"][:2]] + [dict(e, side="code") for r in st["reads"][:2] for e in r["evidence"][:1]],
            suggestion=f"Turn `{st['key']}` off in this file, and set it only in the development override.")
        yield _cap(f, why)


@check("dx-ops-endpoint-exposed", "deployment")
def _ops_endpoint(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    recs = {r["id"]: r for r in j["exposures"]}
    layers = {m["id"]: m["layer"] for m in model["machines"]}
    rules = deploy.SEVERITY["dx-ops-endpoint-exposed"]
    for h in j["handlers"]:
        data = [d for d in h["data_exposed"] if d != "none"]
        # A constant `ok` gives nothing away; a handler that checks who calls it is not given away either.
        if not h["ops_endpoint"] or not data or h["code_rank"] > 0:
            continue
        worst = min((rules[d] for d in data if d in rules), key=SEVERITY_ORDER.index, default=None)
        if worst is None:
            continue
        open_ways = _open_ways(h, recs, worst)
        if not open_ways:
            continue
        pairs = [(r, m) for _, r, m in open_ways]
        ways = "; ".join(f"{_where(r)}, {_env_words(r)}" for _, r, _m in open_ways[:3])
        f = finding(
            "dx-ops-endpoint-exposed", "deployment", open_ways[0][0],
            f"`{h['route']}` is an operations endpoint ({h['ops_endpoint']}) whose answer gives away {', '.join(data)}, and no check "
            f"in the code or at the edge stands in front of it. " + _published_words(pairs) + f"{ways}.{_fuzzy_words(h)}",
            machine=h["machine"], subject=h["route"], layer=layers.get(h["machine"]),
            evidence=_code_ev(h) + [e for _, r, _m in open_ways[:3] for e in _config_ev(r)],
            suggestion="Serve the endpoint on an internal port or network, or add a check at the edge, or leave the data out of the answer.")
        yield _cap(f, _cap_reasons(pairs, j, edge=True))


@check("dx-edge-auth-bypass", "deployment")
def _edge_auth_bypass(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    recs = {r["id"]: r for r in j["exposures"]}
    layers = {m["id"]: m["layer"] for m in model["machines"]}
    rules = deploy.SEVERITY["dx-edge-auth-bypass"]
    for h in j["handlers"]:
        if _code_enough(h):
            continue
        privileged = h["requires_rank"] > 0
        # The check at the edge protects one way in (a way in that raises something, in an environment that does).
        covered = [(r, m) for r, m in _ways(h, recs) if _facing(r) and m["edge_auth"] and r["env"] in deploy.ENV_STEPS]
        if not covered:
            continue
        open_ways = _open_ways(h, recs, rules["needs a privilege" if privileged else "no privilege needed"])
        if not open_ways:
            continue
        pairs = [(r, m) for _, r, m in open_ways]

        def how(r: dict[str, Any], m: dict[str, Any]) -> str:
            real = [sk for sk in m["edge_auth_skipped"] if not sk.get("unshown")]
            return _where(r) + f", {_env_words(r)}" + (f" ({real[0]['why']})" if real else "")

        protected = "; ".join(f"{_where(r)} ({', '.join(sorted({e['kind'] for e in m['edge_auth']}))})" for r, m in covered[:2])
        needs = f"needs `{h['requires']}`" if privileged else "needs a signed-in caller"
        f = finding(
            "dx-edge-auth-bypass", "deployment", open_ways[0][0],
            f"`{h['route']}` {needs} and checks nothing itself. A check at the edge protects it on one way in: {protected}. "
            f"Another way in reaches the same handler with no such check. {_published_words(pairs)}"
            + "; ".join(how(r, m) for r, m in pairs[:3]) + "."
            + (" The same way in is also raised by `dx-exposed-privileged-route`, which asks only whether any check stands in front." if privileged else "")
            + _fuzzy_words(h),
            machine=h["machine"], subject=h["route"], layer=layers.get(h["machine"]),
            evidence=_code_ev(h) + [e for r, _m in pairs[:2] for e in _config_ev(r)] + [e for r, _m in covered[:1] for e in _config_ev(r)],
            suggestion="Close the other way in (stop publishing the port, or send it through the same proxy), or put the same "
                       "check on it, or add a check in the handler so it does not rely on the edge.")
        yield _cap(f, _cap_reasons(pairs, j, edge=True))


def _sets_or_strips(rec: dict[str, Any], recs: dict[str, dict[str, Any]]) -> bool:
    """The exposure, or a listener it passes through, sets or strips an identity header."""
    seen: set[str] = set()
    todo = [rec]
    while todo and len(seen) < 12:
        cur = todo.pop()
        if cur["id"] in seen:
            continue
        seen.add(cur["id"])
        hp = cur.get("header_policy") or {}
        if hp.get("sets") or hp.get("strips"):
            return True
        todo += [recs[v] for v in cur.get("via", []) if v in recs]
    return False


@check("dx-forwarded-identity-spoofable", "deployment")
def _forwarded_identity(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    recs = {r["id"]: r for r in j["exposures"]}
    layers = {m["id"]: m["layer"] for m in model["machines"]}
    base = deploy.SEVERITY["dx-forwarded-identity-spoofable"]["header trusted"]
    for h in j["handlers"]:
        if not h["trusts_forwarded_identity"]:
            continue
        ways = []
        for rec, match in _ways(h, recs):
            sev = gate(base, rec)
            if _facing(rec) and sev is not None and not _sets_or_strips(rec, recs):
                ways.append((sev, rec, match))
        if not ways:
            continue
        ways.sort(key=lambda w: (SEVERITY_ORDER.index(w[0]), w[1]["id"]))
        pairs = [(r, m) for _, r, m in ways]
        why = _cap_reasons(pairs, j)
        if all(m["edge_auth"] and any(e["kind"] in ("forward-auth", "oauth", "jwt") for e in m["edge_auth"]) for _r, m in pairs):
            why.append("every such way in has an identity check at the edge that may set the header without the file showing it")
        f = finding(
            "dx-forwarded-identity-spoofable", "deployment", ways[0][0],
            f"`{h['route']}` takes who the caller is from a header a proxy is meant to set, but these ways in neither set nor strip "
            f"an identity header, so a caller can send the header and be anyone. {_published_words(pairs)}"
            + "; ".join(f"{_where(r)}, {_env_words(r)}" for _, r, _m in ways[:3]) + f".{_fuzzy_words(h)}",
            machine=h["machine"], subject=h["route"], layer=layers.get(h["machine"]),
            evidence=_code_ev(h) + [e for _, r, _m in ways[:3] for e in _config_ev(r)],
            suggestion="Have every proxy rule in front of the handler overwrite or remove the identity header, and stop publishing "
                       "the port that skips the proxy.")
        yield _cap(f, why)


@check("dx-tls-off", "deployment")
def _tls_off(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    rules = deploy.SEVERITY["dx-tls-off"]
    for rec in j["exposures"]:
        listen = rec.get("listen") or {}
        # Only what the file says: a listener that states it serves plain text, with no redirect to https.
        if rec["kind"] == "route" or listen.get("tls") is not False or listen.get("redirect_to_tls"):
            continue
        if str(listen.get("protocol") or "http").lower() != "http" or rec["scope"] != "public":
            continue
        sev = gate(rules["plain http"], rec)
        if sev is None:
            continue
        f = finding(
            "dx-tls-off", "deployment", sev,
            f"{_where(rec).capitalize()} serves plain HTTP and does not redirect to https ({_env_words(rec)}); {rec['scope_basis']}. "
            "Anything sent to it, passwords and session cookies included, can be read or changed on the way.",
            subject=rec["id"], layer="architecture", evidence=_config_ev(rec),
            suggestion="Serve the listener over TLS, or redirect every request to an https address, or say in `deploy_assume` that "
                       "something in front ends TLS.")
        yield _cap(f, _cap_reasons([(rec, {"quality": "exact"})], j))
    for st in j.get("settings", []):
        sev = gate_env(rules["upstream not verified"], st["env"])
        if st["kind"] != "tls-off" or st["value_class"] not in ("on", "templated") or sev is None:
            continue
        why = (["the value is a template this tool does not render, so whether it is on is not known"] if st["value_class"] == "templated" else [])
        if j.get("assume"):
            why.append("the config names controls outside the repo (" + ", ".join(j["assume"]) + ")")
        f = finding(
            "dx-tls-off", "deployment", sev,
            f"`{st['key']}` in `{st['file']}` turns TLS checking off ({_env_phrase(st['env'], st['env_basis'])}): a proxy or client "
            "that does not verify the certificate of what it talks to cannot tell the real service from one that pretends to be it.",
            subject=f"{st['key']}@{st['file']}", layer="architecture", evidence=[dict(e, side="config") for e in st["evidence"][:2]],
            suggestion=f"Turn `{st['key']}` off in this file so the certificate is verified, and trust the right certificate authority instead.")
        yield _cap(f, why)


@check("dx-unmatched-exposure", "deployment")
def _unmatched_exposure(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    base = deploy.SEVERITY["dx-unmatched-exposure"]["coverage note"]
    for rec in j["exposures"]:
        if rec["kind"] != "route" or rec["matches"]:
            continue
        reason = rec["unresolved_reason"] or "no handler was matched"
        f = finding(
            "dx-unmatched-exposure", "deployment", base,
            f"{_where(rec).capitalize()} reaches no handler in the code model: {reason}. This is a coverage note: "
            "either the extractor missed the route, or the config is stale or names something that does not exist.",
            subject=rec["id"], layer="architecture", evidence=_config_ev(rec),
            suggestion="Check the route exists. If it does, extract it again with its full path in `route`; "
                       "if it does not, remove the rule.")
        if rec["resolution"] in deploy.CAPPED_RESOLUTIONS:
            f["message"] += f" The rule is read from a value that is {rec['resolution']}."
        yield f


# ---------- dx-env-divergence ----------

# A setting of one of these kinds that is `on` makes a system more open.
OPEN_SETTINGS = ("debug", "verbose-errors", "tls-off", "expose-metrics", "expose-docs", "cors-any")
SETTING_OFF = ("off", "unset")


def _pair_key(rec: dict[str, Any]) -> tuple:
    """What makes two exposures the same one in two environments: the same kind of door, to the same service, at the same
    path or port. The host is left out, because a staging host is never the production one."""
    return (rec["kind"], rec.get("service") or "", "/" + "/".join(deploy.normalise_path(rec.get("path"))) if rec.get("path") else "",
            (rec.get("listen") or {}).get("port"))


def _divergent_exposures(j: dict[str, Any]) -> Iterator[Finding]:
    rules = deploy.SEVERITY["dx-env-divergence"]
    staging: dict[tuple, dict[str, Any]] = {}
    for rec in sorted(j["exposures"], key=lambda r: r["id"]):
        if rec["env"] == "staging":
            staging.setdefault(_pair_key(rec), rec)
    handlers = {h["key"]: h for h in j["handlers"]}
    for prod in j["exposures"]:
        twin = staging.get(_pair_key(prod)) if prod["env"] == "prod" else None
        if not twin:
            continue
        reasons = []
        if deploy.OPENNESS[prod["scope"]] > deploy.OPENNESS[twin["scope"]] >= 0:
            reasons.append(f"its scope is `{prod['scope']}` ({prod['scope_basis']}) where the staging one is `{twin['scope']}` ({twin['scope_basis']})")
        # A lost check only counts when prod is at least cluster-wide; host-local is narrower than staging's public rule.
        lost = bool(twin["edge_auth"]) and not prod["edge_auth"] and deploy.OPENNESS[prod["scope"]] != 0
        if lost:
            reasons.append(f"staging has a {twin['edge_auth']['kind']} check at the edge and this one has none")
        if not reasons:
            continue
        sev = rules["check missing in prod"] if lost else rules["more open"]
        ev = _config_ev(prod)[:1] + [dict(e, side="config") for e in twin["evidence"][:1]]
        h = next((handlers[m["handler"]] for m in prod["matches"] if m["handler"] in handlers), None)
        f = finding(
            "dx-env-divergence", "deployment", sev,
            f"{_where(prod).capitalize()} ({_env_words(prod)}) is more open than {_where(twin)} ({_env_words(twin)}): "
            + "; ".join(reasons) + ". The two files may not describe the same service, and a staging setup that is meant to be "
            "closed is not a fault.",
            subject=prod["id"], layer="architecture", evidence=ev + (_code_ev(h)[:1] if h else []),
            suggestion="Check that the `prod` file is meant to be more open. If not, give it the same check or the same limit staging has.")
        why = [f"{r['id']} is read from a value that is {r['resolution']}" for r in (prod, twin) if r["resolution"] in deploy.CAPPED_RESOLUTIONS]
        if prod["scope"] == "unknown":
            why.append("the files do not say whether any way in is published")
        if j.get("assume"):
            why.append("the config names controls outside the repo (" + ", ".join(j["assume"]) + ")")
        yield _cap(f, why)


def _divergent_settings(j: dict[str, Any]) -> Iterator[Finding]:
    rules = deploy.SEVERITY["dx-env-divergence"]
    staging: dict[tuple, dict[str, Any]] = {}
    for st in sorted(j.get("settings", []), key=lambda s: (s["file"], s["key"])):
        if st["env"] == "staging":
            staging.setdefault((st["key"], st["kind"], st.get("applies_to") or ""), st)
    for st in j.get("settings", []):
        twin = staging.get((st["key"], st["kind"], st.get("applies_to") or "")) if st["env"] == "prod" else None
        if not twin or st["kind"] not in OPEN_SETTINGS or st["value_class"] not in ("on", "templated") \
                or twin["value_class"] not in SETTING_OFF:
            continue
        f = finding(
            "dx-env-divergence", "deployment", rules["more open"],
            f"`{st['key']}` ({st['kind']}) is {'on' if st['value_class'] == 'on' else 'a template'} in `{st['file']}` "
            f"({_env_phrase(st['env'], st['env_basis'])}) and {twin['value_class']} in `{twin['file']}` "
            f"({_env_phrase(twin['env'], twin['env_basis'])})."
            + (" The file labelled `prod` turns it on where the staging one has it off." if st["value_class"] == "on"
               else " It may be on once the template is filled in; this tool does not render templates."),
            subject=f"{st['key']}@{st['file']}", layer="architecture",
            evidence=[dict(e, side="config") for e in st["evidence"][:1] + twin["evidence"][:1]],
            suggestion=f"Check that `{st['key']}` is meant to be on in the `prod` file; if not, turn it off there as it is in staging.")
        yield _cap(f, (["the value is a template this tool does not render, so whether it is on is not known"]
                       if st["value_class"] == "templated" else []))


@check("dx-env-divergence", "deployment")
def _env_divergence(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    yield from _divergent_exposures(j)
    yield from _divergent_settings(j)
