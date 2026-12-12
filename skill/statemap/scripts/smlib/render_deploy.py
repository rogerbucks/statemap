"""The exposure map: what the deployment files publish, joined to the code that answers it, for the HTML report.

`prepare` turns the model's `exposure_join` into plain rows (pure data, tested without any HTML). `section` draws them:
for each environment a map whose rows run left to right, outside (the scope the files give it), the edge (the route or
port, with its check in front, if one was read), the service that runs it, and the code that answers it. Every row
opens in place (a native <details>, so it works with scripting off) to show the config line and the handler line, each a
link; every exposure is also a linked list (on screen at Full, and always in print, because a closed row does not print),
which is what a screen reader walks too.

The three altitudes: Overview is the coverage and the counts; Working is the map with the clean rows hidden (a row is
clean when no open finding is about it, it is fully read and nothing about it is unmatched or in doubt); Full shows
every row, the raw fields and how its scope was derived. Hidden is never deleted: a clean row is in the page, marked.

Colour carries meaning and always comes with a word: amber for a public-facing scope, green for an edge check, grey for
everything else, the finding's own severity colour on a row with an open finding. The wording never says that anything
is reachable from the internet, safe, or production without the rule that says so (`wording_problems`).
"""

from __future__ import annotations

import html
import re
from collections import Counter
from typing import Any

from . import deploy, plain
from .checks import statuses

ENV_ORDER = ("prod", "unknown", "staging", "dev", "test")
OPEN = set(statuses("shown"))
SEV = ("critical", "high", "medium", "low", "info")
# What a deployment report may not say, by itself (references/checks.md). A hit is allowed only inside an element
# that carries the rule that makes it true (`data-basis`).
FORBIDDEN = (("internet", re.compile(r"\binternet\b", re.I)),
             ("safe", re.compile(r"\bsafe\b", re.I)),
             ("production", re.compile(r"\bproduction\b", re.I)))
_ID = re.compile(r"[^A-Za-z0-9_]+")


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def md(text: str) -> str:
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


def _sev_rank(sev: str) -> int:
    return SEV.index(sev) if sev in SEV else len(SEV)


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("file") != b.get("file"):
        return False
    lo, hi = a.get("line", 0), a.get("end_line") or a.get("line", 0)
    lo2, hi2 = b.get("line", 0), b.get("end_line") or b.get("line", 0)
    return lo <= hi2 and lo2 <= hi


def related_exposures(f: dict[str, Any], join: dict[str, Any]) -> list[str]:
    """The exposures a deployment finding is about: named in its subject, or answering the route it names, or whose
    config lines are the ones the finding cites. In the join's order, so the list is stable."""
    subject = str(f.get("subject", ""))
    tokens = set(re.split(r"[\s|,@]+", subject)) | {subject}  # not split on ":", which an exposure id may contain
    config = [e for e in f.get("evidence", []) if e.get("side") == "config"]
    out = []
    for r in join.get("exposures", []):
        if r["id"] in tokens:
            out.append(r["id"])
        elif r.get("scope") in ("public", "unknown") and any(m["route"] == subject and m["machine"] == f.get("machine") for m in r.get("matches", [])):
            out.append(r["id"])
        elif any(_overlap(e, ev) for e in config for ev in r.get("evidence", [])):
            out.append(r["id"])
    return out


def _attention(r: dict[str, Any], findings: list[dict[str, Any]]) -> list[str]:
    """Why a row stays at the Working altitude. Empty means the row is clean."""
    why = []
    if findings:
        why.append("open finding")
    if r.get("claim_agrees") is False:
        why.append(f"the file's own claim ({r.get('scope_claimed')}) disagrees with the scope worked out")
    if r.get("resolution") in deploy.CAPPED_RESOLUTIONS:
        why.append("template or only partly read" if r["resolution"] == "partial" else "template not rendered")
    if any(m["quality"] == "ambiguous" for m in r.get("matches", [])):
        why.append("which rule applies is not settled")
    if r.get("scope") in ("public", "unknown") and r.get("unresolved_reason") and r.get("kind") == "route":
        why.append("no handler in the code matched")
    if r.get("scope") == "unknown":
        why.append("scope not known from the files read")
    if any(m.get("fuzzy") for m in r.get("matches", [])):
        why.append("matched by event name only")
    if r.get("env") == "unknown":
        why.append("environment not named by the files read")
    return why


def _anchor(prefix: str, ident: str, taken: set[str]) -> str:
    """A page id for `ident` that no other id on the map shares: ids that slug alike (web:80, web-80) get a number."""
    base = a = prefix + (_ID.sub("-", ident).strip("-").lower() or "x")
    n = 1
    while a in taken:
        n += 1
        a = f"{base}-{n}"
    taken.add(a)
    return a


def edge_state(r: dict[str, Any], matches: list[dict[str, Any]], raw: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The check in front of a row, from the join's own covering and skipped results (never from the raw fact alone).

    `covered`: every way in the row reaches is covered by a check whose path scope is shown. `not_credited`: a check was
    read but is not credited (it skips the path, its scope is not shown, or it covers only some handlers). `none`."""
    def known(rec: dict[str, Any]) -> dict[str, Any]:
        return dict(rec, **{"except": list((raw.get(rec["exposure"], {}).get("edge_auth") or {}).get("except") or [])})
    if matches:
        covs = [m.get("edge_auth") or [] for m in matches]
        skipped = [k for m in matches for k in m.get("edge_auth_skipped", [])]
        covering = [c for cs in covs for c in cs]
        full = all(covs)
    else:
        x = raw.get(r["id"])
        covering, skipped = deploy.edge_auth_for(x, raw, r.get("path") or "/") if x else ([], [])
        full = bool(covering)
    seen: set[str] = set()
    def uniq(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in recs:
            k = json_key(c)
            if k not in seen:
                seen.add(k)
                out.append(known(c))
        return out
    cov, skp = uniq(covering), uniq(skipped)
    if cov and full:
        return {"state": "covered", "words": plain.edge_cover_words(cov, [])}
    if cov or skp:
        return {"state": "not_credited", "words": plain.edge_cover_words(cov, skp)}
    return {"state": "none", "words": plain.edge_check_words(None)}


def json_key(rec: dict[str, Any]) -> str:
    return "|".join(str(rec.get(k)) for k in ("exposure", "kind", "name", "applies_to", "why"))


def _label(r: dict[str, Any]) -> str:
    if r.get("path"):
        return str(r["path"]) + (f" ({r['host']})" if r.get("host") else "")
    port = (r.get("listen") or {}).get("port")
    if port:
        return f"port {port}"
    return r["id"]


def prepare(model: dict[str, Any], inventory: dict[str, Any] | None = None) -> dict[str, Any]:
    """The exposure map as data. Never raises on a model without a join: that is "deployment not assessed"."""
    join = model.get("exposure_join")
    cov = deploy.deploy_coverage(join, inventory)
    out: dict[str, Any] = {"assessed": bool(join and join.get("assessed")), "coverage": cov, "message": (join or {}).get("message", ""),
                           "rows": [], "settings": [], "by_finding": {}, "setting_links": {}, "findings": [], "unreached": [], "assume": []}
    if not out["assessed"]:
        return out
    quotes = {(x.get("file"), x["id"]): x.get("quote", "") for x in model.get("exposures", [])}
    handlers = {h["key"]: h for h in join.get("handlers", [])}
    raw = {x["id"]: x for x in model.get("exposures", [])}
    taken: set[str] = set()
    dfind = [f for f in model.get("findings", []) if f.get("category") == "deployment" and f.get("status", "candidate") in OPEN]
    out["findings"] = [f["id"] for f in dfind]
    by_exposure: dict[str, list[dict[str, Any]]] = {}
    for f in dfind:
        rel = related_exposures(f, join)
        out["by_finding"][f["id"]] = rel
        for eid in rel:
            by_exposure.setdefault(eid, []).append(f)
    for r in join["exposures"]:
        fs = sorted(by_exposure.get(r["id"], []), key=lambda f: (_sev_rank(f["severity"]), f["id"]))
        ms = []
        for m in r.get("matches", []):
            h = handlers.get(m["handler"], {})
            ms.append({**m, "requires": h.get("requires"), "evidence": h.get("evidence", []),
                       "ops_endpoint": h.get("ops_endpoint"), "data_exposed": h.get("data_exposed", [])})
        why = _attention(r, fs)
        out["rows"].append({
            "id": r["id"], "anchor": _anchor("ex-", r["id"], taken), "env": r["env"], "env_basis": r["env_basis"],
            "kind": r["kind"], "label": _label(r), "scope": r["scope"], "scope_basis": r["scope_basis"], "file": r["file"],
            "resolution": r["resolution"], "service": r.get("service"), "component": r.get("component"),
            "component_basis": r.get("component_basis", ""), "edge_auth": r.get("edge_auth"), "edge": edge_state(r, ms, raw), "matches": ms,
            "unresolved_reason": r.get("unresolved_reason", ""), "evidence": r.get("evidence", []),
            "quote": quotes.get((r["file"], r["id"]), ""), "via": r.get("via", []), "host": r.get("host"),
            "listen": r.get("listen") or {}, "header_policy": r.get("header_policy") or {},
            "scope_claimed": r.get("scope_claimed"), "claim_agrees": r.get("claim_agrees"),
            "findings": [f["id"] for f in fs], "severity": fs[0]["severity"] if fs else None,
            "attention": why, "clean": not why,
        })
    for s in join.get("settings", []):
        fs = [f for f in dfind if str(f.get("subject", "")) == f"{s['key']}@{s['file']}"]
        anchor = _anchor("st-", f"{s['key']}-{s['file']}", taken)
        out["settings"].append({**s, "anchor": anchor, "findings": [f["id"] for f in fs], "severity": min((f["severity"] for f in fs), key=_sev_rank, default=None)})
        for f in fs:
            out["setting_links"].setdefault(f["id"], []).append({"label": f"{s['key']} in {s['file']}", "anchor": anchor})
    out["unreached"] = [{"key": h["key"], "route": h["route"], "evidence": h["evidence"]}
                        for h in join.get("handlers", []) if h["key"] in set(join.get("unreached", []))]
    out["assume"] = list(join.get("assume", []))
    return out


# ---------- the drawing ----------

def _link(ctx: Any, ev: dict[str, Any]) -> str:
    return ctx.link(ev) if ev.get("file") and ev.get("line") else ""


def _scope_chip(ctx: Any, scope: str) -> str:
    info = ctx.style["exposure"]["scope"].get(scope) or {"colour": ctx.style["exposure"]["line"], "label": plain.SCOPE_PLAIN.get(scope, scope)}
    return f'<span class="exchip" style="color:{info["colour"]};border-color:{info["colour"]}">{esc(info["label"])}</span>'


def _edge_sentence(edge: dict[str, Any]) -> str:
    return {"covered": "edge check: ", "not_credited": "check read, not credited: "}.get(edge["state"], "") + edge["words"]


def _edge_badge(ctx: Any, edge: dict[str, Any]) -> str:
    """Green only when the join credits a check whose path scope is shown; a check read but not credited is grey and says so."""
    st = edge["state"]
    info = ctx.style["exposure"]["edge"]["checked" if st == "covered" else "none"]
    if st == "covered":
        label = f'{esc(info["label"])}: {esc(edge["words"])}'
    elif st == "not_credited":
        label = f'Check read, not credited: {esc(edge["words"])}'
    else:
        label = esc(info["label"])
    return f'<span class="exchip exedge" style="color:{info["colour"]};border-color:{info["colour"]}">{label}</span>'


def _handlers_cell(row: dict[str, Any]) -> str:
    ms = row["matches"]
    if not ms:
        reason = row["unresolved_reason"] or ("nothing in the code to match: it is a port, not a route" if row["kind"] != "route" else "no handler matched")
        return f'<span class="exnone">No handler matched</span><span class="exsub">{esc(reason)}</span>'
    shown = "".join(
        f'<span class="exh"><code>{esc(m["route"])}</code> <span class="exsub">code: {esc(plain.code_check_words(m.get("code_auth"), m.get("requires")))}'
        + (f" · {esc(m['quality'])} match" if m["quality"] != "exact" else "") + "</span></span>"
        for m in ms[:3])
    more = f'<span class="exsub">+{len(ms) - 3} more, listed when the row is open</span>' if len(ms) > 3 else ""
    return shown + more


def _service_cell(row: dict[str, Any]) -> str:
    if row.get("service"):
        comp = f' runs <code>{esc(row["component"])}</code>' if row.get("component") else ""
        return f'<span class="exh"><code>{esc(row["service"])}</code>{comp}</span>'
    return '<span class="exnone">No service named</span>' + (f'<span class="exsub">{esc(row["unresolved_reason"])}</span>' if row["unresolved_reason"] and row["kind"] != "route" else "")


def _row(row: dict[str, Any], ctx: Any, findings: dict[str, dict[str, Any]], altitude: str) -> str:
    border = ctx.sev_colour(row["severity"]) if row["severity"] else (ctx.style["exposure"]["attention"] if row["attention"] else ctx.style["exposure"]["line"])
    flags = []
    if row["findings"]:
        n = len(row["findings"])
        flags.append(f'<span class="pill" style="background:{ctx.sev_colour(row["severity"])}">{esc(ctx.style["severity"].get(row["severity"], {}).get("label", row["severity"]))}</span> '
                     f'{n} open {"finding" if n == 1 else "findings"}')
    flags += [esc(w) for w in row["attention"] if w != "open finding"]
    if row["resolution"] != "literal":
        flags.append(esc(f"read as: {row['resolution']}"))
    flag_html = f'<span class="exflags">{" · ".join(flags)}</span>' if flags else ""
    kind = {"route": "route", "port": "port", "listener": "listener"}.get(row["kind"], row["kind"])
    cells = (f'<span class="exc exc-out"><span class="exh">{_scope_chip(ctx, row["scope"])}</span></span>'
             f'<span class="exc exc-edge"><span class="exh"><strong>{esc(row["label"])}</strong> <span class="exsub">{esc(kind)}</span></span>{_edge_badge(ctx, row["edge"])}</span>'
             f'<span class="exc exc-svc">{_service_cell(row)}</span>'
             f'<span class="exc exc-code">{_handlers_cell(row)}</span>')
    body = [f'<p><strong>In the deployment file:</strong> <code>{esc(row["quote"] or "(no quote kept)")}</code> {ctx.links(row["evidence"], 4)}</p>']
    if row["matches"]:
        items = []
        for m in row["matches"]:
            edge = ", ".join(e["kind"] for e in m.get("edge_auth", [])) or "none read"
            items.append(f'<li><code>{esc(m["route"])}</code>: {esc(m["quality"])} match{" by event name only" if m.get("fuzzy") else ""}; '
                         f'code check: {esc(plain.code_check_words(m.get("code_auth"), m.get("requires")))}; edge check: {esc(edge)} '
                         f'{ctx.links(m.get("evidence", []), 2)}</li>')
        body.append('<p><strong>In the code:</strong></p><ul class="exlinks">' + "".join(items) + "</ul>")
    else:
        body.append(f'<p><strong>In the code:</strong> no handler matched. {esc(row["unresolved_reason"])}</p>')
    if row["findings"]:
        body.append('<p><strong>Open findings about it:</strong> ' + " ".join(
            f'<a href="#{esc(fid)}">{esc(findings[fid]["check"])}</a>' for fid in row["findings"] if fid in findings) + "</p>")
    env_line = plain.ENV_PLAIN.get(row["env"], row["env"])
    body.append(f'<p class="muted">Environment: {esc(env_line)}, <span data-basis="1">rule: {esc(row["env_basis"])}</span>. '
                f'Scope: {esc(plain.SCOPE_PLAIN.get(row["scope"], row["scope"]))}, because {esc(row["scope_basis"])}.</p>')
    raw = [("kind", row["kind"]), ("file", row["file"]), ("environment", f"{row['env']} (rule: {row['env_basis']})"),
           ("read as", f"{row['resolution']}: {plain.RESOLUTION_PLAIN.get(row['resolution'], '')}"),
           ("scope worked out", f"{row['scope']}: {row['scope_basis']}"),
           ("scope the file claims", row["scope_claimed"] or "none"),
           ("reached through", ", ".join(row["via"]) or "nothing else"), ("host", row["host"] or "none"),
           ("listen", ", ".join(f"{k} {v}" for k, v in row["listen"].items()) or "none"),
           ("headers set or removed", ", ".join(f"{k} {v}" for k, v in row["header_policy"].items()) or "none read"),
           ("service and component", f"{row['service'] or 'none named'} / {row['component'] or 'none'}"
            + (f" ({row['component_basis']})" if row["component_basis"] else ""))]
    body.append('<div class="exraw lvl-f"><p><strong>The raw facts and how the scope was worked out</strong></p><dl>'
                + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in raw) + "</dl></div>")
    cls = f"exrow {altitude}" + ("" if row["attention"] else " exclean")
    return (f'<details class="{cls}" id="{esc(row["anchor"])}" style="border-left-color:{border}">'
            f'<summary class="exsum">{cells}{flag_html}</summary><div class="exbody">{"".join(body)}</div></details>')


def _linked_list(rows: list[dict[str, Any]], ctx: Any) -> str:
    """Every exposure as a list, each with its config line and handler lines linked: the map without the drawing."""
    items = []
    for r in rows:
        hs = "; ".join(f'<code>{esc(m["route"])}</code> {ctx.links(m.get("evidence", []), 2)}' for m in r["matches"]) or "no handler matched"
        items.append(f'<li><a href="#{esc(r["anchor"])}">{esc(r["id"])}</a>: {esc(r["label"])}, {esc(plain.SCOPE_PLAIN.get(r["scope"], r["scope"]))}, '
                     f'{esc(_edge_sentence(r["edge"]))}. Config: {ctx.links(r["evidence"], 4)} Code: {hs}</li>')
    return f'<ol class="exlist">{"".join(items)}</ol>'


def _counts(data: dict[str, Any]) -> str:
    rows = data["rows"]
    sc = Counter(r["scope"] for r in rows)
    parts = [f"{sc[k]} {plain.SCOPE_PLAIN[k]}" for k in ("public", "cluster", "host-local", "unknown") if sc[k]]
    matched = len([r for r in rows if r["matches"]])
    n = len(data["findings"])
    return (f"{len(rows)} {'exposure' if len(rows) == 1 else 'exposures'} read from the deployment files: " + ", ".join(parts)
            + f". {matched} reach at least one handler in the code. {n} open deployment {'finding' if n == 1 else 'findings'}.")


def _legend(ctx: Any) -> str:
    ex = ctx.style["exposure"]
    items = "".join(
        f'<li><span class="exchip" style="color:{info["colour"]};border-color:{info["colour"]}">{esc(info["label"])}</span> {esc(plain.SCOPE_MEANS[k])}</li>'
        for k, info in ex["scope"].items())
    edge = ex["edge"]
    items += (f'<li><span class="exchip" style="color:{edge["checked"]["colour"]};border-color:{edge["checked"]["colour"]}">{esc(edge["checked"]["label"])}</span> '
              'a sign-in or permission check in the proxy or gateway in front of this way in, read from the file and named with where it applies.</li>'
              f'<li><span class="exchip" style="color:{edge["none"]["colour"]};border-color:{edge["none"]["colour"]}">Check read, not credited</span> '
              'a check was read but is not counted for this way in: it skips the path, its path scope is not shown, or it covers only some of the handlers. The words say which.</li>'
              f'<li><span class="exchip" style="color:{edge["none"]["colour"]};border-color:{edge["none"]["colour"]}">{esc(edge["none"]["label"])}</span> '
              'no check was found in the files read; one may exist outside the repo.</li>'
              f'<li><span class="exleg" style="border-left-color:{ex["attention"]}">Blue edge</span> a row that needs a look but has no finding: partly read, unmatched or in doubt. '
              'A row with an open finding takes that finding&#39;s severity colour and word instead.</li>')
    return ('<details class="exleg-box lvl-w"><summary>How to read the map</summary>'
            '<p>Each row runs left to right: who it is published to, the way in and any check in front of it, the service that runs it, and the code that answers it. '
            'Press a row to open the configuration line and the code line, each a link.</p>'
            f'<ul class="legend">{items}</ul></details>')


NOT_SAID = ("This map shows what the deployment files read here publish, and the code that answers each one. It does not show firewalls, security groups, "
            "DNS or anything set outside the repo, so a route that is not listed is not published by the files read; that does not make it closed. "
            "The files were read, never run or rendered. Where a template could not be read, the row says so and its findings are capped at not settled.")


def section(ctx: Any) -> str:
    """The Exposure map section. Always on the page, so a repo with no deployment files says so instead of staying silent."""
    data = ctx.exposure
    cov = data["coverage"]
    head = '<section id="exposure"><h2>Exposure map</h2>'
    if not data["assessed"]:
        return (head + f'<p class="warnline">{esc(cov["line"][0].upper() + cov["line"][1:])}. This is not a clean result: no deployment finding can be made, '
                'and a route that no file publishes is simply not covered here.</p></section>')
    findings = {f["id"]: f for f in ctx.model.get("findings", [])}
    out = [head, f'<p class="lede">{esc(_counts(data))}</p>', f'<p class="muted">{esc(cov["line"])}</p>']
    if data["assume"]:
        out.append('<p class="muted">Outside controls named in the config as assumed (findings they touch stay not settled): '
                   + ", ".join(f"<code>{esc(a)}</code>" for a in data["assume"]) + ".</p>")
    out.append(_legend(ctx))
    by_env: dict[str, list[dict[str, Any]]] = {}
    for r in data["rows"]:
        by_env.setdefault(r["env"], []).append(r)
    for env in sorted(by_env, key=lambda e: ENV_ORDER.index(e) if e in ENV_ORDER else len(ENV_ORDER)):
        rows = by_env[env]
        loud = any(not r["clean"] for r in rows)
        bases = sorted({r["env_basis"] for r in rows})
        title = plain.ENV_PLAIN.get(env, env)
        out.append(f'<div class="exenv {"lvl-w" if loud else "lvl-f"}"><h3>{esc(title[0].upper() + title[1:])} ({len(rows)})</h3>'
                   f'<p class="muted" data-basis="1">Named by: {esc("; ".join(bases))}.</p>'
                   '<div class="excols" aria-hidden="true"><span>Published to</span><span>Way in, and the check in front</span><span>Service</span><span>Code that answers</span></div>')
        hidden = len([r for r in rows if r["clean"]])
        if hidden and loud:
            out.append(f'<p class="muted lvl-w exhidden">{hidden} clean {"row" if hidden == 1 else "rows"} hidden here, shown in Full.</p>')
        for r in rows:
            out.append(_row(r, ctx, findings, "lvl-w" if not r["clean"] else "lvl-f"))
        out.append("</div>")
    sets = [s for s in data["settings"]]
    if sets:
        trs = "".join(
            f'<tr class="{"lvl-w" if s["findings"] else "lvl-f"}"><td id="{esc(s["anchor"])}"><code>{esc(s["key"])}</code></td><td>{esc(s["kind"])}</td><td>{esc(s["value_class"])}</td>'
            f'<td>{esc(plain.ENV_PLAIN.get(s["env"], s["env"]))} (<span data-basis="1">{esc(s["env_basis"])}</span>)</td>'
            f'<td>{(ctx.links(s["reads"][0]["evidence"], 1) if s["reads"] else "the code is not shown to read it")}</td>'
            f'<td>{ctx.links(s["evidence"], 2)}</td>'
            f'<td>{" ".join(f"<a href=#{esc(fid)}>{esc(fid)}</a>" for fid in s["findings"]) or "no open finding"}</td></tr>' for s in sets)
        out.append(f'<div class="{"lvl-w" if any(s["findings"] for s in sets) else "lvl-f"}"><h3>Settings that change how open it is</h3><table><caption class="sr">Deployment settings, where the code reads them, and findings</caption>'
                   '<thead><tr><th>Setting</th><th>Kind</th><th>Value</th><th>Environment</th><th>Read by the code at</th><th>Set at</th><th>Findings</th></tr></thead>'
                   f"<tbody>{trs}</tbody></table></div>")
    if data["unreached"]:
        out.append('<div class="lvl-f"><h3>Routes no file read publishes</h3><p class="muted">Not published by the files read. This is a coverage note, not a finding.</p><ul>'
                   + "".join(f'<li><code>{esc(u["route"])}</code> {ctx.links(u["evidence"], 1)}</li>' for u in data["unreached"]) + "</ul></div>")
    out.append('<div class="lvl-f exfull"><h3>Every exposure, as a list</h3>'
               '<p class="muted">The same rows without the drawing: each with its configuration line and its code lines linked.</p>'
               + _linked_list(data["rows"], ctx) + "</div>")
    out.append(f'<p class="muted exnot">{esc(NOT_SAID)}</p></section>')
    return "".join(out)


def overview_card(ctx: Any) -> str:
    """The Overview's card: what the deployment files gave, as a count and a word, never silent when nothing was read."""
    data = ctx.exposure
    if not data["assessed"]:
        return ('<a class="card" href="#exposure"><div class="big">0</div><div>exposures read</div>'
                '<div class="muted">deployment not assessed (not a clean result)</div></a>')
    pub = len([r for r in data["rows"] if r["scope"] == "public"])
    return (f'<a class="card" href="#exposure"><div class="big">{pub}/{len(data["rows"])}</div><div>exposures public-facing</div>'
            f'<div class="muted">{len(data["findings"])} open deployment finding(s)</div></a>')


def finding_where(f: dict[str, Any], ctx: Any) -> str:
    """The evidence of a deployment finding, in two lists: the configuration lines and the code lines, each linked."""
    cfg = [e for e in f.get("evidence", []) if e.get("side") == "config"]
    code = [e for e in f.get("evidence", []) if e.get("side") != "config"]
    rows = ctx.exposure["by_finding"].get(f["id"], []) if getattr(ctx, "exposure", None) else []
    anchors = {r["id"]: r["anchor"] for r in ctx.exposure["rows"]} if rows else {}
    links = [f'<a href="#{esc(anchors[i])}">{esc(i)}</a>' for i in rows if i in anchors]
    links += [f'<a href="#{esc(x["anchor"])}">{esc(x["label"])}</a>' for x in (getattr(ctx, "exposure", None) or {}).get("setting_links", {}).get(f["id"], [])]
    on_map = (' <span class="muted">On the map:</span> ' + " ".join(links)) if links else ""
    return (f'<dt>In the deployment file</dt><dd class="evs">{ctx.links(cfg, 6)}{on_map}</dd>'
            f'<dt>In the code</dt><dd class="evs">{ctx.links(code, 6)}</dd>')


def wording_problems(page: str) -> list[str]:
    """Words the report may not say by themselves, found in the visible text of the exposure map and the deployment
    cards. A hit inside an element marked `data-basis` (the rule that decided it) is allowed. [] when clean."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    text = re.sub(r"<[^>]*\bdata-basis=[^>]*>.*?</(p|span|td)>", " ", text, flags=re.S)
    text = re.sub(r"<code>.*?</code>", " ", text, flags=re.S)  # a quoted file line is the file's words, not the report's
    chunks = re.findall(r'<section id="exposure".*?</section>', text, flags=re.S)
    chunks += re.findall(r'<article class="finding[^"]*"[^>]*data-category="deployment".*?</article>', text, flags=re.S)
    problems = []
    for chunk in chunks:
        visible = html.unescape(re.sub(r"<[^>]*>", " ", chunk))
        for name, rx in FORBIDDEN:
            for m in rx.finditer(visible):
                problems.append(f"{name}: …{' '.join(visible[max(0, m.start() - 50):m.end() + 50].split())}…")
    return problems


CSS = """
.exenv{margin:12px 0}.exenv h3{margin:10px 0 2px}
.excols,.exsum{display:grid;grid-template-columns:minmax(120px,.9fr) minmax(170px,1.3fr) minmax(130px,1fr) minmax(180px,1.5fr);gap:6px 28px;align-items:start}
.excols{padding:2px 10px 2px 15px;font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
details.exrow{background:EXGROUND;color:EXTEXT;border:1px solid EXLINE;border-left:6px solid EXLINE;border-radius:0 8px 8px 0;margin:6px 0;padding:0}
details.exrow>summary{cursor:pointer;padding:8px 10px;list-style:none;font-size:14px}details.exrow>summary::-webkit-details-marker{display:none}
details.exrow[open]>summary{border-bottom:1px solid EXLINE}
.exc{position:relative;display:flex;flex-direction:column;gap:3px;min-width:0;overflow-wrap:anywhere}
.exc+.exc::before{content:"\\2192";position:absolute;left:-22px;top:2px;color:EXLINE;font-weight:700}
.exh{display:block}.exsub{display:block;font-size:12px;color:#4F5358}.exnone{display:block;font-weight:600;color:#4F5358}
.exchip{align-self:flex-start;display:inline-block;border:2px solid;border-radius:12px;padding:0 9px;font-size:12.5px;font-weight:600;background:#fff;line-height:1.55}
.exflags{grid-column:1/-1;font-size:12.5px;color:EXTEXT;margin-top:2px}
.exbody{padding:6px 14px 10px;font-size:14px}.exbody p{margin:6px 0}.exbody .muted{color:#4F5358}.exlinks{margin:2px 0 6px 20px;padding:0}
.exbody a,.exbody code,.exbody dt,.exbody dd{color:EXTEXT}.exraw p{margin:8px 0 2px;font-size:13px}.exraw dl{margin:0}.exraw dt{font-weight:600;margin-top:4px}.exraw dd{margin:0 0 0 12px}
.exleg-box{margin:8px 0}.exleg-box summary{cursor:pointer;font-weight:600}.exleg{border-left:6px solid;padding-left:6px}
ol.exlist{font-size:13.5px;padding-left:24px}ol.exlist li{margin:5px 0}.exnot{max-width:80ch}
@media (max-width:760px){.excols{display:none}.exsum{grid-template-columns:1fr;gap:6px}.exc+.exc::before{content:"\\2193";left:0;top:-14px}.exc+.exc{margin-top:10px}}
@media print{details.exrow{break-inside:avoid}.excols{display:grid}main .exfull{display:block!important}}
"""
