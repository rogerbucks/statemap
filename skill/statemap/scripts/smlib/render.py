"""Stage 7: render the bundle's HTML report from the source model and the style sidecar.

Self-contained (no CDN, no JavaScript), three altitudes switched with CSS only,
every item linked back to its evidence. A machine too big to draw ships as its
labelled transition list with a warning on stderr, never silently dropped.
"""

from __future__ import annotations

import html
import re
import shutil
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

from . import delta
from .checks import statuses
from .util import SEVERITY_ORDER, STYLE_FILE, bundle_paths, now_iso, read_json, sev_rank, warn

SEVERITIES = SEVERITY_ORDER
OPEN = set(statuses("shown"))  # the lifecycle table in checks.py decides what is still on show
DONE = set(statuses("done"))
FALLBACK = "#5F5E5A"  # for a status or key a bundle's older style sidecar does not know; white text on it passes 4.5:1


def status_style(style: dict[str, Any], status: str) -> dict[str, str]:
    """A status's colour and label; an unknown status is shown plainly, never a crash."""
    return style["status"].get(status) or {"colour": FALLBACK, "label": status.replace("_", " ").capitalize()}


def sev_label(style: dict[str, Any], sev: str) -> str:
    return style["severity"].get(sev, {}).get("label", sev)


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def md(text: str) -> str:
    """Escape, then turn `code` spans into <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


def slug(text: str) -> str:
    return "m-" + re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()


class Ctx:
    def __init__(self, model: dict[str, Any], style: dict[str, Any], link_template: str):
        self.model = model
        self.style = style
        self.repo = Path(model["repo"])
        self.link_template = link_template
        self.by_machine: dict[str, list[dict]] = defaultdict(list)
        self.state_flags: dict[tuple[str, str], str] = {}
        self.edge_flags: dict[tuple[str, str], str] = {}
        for f in model.get("findings", []):
            if f.get("machine"):
                self.by_machine[f["machine"]].append(f)
            if f.get("status") not in OPEN or not f.get("machine"):
                continue
            subj = f.get("subject", "")
            parts = {subj, *re.split(r"[|,]", subj)}
            if ":" in subj:
                parts.update(subj.split(":", 1))
            for part in parts:
                key = (f["machine"], part)
                if key not in self.state_flags or sev_rank(f["severity"]) < sev_rank(self.state_flags[key]):
                    self.state_flags[key] = f["severity"]
                if key not in self.edge_flags or sev_rank(f["severity"]) < sev_rank(self.edge_flags[key]):
                    self.edge_flags[key] = f["severity"]

    def link(self, ev: dict[str, Any]) -> str:
        abs_path = (self.repo / ev["file"]).as_posix()
        url = self.link_template.replace("{abs}", abs_path).replace("{path}", ev["file"]).replace("{line}", str(ev["line"]))
        return f'<a class="ev" href="{esc(url)}">{esc(ev["file"])}:{ev["line"]}</a>'

    def links(self, evs: list[dict[str, Any]], limit: int = 4) -> str:
        if not evs:
            return '<span class="muted">no evidence line</span>'
        shown = " ".join(self.link(e) for e in evs[:limit])
        more = f' <span class="muted">+{len(evs) - limit} more</span>' if len(evs) > limit else ""
        return shown + more

    def sev_colour(self, sev: str) -> str:
        return self.style["severity"].get(sev, {}).get("colour", FALLBACK)


# ---------- diagram ----------

def layout_svg(m: dict[str, Any], ctx: Ctx) -> str | None:
    d = ctx.style["diagram"]
    states = m["states"]
    if not states:
        return None
    if len(states) > d["max_states"]:
        warn(f"{m['id']}: {len(states)} states is too many to draw; the report shows its transition list instead")
        return None
    ids = [s["id"] for s in states]
    adj: dict[str, list[str]] = defaultdict(list)
    for t in m["transitions"]:
        if t["from"] != "*":
            adj[t["from"]].append(t["to"])
    start = [i for i in m.get("initial", []) if i in ids] or [s["id"] for s in states if s["kind"] == "initial"]
    rank: dict[str, int] = {}
    queue = deque()
    for s in start:
        rank[s] = 0
        queue.append(s)
    while queue:
        cur = queue.popleft()
        for nxt in adj[cur]:
            if nxt in ids and nxt not in rank:
                rank[nxt] = rank[cur] + 1
                queue.append(nxt)
    unreached_rank = (max(rank.values()) + 1) if rank else 0
    for s in ids:
        rank.setdefault(s, unreached_rank)
    columns: dict[int, list[str]] = defaultdict(list)
    for s in ids:
        columns[rank[s]].append(s)
    h, cw = d["node_height"], d["char_width"]
    labels = {s["id"]: s.get("label") or s["id"] for s in states}
    width_of = {s: max(70, int(len(labels[s]) * cw) + 24) for s in ids}
    pos: dict[str, tuple[float, float, float]] = {}
    x = 30.0
    max_rows = 0
    for r in sorted(columns):
        col = columns[r]
        colw = max(width_of[s] for s in col)
        for i, s in enumerate(col):
            pos[s] = (x + (colw - width_of[s]) / 2, 30 + i * (h + d["row_gap"]), width_of[s])
        max_rows = max(max_rows, len(col))
        x += colw + d["rank_gap"]
    total_w = int(x - d["rank_gap"] + 40)
    total_h = int(30 + max_rows * (h + d["row_gap"]) + 50)
    star = [t for t in m["transitions"] if t["from"] == "*"]

    sid = slug(m["id"])
    flagged = [f"{x[1]} ({sev})" for x, sev in ctx.state_flags.items() if x[0] == m["id"] and x[1] in ids] + \
              [f"transition {x[1]} ({sev})" for x, sev in ctx.edge_flags.items()
               if x[0] == m["id"] and x[1] in {t["id"] for t in m["transitions"]}]
    desc = (f'{len(states)} states and {len(m["transitions"])} transitions, drawn left to right from the initial state. '
            + (("Open findings at: " + ", ".join(flagged) + ". ") if flagged else "No open findings on it. ")
            + "The transition table below the drawing gives the same information as text.")
    parts = [f'<svg class="sm" viewBox="0 0 {total_w} {total_h}" width="{total_w}" height="{total_h}" role="img" '
             f'aria-labelledby="{sid}-t {sid}-d"><title id="{sid}-t">State diagram of {esc(m["id"])}</title>'
             f'<desc id="{sid}-d">{esc(desc)}</desc>'
             f'<defs><marker id="ah-{sid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
             '<path d="M1 1L9 5L1 9" fill="none" stroke="context-stroke" stroke-width="1.5"/></marker></defs>']
    label_edges = len(m["transitions"]) <= d["label_edges_up_to"]
    edges = ctx.style["edges"]
    pair_count: dict[tuple[str, str], int] = defaultdict(int)
    for t in m["transitions"]:
        if t["from"] == "*" or t["from"] not in pos or t["to"] not in pos:
            continue
        k = pair_count[(t["from"], t["to"])]
        pair_count[(t["from"], t["to"])] += 1
        bend = (k + 1) // 2 * 16 * (1 if k % 2 else -1)  # spread parallel edges apart
        ax, ay, aw = pos[t["from"]]
        bx, by, bw = pos[t["to"]]
        sev = ctx.edge_flags.get((m["id"], t["id"]))
        colour = ctx.sev_colour(sev) if sev else (edges["entry"] if t.get("entry") else edges["default"])
        dash = f' stroke-dasharray="{edges["inferred_dash"]}"' if t.get("sources") == ["inferred"] else ""
        width = 2 if sev else 1.2
        if t["from"] == t["to"]:
            path = f"M{ax + aw - 14} {ay} C{ax + aw + 10} {ay - 26} {ax + aw + 26} {ay + 6} {ax + aw} {ay + h / 2}"
            lx, ly = ax + aw + 14, ay - 10
        elif rank[t["to"]] > rank[t["from"]]:
            x1, y1, x2, y2 = ax + aw, ay + h / 2, bx, by + h / 2
            mx = (x1 + x2) / 2
            path = f"M{x1} {y1} C{mx} {y1 + bend} {mx} {y2 + bend} {x2 - 2} {y2}"
            lx, ly = mx, (y1 + y2) / 2 - 5 + bend
        else:
            x1, y1, x2, y2 = ax + aw / 2, ay + h, bx + bw / 2, by + h
            drop = max(y1, y2) + 30 + abs(x1 - x2) * 0.08 + abs(bend)
            path = f"M{x1} {y1} C{x1} {drop} {x2} {drop} {x2} {y2 + 2}"
            lx, ly = (x1 + x2) / 2, drop - 4
        tip = f"{t['from']} → {t['to']} on {t.get('channel', 'internal')}:{t['event']}" + (f" [{t['guard']}]" if t.get("guard") else "")
        parts.append(f'<g class="edge"><title>{esc(tip)}</title><path d="{path}" fill="none" stroke="{colour}" '
                     f'stroke-width="{width}"{dash} marker-end="url(#ah-{sid})"/>')
        if label_edges:
            short = re.split(r"[./ ]", t["event"].strip())[-1] or t["event"]
            parts.append(f'<text x="{lx:.0f}" y="{ly:.0f}" class="el">{esc(short[:18])}</text>')
        if sev:  # a shape and a word as well as the colour
            parts.append(f'<text x="{lx:.0f}" y="{ly + 13:.0f}" class="fl" fill="{colour}">▲ {esc(sev)}</text>')
        parts.append("</g>")
    kinds = ctx.style["state_kinds"]
    initial = set(start)
    for s in states:
        x0, y0, w = pos[s["id"]]
        k = kinds.get(s["kind"], kinds["normal"])
        sev = ctx.state_flags.get((m["id"], s["id"]))
        stroke = ctx.sev_colour(sev) if sev else k["stroke"]
        sw = 2.5 if sev else 1
        tip = f"{s['id']} ({s['kind']})" + (f" · trust {s['trust']}" if s.get("trust") else "") + \
              (f" · requires {s['requires']}" if s.get("requires") else "") + (f" · finding: {sev}" if sev else "")
        parts.append(f'<g class="node"><title>{esc(tip)}</title>'
                     f'<rect x="{x0:.0f}" y="{y0:.0f}" width="{w}" height="{h}" rx="6" fill="{k["fill"]}" stroke="{stroke}" stroke-width="{sw}"/>'
                     f'<text x="{x0 + w / 2:.0f}" y="{y0 + h / 2 + 4:.0f}" text-anchor="middle" fill="{k["text"]}" class="nl">{esc(labels[s["id"]])}</text>')
        if sev:
            parts.append(f'<text x="{x0 + w:.0f}" y="{y0 - 4:.0f}" class="fl" text-anchor="end" fill="{ctx.sev_colour(sev)}">▲ {esc(sev)}</text>')
        if s["id"] in initial:
            parts.append(f'<circle cx="{x0 - 9:.0f}" cy="{y0 + h / 2:.0f}" r="4" fill="{kinds["initial"]["stroke"]}"/>')
        parts.append("</g>")
    parts.append("</svg>")
    svg = "".join(parts)
    if star:
        notes = "".join(f"<li>From any state on <code>{esc(t['event'])}</code> → <code>{esc(t['to'])}</code></li>" for t in star)
        svg += f'<ul class="star">{notes}</ul>'
    return svg


# ---------- sections ----------

def finding_card(f: dict[str, Any], ctx: Ctx) -> str:
    status = f.get("status", "candidate")
    st = status_style(ctx.style, status)
    done = " done" if status in DONE else ""
    mlink = f' · <a href="#{slug(f["machine"])}">machine {esc(f["machine"])}</a>' if f.get("machine") else ""
    bits = [
        f'<article class="finding sev-{f["severity"]}{done}" id="{esc(f["id"])}">',
        f'<div class="fh"><span class="pill" style="background:{ctx.sev_colour(f["severity"])}">{esc(sev_label(ctx.style, f["severity"]))}</span> '
        f'<span class="pill" style="background:{st["colour"]}">{esc(st["label"])}</span> '
        f'<code>{esc(f["check"])}</code> · <span class="muted">{esc(f["id"])}</span>{mlink}</div>',
        f'<p>{md(f["message"])}</p>',
    ]
    if f.get("path"):
        bits.append('<p class="muted">Path: ' + " → ".join(f"<code>{esc(p)}</code>" for p in f["path"]) + "</p>")
    if f.get("suggestion"):
        bits.append(f'<p class="sugg">Fix: {md(f["suggestion"])}</p>')
    if f.get("verdict_reason"):
        bits.append(f'<p class="verdict">Verifier: {md(f["verdict_reason"])}</p>')
    bits.append(f'<p class="evs">{ctx.links(f.get("evidence", []))}</p></article>')
    return "".join(bits)


def delta_section(ctx: Ctx, out: Path) -> str:
    """Since the last scan: from the two newest snapshots, so it reads the same however often the page is rendered."""
    d = delta.current_diff(out)
    sc = ctx.model.get("scope")
    scope = ""
    if sc:
        scope = (f'<p class="warnline">Scoped review: only files changed since <code>{esc(sc["since"])}</code> ({esc(sc["commit"])}) '
                 f'were re-read ({sc["files"]} file(s) plus untracked). The rest comes from earlier scans, so a finding missing '
                 'here is not a clean bill of health.</p>')
    if d is None:
        return scope and f'<section id="delta"><h2>Since the last scan</h2>{scope}</section>'
    if d.get("first"):
        return (f'<section id="delta"><h2>Since the last scan</h2>{scope}<p class="muted">First recorded scan '
                f'({esc(d["to"])}): nothing to compare with yet. Run <code>statemap finish</code> again after the next change.</p></section>')
    style = ctx.style["delta"]
    fl = d["findings"]
    keys = ("new", "reopened", "severity_changed", "resolved", "rechecked", "still_open")
    cards = "".join(
        f'<div class="card" style="border-top:4px solid {style[k]["colour"]};border-radius:0 0 10px 10px">'
        f'<div class="big">{len(fl[k])}</div><div>{esc(style[k]["label"])}</div></div>' for k in keys)
    g, f = d["gaps"], d["files"]
    cards += (f'<div class="card"><div class="big">{len(f["extracted"])}/{len(f["extracted"]) + f["reused"]}</div>'
              f'<div>files re-extracted</div><div class="muted">{f["reused"]} reused</div></div>'
              f'<div class="card"><div class="big">{len(g["opened"])}/{len(g["closed"])}</div><div>gaps opened / closed</div></div>')

    def rows(items: list[dict[str, Any]], kind: str) -> str:
        if not items:
            return ""
        lis = "".join(
            f'<li><span class="pill" style="background:{ctx.sev_colour(r["severity"]) if r.get("severity") in ctx.style["severity"] else FALLBACK}">'
            f'{esc(r.get("severity", ""))}</span> <code>{esc(r.get("check", ""))}</code> {md(r.get("title", ""))} '
            f'<span class="muted">{esc(r["id"])}'
            + (f' · was {esc(r["was"])}' if r.get("was") else "") + (f' · {md(r["reason"])}' if r.get("reason") else "")
            + "</span></li>" for r in items[:15])
        more = f'<li class="muted">and {len(items) - 15} more</li>' if len(items) > 15 else ""
        return (f'<h3 class="kind" style="border-left-color:{style[kind]["colour"]}">{esc(style[kind]["label"])} ({len(items)})</h3><ul>{lis}{more}</ul>')

    lists = "".join(rows(fl[k], k) for k in keys if k != "still_open")
    mission = ""
    if d["mission"]:
        mission = ("<h3>Mission capabilities that changed</h3><ul>" + "".join(
            f'<li><code>{esc(r["id"])}</code> {md(r.get("title", ""))}: {esc(r["was"])} → <strong>{esc(r["now"])}</strong></li>'
            for r in d["mission"]) + "</ul>")
    gaps = ""
    if g["opened"] or g["closed"]:
        gaps = "<h3>Gaps</h3><ul>" + "".join(f'<li>opened <code>{esc(r["id"])}</code> {md(r.get("title", ""))}</li>' for r in g["opened"]) \
            + "".join(f'<li>closed ({esc(r["now"])}) <code>{esc(r["id"])}</code> {md(r.get("title", ""))}</li>' for r in g["closed"]) + "</ul>"
    commit = ""
    if d.get("from_commit") or d.get("to_commit"):
        commit = f' · commit {esc((d["from_commit"] or "none")[:10])} → {esc((d["to_commit"] or "none")[:10])}'
    legend = " ".join(f'<span class="pill" style="background:{style[k]["colour"]}">{esc(style[k]["label"])}</span>' for k in keys)
    return (f'<section id="delta"><h2>Since the last scan</h2>{scope}'
            f'<p class="muted">{esc(d["from"])} → {esc(d["to"])}{commit} · cost: {esc(delta.cost_line(d))}</p>'
            f'<div class="cards">{cards}</div>{lists}{mission}{gaps}<p class="legend">{legend}</p></section>')


def overview(ctx: Ctx) -> str:
    model, style = ctx.model, ctx.style
    findings = model.get("findings", [])
    cov = model.get("coverage", {})
    files, frags = cov.get("files", 0), cov.get("fragments", 0)
    pct = int(100 * frags / files) if files else 0
    layers = Counter(m["layer"] for m in model["machines"])
    cards = [
        f'<div class="card"><div class="big">{frags}/{files}</div><div>files modelled</div>'
        f'<div class="bar"><span style="width:{pct}%"></span></div></div>',
        f'<div class="card"><div class="big">{len(model["machines"])}</div><div>machines</div>'
        f'<div class="muted">{sum(len(m["states"]) for m in model["machines"])} states · '
        f'{sum(len(m["transitions"]) for m in model["machines"])} transitions</div></div>',
    ]
    for layer, info in style["layers"].items():
        cards.append(f'<div class="card" style="border-top:4px solid {info["colour"]};border-radius:0 0 10px 10px">'
                     f'<div class="big">{layers.get(layer, 0)}</div><div>{esc(info["label"])} machines</div></div>')
    open_f = [f for f in findings if f.get("status", "candidate") in OPEN]
    cat_cards = []
    for cat, label in style["categories"].items():
        mine = [f for f in open_f if f["category"] == cat]
        sev = Counter(f["severity"] for f in mine)
        segs = "".join(f'<span style="width:{100 * sev[s] / len(mine):.1f}%;background:{ctx.sev_colour(s)}" title="{sev[s]} {s}"></span>'
                       for s in SEVERITIES if sev[s]) if mine else ""
        words = ", ".join(f"{sev[s]} {s}" for s in SEVERITIES if sev[s]) or "none open"
        cat_cards.append(f'<a class="card" href="#cat-{cat}"><div class="big">{len(mine)}</div><div>{esc(label)}'
                         f'<span class="sr"> open findings</span></div><div class="sevbar" aria-hidden="true">{segs}</div>'
                         f'<div class="muted">{esc(words)}</div></a>')
    status = Counter(f.get("status", "candidate") for f in findings)
    status_line = " ".join(f'<span class="pill" style="background:{status_style(style, s)["colour"]}">{status[s]} {esc(status_style(style, s)["label"].lower())}</span>'
                           for s in [*style["status"], *sorted(set(status) - set(style["status"]))] if status[s])
    sev_legend = " ".join(f'<span class="pill" style="background:{v["colour"]}">{esc(v["label"])}</span>' for v in style["severity"].values())
    problems = model.get("problems", [])
    prob = f'<p class="warnline">{len(problems)} build problem(s): see Full view.</p>' if problems else ""
    return (f'<section id="overview"><h2>Overview</h2><div class="cards">{"".join(cards)}</div>'
            f'<h3>Open findings by kind</h3><div class="cards">{"".join(cat_cards)}</div>'
            f'<p>{status_line or "No findings."}</p><p class="legend">Severity: {sev_legend}</p>{prob}</section>')


def mission_section(ctx: Ctx) -> str:
    """Traceability: each capability and invariant, its status, why, and the findings on its path.
    The summary shows at every altitude; the mission's full statement at Full."""
    model, style = ctx.model, ctx.style
    ms, rows = model.get("mission"), model.get("mission_status", [])
    if not ms:
        return ('<section id="mission"><h2>Mission</h2><p class="muted">No mission accepted, so the review checks '
                'the code against itself only. <code>statemap mission derive</code> drafts one from the code.</p></section>')
    colours = style["mission_status"]
    counts = Counter(r["status"] for r in rows)
    cards = "".join(f'<div class="card" style="border-top:4px solid {colours[k]["colour"]};border-radius:0 0 10px 10px">'
                    f'<div class="big">{counts[k]}</div><div>{esc(colours[k]["label"])}</div></div>'
                    for k in colours if counts[k])
    by_id = {f["id"]: f for f in model.get("findings", [])}
    trs = []
    for r in rows:
        c = colours.get(r["status"], {"label": r["status"], "colour": FALLBACK})
        tag = r.get("priority") or r.get("severity", "")
        fl = [f'<a href="#{esc(i)}">finding {esc(i)}</a>' + (f' ({esc(by_id[i]["status"])})' if i in by_id else "")
              for i in r.get("findings_on_path", [])]
        own = [f["id"] for f in model.get("findings", []) if f["category"] == "mission"
               and f.get("subject", "").split(":")[1:2] == [r["id"]] and f.get("status") in OPEN]
        fl += [f'<a href="#{esc(i)}">finding {esc(i)}</a>' for i in own]
        why = "".join(f"<li>{md(x)}</li>" for x in r.get("reasons", []))
        path = " → ".join(f"<code>{esc(p)}</code>" for p in r.get("path", []))
        trs.append(f'<tr><td>{esc(r["kind"])}</td><td><strong>{esc(r["id"])}</strong><br>{esc(r["text"])}</td><td>{esc(tag)}</td>'
                   f'<td><span class="pill" style="background:{c["colour"]}">{esc(c["label"])}</span></td>'
                   f'<td>{"<ul>" + why + "</ul>" if why else ""}{"<p class=muted>Path: " + path + "</p>" if path else ""}</td>'
                   f'<td>{", ".join(fl)}</td></tr>')
    table = ('<table><caption class="sr">Mission capabilities and invariants, their status and the findings on their paths</caption>'
             '<thead><tr><th>Kind</th><th>What</th><th>Priority</th><th>Status</th><th>Why</th><th>Findings</th></tr></thead>'
             f'<tbody>{"".join(trs)}</tbody></table>')
    src = {"stated": "stated by a person", "derived": "derived from the code and accepted", "mixed": "derived, edited and accepted"}
    head = (f'<p><strong>Outcome:</strong> {esc(ms["outcome"]["text"])}<br><strong>Intent:</strong> {esc(ms["intent"]["text"])}</p>'
            f'<p class="muted">Mission {esc(src.get(ms.get("source", "stated"), ""))}. Met means a path in the model reaches it '
            'with the privilege it should need and its evidence of done exists; it does not prove the code is right.</p>')
    detail = []
    for key, label in (("decision_order", "Decision order (first wins)"), ("actors", "Actors"), ("limitations", "Limitations"),
                       ("non_goals", "Not goals"), ("context", "External systems"), ("questions", "Open questions")):
        items = ms.get(key, [])
        if not items:
            continue
        tag = "ol" if key == "decision_order" else "ul"
        li = "".join(f"<li>{esc(x)}</li>" if isinstance(x, str) else
                     f"<li><strong>{esc(x['id'])}</strong>: {esc(x['text'])}"
                     + (f' <span class="muted">({esc(x["privilege"])})</span>' if x.get("privilege") else "")
                     + (f' <span class="muted">confidence {esc(x["confidence"])}</span>' if x.get("confidence") else "") + "</li>"
                     for x in items)
        detail.append(f"<h3>{esc(label)}</h3><{tag}>{li}</{tag}>")
    exp = ms.get("experience") or {}
    exp_li = []
    for key, label in (("audience", "Audience"), ("qualities", "Should feel"), ("signature_moments", "Signature moments"),
                       ("delight", "Should delight"), ("anti_goals", "Must never feel"), ("accessibility", "Accessibility")):
        for x in exp.get(key, []):
            bound = (" <span class=\"muted\">carried by " + ", ".join(f"<code>{esc(b)}</code>" for b in x["binds"])
                     + "</span>") if x.get("binds") else ""
            exp_li.append(f"<li><strong>{esc(label)}</strong> · {esc(x['id'])}: {esc(x['text'])}{bound}</li>")
    experience = (f'<div class="lvl-w"><h3>Experience: how it should feel</h3><ul>{"".join(exp_li)}</ul></div>'
                  if exp_li else "")
    return (f'<section id="mission"><h2>Mission</h2>{head}<div class="cards">{cards}</div>{table}{experience}'
            f'<div class="lvl-f">{"".join(detail)}</div></section>')


def opportunities_section(ctx: Ctx) -> str:
    """The diverge lane: ideas, shown apart from the findings and never counted with them.
    Counts at every altitude; the cards at Working; stale and promoted ones at Full only."""
    model, style = ctx.model, ctx.style
    opps = model.get("opportunities", [])
    st = style["opportunity"]
    head = ('<section id="opportunities" class="opps"><h2>Opportunities <span class="muted">· ideas, not defects</span></h2>'
            '<p class="muted">The diverge lane: bold improvements from the model, the mission and the confirmed findings. '
            'None of these is in tasks.md or a fix brief. A person promotes one with '
            '<code>statemap opportunity promote &lt;id&gt;</code> to make it a candidate finding.</p>')
    if not opps:
        return (head + '<p class="muted">No opportunities pass has run. <code>statemap brief opportunities '
                '&lt;component&gt;</code> writes the brief (optional; strongest tier).</p></section>')
    promoted = {o["id"] for o in model.get("opportunities_promoted", [])}
    kinds = Counter(o["kind"] for o in opps)
    cards = "".join(f'<div class="card opp-card"><div class="big">{n}</div><div>{esc(k)}</div></div>' for k, n in kinds.most_common())
    risk_legend = " ".join(f'<span class="pill" style="background:{v["colour"]}">{esc(v["label"])}</span>' for v in st["risk"].values())
    items = []
    order = {"small": 0, "medium": 1, "large": 2}
    for o in sorted(opps, key=lambda o: (o.get("stale", False), order.get(o["effort"], 3), o["id"])):
        r = st["risk"].get(o["risk"], {"colour": FALLBACK, "label": o["risk"]})
        hidden = " lvl-f" if o.get("stale") or o["id"] in promoted else ""
        tag = (' <span class="pill ghost">promoted</span>' if o["id"] in promoted else "") + \
              (' <span class="pill ghost">stale</span>' if o.get("stale") else "")
        extra = []
        if o.get("inspired_by"):
            extra.append(f"<li>Borrowed from: {md(o['inspired_by'])}</li>")
        if o.get("serves"):
            extra.append("<li>Serves: " + ", ".join(f"<code>{esc(x)}</code>" for x in o["serves"]) + "</li>")
        if o.get("builds_on"):
            extra.append("<li>Grows from: " + ", ".join(f'<a href="#{esc(x)}">idea or finding {esc(x)}</a>' for x in o["builds_on"]) + "</li>")
        if o.get("model_refs"):
            extra.append("<li>Changes: " + ", ".join(f"<code>{esc(x)}</code>" for x in o["model_refs"]) + "</li>")
        if o.get("risk_note"):
            extra.append(f"<li>Risk: {md(o['risk_note'])}</li>")
        evs = [e for e in o["evidence"] if e.get("line")]
        no_line = [e for e in o["evidence"] if not e.get("line")]
        where = ctx.links(evs) + "".join(f' <code>{esc(e["file"])}</code>' for e in no_line)
        items.append(
            f'<article class="opp lvl-w{hidden}" id="{esc(o["id"])}"><div class="fh">'
            f'<span class="pill" style="background:{st["accent"]}">{esc(o["kind"])}</span> '
            f'<span class="pill" style="background:{r["colour"]}">{esc(r["label"])}</span> '
            f'<span class="pill ghost">{esc(st["effort"].get(o["effort"], o["effort"]))}</span>{tag} '
            f'<span class="muted">{esc(o["id"])} · {esc(o["component"])}</span></div>'
            f'<p><strong>{esc(o["title"])}</strong>: {md(o["idea"])}</p><p class="muted">Why: {md(o["rationale"])}</p>'
            f'{"<ul>" + "".join(extra) + "</ul>" if extra else ""}<p class="evs">{where}</p></article>')
    return (head + f'<div class="cards">{cards}</div><p class="legend">{risk_legend} · effort is an estimate: '
            'small is a day or less, medium a week, large more.</p>' + "".join(items) + "</section>")


def planned_section(ctx: Ctx) -> str:
    """Planned features: designs checked as an overlay, apart from the findings about the code.
    A card per plan at every altitude; milestones and design findings at Working; every element
    with its landed or drift status and confidence at Full."""
    plans = ctx.model.get("plans") or {}
    rows = plans.get("plans", [])
    st = ctx.style["planned"]
    head = ('<section id="planned" class="plans"><h2>Planned features <span class="muted">· designs, not defects</span></h2>'
            '<p class="muted">Draft states and transitions for capabilities the code does not meet yet, checked with the same '
            'checks over a copy of the model. Design findings are about the plan, not the code: they are never verified, '
            'listed in tasks.md or sent to a fixer. Confidence falls with distance from real code.</p>')
    if not rows and not plans.get("unusable"):
        return ""
    cards = []
    for r in rows:
        ms = Counter(m["status"] for m in r["milestones"])
        tag = "accepted" if r["status"] == "accepted" else "proposal"
        cards.append(f'<a class="card plan-card" href="#plan-{esc(r["id"])}"><div class="big">{len(r["design_findings"])}</div>'
                     f'<div>design finding(s) · <strong>{esc(r["id"])}</strong> ({tag})</div>'
                     f'<div class="muted">{len(r["milestones"])} milestone(s): '
                     + ", ".join(f"{n} {esc(k)}" for k, n in sorted(ms.items()))
                     + f' · {r["counts"]["landed"]} of {len(r["elements"])} landed</div></a>')
    legend = " ".join(f'<span class="pill" style="background:{v["colour"]}">{esc(v["label"])}</span>'
                      for v in st["milestone"].values())
    body = [head, f'<div class="cards">{"".join(cards)}</div><p class="legend">{legend}</p>']
    for r in rows:
        tag = ("accepted " + esc((r.get("accepted") or "")[:10])) if r["status"] == "accepted" else \
            "proposal: needs a person&#39;s yes (<code>statemap plan accept</code>)"
        body.append(f'<article class="plan lvl-w" id="plan-{esc(r["id"])}"><h3>{esc(r["id"])} <span class="muted">· '
                    f'{esc(r["kind"])} for capability <code>{esc(r["capability"])}</code> · {tag}</span></h3>'
                    f'<p>{md(r.get("summary") or "")}</p><p class="muted">Goal <code>{esc(r["goal"])}</code>'
                    + (f' · anchor <code>{esc(r["anchor"])}</code>' if r.get("anchor") else "")
                    + f' · confidence {esc(r["confidence"])}</p>')
        els = {e["ref"]: e for e in r["elements"]}
        found = {f["id"]: f for f in r["design_findings"]}
        for m in r["milestones"]:
            ms = st["milestone"].get(m["status"], {"colour": "#5F5E5A", "label": m["status"]})
            met = ", ".join(f"<code>{esc(c)}</code>" for c in m["moves_to_met"]) or "none yet"
            items = []
            for ref in m["elements"]:
                e = els.get(ref)
                if e is None:
                    items.append(f'<li><code>{esc(ref)}</code> <span class="muted">(element missing from the plan)</span></li>')
                    continue
                es = st["element"].get(e["status"], {"colour": "#5F5E5A", "label": e["status"]})
                items.append(f'<li><span class="pill" style="background:{es["colour"]}">{esc(es["label"])}</span> '
                             f'<code>{esc(ref)}</code> <span class="muted">confidence {esc(e["confidence"])}'
                             + (f' · {esc(e["detail"])}' if e.get("detail") else "")
                             + (" · not connected to real code" if e.get("orphan") else "") + "</span></li>")
            design = "".join(
                f'<p class="design sev-{esc(found[i]["severity"])}"><span class="pill" '
                f'style="background:{ctx.sev_colour(found[i]["severity"])}">{esc(found[i]["severity"])}</span> '
                f'<code>{esc(found[i]["check"])}</code> <span class="muted">{esc(i)}</span> {md(found[i]["message"])}</p>'
                for i in m["design_findings"] if i in found)
            body.append(f'<div class="milestone"><p><span class="pill" style="background:{ms["colour"]}">'
                        f'{esc(ms["label"])}</span> <strong>Milestone {m["n"]}</strong> · confidence {esc(m["confidence"])}'
                        f' · moves to met: {met}'
                        + (f' · resolves {len(m["resolves"])} finding(s)' if m["resolves"] else "") + "</p>"
                        f'<ul class="lvl-f">{"".join(items)}</ul>{design}</div>')
        if r.get("questions"):
            body.append("<ul>" + "".join(f"<li>Question: {md(q)}</li>" for q in r["questions"]) + "</ul>")
        body.append("</article>")
    comb = plans.get("combined") or {}
    if comb.get("design_findings"):
        body.append(f'<p class="lvl-w"><strong>Accepted plans together</strong> ({esc(", ".join(comb["plans"]))}): '
                    + "; ".join(f'<code>{esc(f["check"])}</code> {md(f["message"])}' for f in comb["design_findings"]) + "</p>")
    for u in plans.get("unusable", []):
        body.append(f'<p class="warnline">Not used: <code>planned/{esc(u["file"])}</code>: {esc("; ".join(u["errors"][:3]))}</p>')
    return "".join(body) + "</section>"


def working(ctx: Ctx) -> str:
    findings = ctx.model.get("findings", [])
    out = ['<section id="working" class="lvl-w"><h2>Findings</h2>'
           '<p class="muted">Working view hides findings the verifier rejected or that are resolved; Full view shows everything.</p>']
    for cat, label in ctx.style["categories"].items():
        mine = [f for f in findings if f["category"] == cat]
        open_n = sum(1 for f in mine if f.get("status", "candidate") in OPEN)
        out.append(f'<h3 id="cat-{cat}">{esc(label)} <span class="muted">({open_n} open)</span></h3>')
        if not mine:
            out.append('<p class="muted">None found.</p>')
        out.extend(finding_card(f, ctx) for f in mine)
    out.append("</section>")
    return "".join(out)


def machine_section(m: dict[str, Any], ctx: Ctx) -> str:
    layer = ctx.style["layers"].get(m["layer"], {"colour": FALLBACK, "label": m["layer"]})
    svg = layout_svg(m, ctx)
    files = ", ".join(f"<code>{esc(f)}</code>" for f in m.get("files", [])[:8]) or '<span class="muted">derived</span>'
    rows = []
    for t in m["transitions"]:
        flags = [k for k in ("entry", "can_fail", "retries", "untrusted_input", "sanitises", "crosses_boundary", "locked") if t.get(k)]
        if t.get("sink"):
            flags.append(f"sink:{t['sink']}" + (" (sanitised)" if t.get("sanitised") else ""))
        if t.get("auth"):
            flags.append("auth:" + "|".join(t["auth"]))
        if t.get("failure_to"):
            flags.append(f"fails→{t['failure_to']}")
        sev = ctx.edge_flags.get((m["id"], t["id"]))
        mark = f' style="box-shadow:inset 4px 0 0 {ctx.sev_colour(sev)}"' if sev else ""
        if sev:
            flags.append(f"finding:{sev}")
        rows.append(f'<tr{mark}><td><code>{esc(t["from"])}</code></td><td><code>{esc(t.get("channel", "internal"))}:{esc(t["event"])}</code>'
                    f'{"<br><span class=muted>" + esc(t["guard"]) + "</span>" if t.get("guard") else ""}</td>'
                    f'<td><code>{esc(t["to"])}</code></td><td>{esc(", ".join(t.get("sources", [])))}</td>'
                    f'<td>{esc(" ".join(flags))}</td><td>{ctx.links(t.get("evidence", []), 2)}</td></tr>')
    table = (f'<table><caption class="sr">Transitions of {esc(m["id"])}</caption><thead><tr><th>From</th><th>Event / guard</th><th>To</th><th>Source</th><th>Flags</th><th>Evidence</th></tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table>') if rows else '<p class="muted">No transitions.</p>'
    fs = ctx.by_machine.get(m["id"], [])
    flist = ("<ul>" + "".join(f'<li class="{"done" if f.get("status") in DONE else ""}">'
                             f'<a href="#{esc(f["id"])}">finding {esc(f["id"])}</a> {esc(f["severity"])} · <code>{esc(f["check"])}</code></li>'
                             for f in fs) + "</ul>") if fs else ""
    drawing = (f'<div class="diagram">{svg}</div>' if svg else
               f'<p class="warnline">Not drawn ({len(m["states"])} states is over the limit); the transition list below is the labelled source.</p>')
    return (f'<section class="machine" id="{slug(m["id"])}" aria-labelledby="{slug(m["id"])}-h"><h4 id="{slug(m["id"])}-h"><span class="pill" style="background:{layer["colour"]}">{esc(layer["label"])}</span> '
            f'<code>{esc(m["id"])}</code> <span class="muted">{esc(m["kind"])} · component {esc(m.get("component", ""))}'
            f'{" · long-lived" if m.get("long_lived") else ""}</span></h4><p class="muted">Files: {files}</p>'
            f'{drawing}{flist}<details><summary>{len(m["transitions"])} transitions of {esc(m["id"])}</summary>{table}</details></section>')


def full(ctx: Ctx, paths: dict[str, Path]) -> str:
    model, style = ctx.model, ctx.style
    kinds = " ".join(f'<span class="sw" style="background:{v["fill"]};border-color:{v["stroke"]};color:{v["text"]}">{esc(v["label"])}</span>'
                     for v in style["state_kinds"].values())
    legend = (f'<p class="legend">States: {kinds} · a thick coloured outline or edge = an open finding at that severity · '
              f'a <strong>▲</strong> and the severity word mark the same places in text · '
              f'dashed edge = inferred, not seen in code · <span style="color:{style["edges"]["entry"]}">purple edge</span> = entry point (also flagged <code>entry</code> in the table) · '
              f'dot = initial state · hover any node or edge for detail.</p>')
    out = [f'<section id="full" class="lvl-f"><h2>Machines</h2>{legend}']
    order = list(style["layers"])
    for layer in order:
        ms = [m for m in model["machines"] if m["layer"] == layer]
        if not ms:
            continue
        out.append(f'<h3 class="layerhead" style="border-color:{style["layers"][layer]["colour"]}">{esc(style["layers"][layer]["label"])} ({len(ms)})</h3>')
        out.extend(machine_section(m, ctx) for m in ms)
    ev_rows = "".join(
        f'<tr><td><code>{esc(k)}</code></td><td>{", ".join(esc(e["machine"]) for e in v["emitters"][:4]) or "<em>none</em>"}</td>'
        f'<td>{", ".join(esc(c["machine"]) for c in v["consumers"][:4]) or "<em>none</em>"}</td></tr>'
        for k, v in model.get("events", {}).items())
    if ev_rows:
        out.append(f'<h2>Events</h2><table><caption class="sr">Events, who emits them and who consumes them</caption><thead><tr><th>Event</th><th>Emitted by</th><th>Consumed by</th></tr></thead><tbody>{ev_rows}</tbody></table>')
    if model.get("problems"):
        out.append("<h2>Build problems</h2><ul>" + "".join(
            f'<li><code>{esc(p["type"])}</code> {esc(p.get("file") or p.get("machine") or p.get("target") or "")}: {esc(p.get("detail", ""))}</li>'
            for p in model["problems"]) + "</ul>")
    rows = "".join(f"<tr><td>{esc(role)}</td><td><code>{esc(p.name)}</code></td><td>{desc}</td></tr>" for role, p, desc in [
        ("source", paths["source"], "The model and findings. The only member that is edited, and only by statemap."),
        ("report", paths["report"], "This page. Derived; regenerate with <code>statemap render</code>."),
        ("style", paths["style"], "Colours and diagram sizes. Edit this to change the look."),
        ("tasks", paths["tasks"], "Confirmed findings as an action list. Derived; regenerate with <code>statemap tasks</code>."),
    ])
    out.append(f'<h2>Bundle</h2><table><caption class="sr">The files of this bundle</caption><thead><tr><th>Role</th><th>File</th><th>What it is</th></tr></thead><tbody>{rows}</tbody></table></section>')
    return "".join(out)


# Page colours, by scheme. test_accessibility checks every text/background pair below at 4.5:1 and
# every line or outline at 3:1; change one here and the test says if it still passes.
TOKENS = {
    "light": {"bg": "#ffffff", "fg": "#1f1e1c", "muted": "#6b6a65", "line": "#8a8983", "rule": "#e4e2da", "card": "#faf9f5",
              "ok": "#0F6E56", "warn": "#854F0B", "focus": "#0B57D0", "banner_bg": "#FAEEDA", "banner_fg": "#412402"},
    "dark": {"bg": "#1d1c1a", "fg": "#ecebe6", "muted": "#a3a29b", "line": "#8f8e87", "rule": "#3a3935", "card": "#262522",
             "ok": "#5DCAA5", "warn": "#E5A64F", "focus": "#8AB4F8", "banner_bg": "#FAEEDA", "banner_fg": "#412402"},
}
DIAGRAM_BG = "#faf9f5"  # the drawing keeps a light ground in both schemes, so its colours are checked against this
DIAGRAM_TEXT = "#5F5E5A"  # edge labels


def _vars(scheme: str) -> str:
    return "".join(f"--{k.replace('_', '-')}:{v};" for k, v in TOKENS[scheme].items())


CSS = """
:root{LIGHTVARS}
@media (prefers-color-scheme:dark){:root{DARKVARS}}
.diagram{background:DIAGRAMBG;border-radius:8px}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 FONT}
code{font-family:MONO;font-size:.9em}a{color:inherit}.muted{color:var(--muted)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);clip-path:inset(50%);white-space:nowrap}
.skip{position:absolute;left:8px;top:-60px;background:var(--fg);color:var(--bg);padding:8px 14px;border-radius:0 0 8px 8px;z-index:10}
.skip:focus{top:0}
a:focus-visible,summary:focus-visible,main:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
#alt-o:focus-visible~nav label[for=alt-o],#alt-w:focus-visible~nav label[for=alt-w],#alt-f:focus-visible~nav label[for=alt-f]{outline:3px solid var(--focus);outline-offset:2px}
.banner{background:var(--banner-bg);color:var(--banner-fg);padding:6px 16px;font-size:13px}
header,main{max-width:1200px;margin:0 auto;padding:0 20px}header{max-width:none;padding:0}header .wrap{max-width:1200px;margin:0 auto;padding:0 20px}
main{display:block}main:focus{outline:none}
h1{font-weight:600;margin:18px 0 4px}h2{margin-top:28px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3.kind{border-left:6px solid;padding-left:8px}
.alt{position:absolute;opacity:0}
nav.alts{max-width:1200px;margin:10px auto;padding:0 20px;display:flex;gap:8px}
nav.alts label{border:1px solid var(--line);border-radius:20px;padding:6px 14px;cursor:pointer}
#alt-o:checked~nav label[for=alt-o],#alt-w:checked~nav label[for=alt-w],#alt-f:checked~nav label[for=alt-f]{background:var(--fg);color:var(--bg)}
#alt-o:checked~main .lvl-w,#alt-o:checked~main .lvl-f,#alt-w:checked~main .lvl-f{display:none}
#alt-o:checked~main .done,#alt-w:checked~main .done{display:none}
.cards{display:flex;flex-wrap:wrap;gap:10px}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:150px;text-decoration:none}
.big{font-size:26px;font-weight:600}.bar,.sevbar{height:6px;background:var(--rule);border-radius:3px;overflow:hidden;display:flex;margin-top:6px}
.bar span{background:var(--ok)}.sevbar span{display:block;height:100%}
.pill{display:inline-block;color:#fff;border-radius:10px;padding:0 8px;font-size:12px}.pill.ghost{background:none;color:var(--fg);border:1px solid var(--fg)}
.finding{border:1px solid var(--line);border-left:5px solid var(--muted);border-radius:0 8px 8px 0;padding:8px 12px;margin:8px 0;background:var(--card)}
SEVBORDERS
.finding p{margin:4px 0}.sugg{color:var(--ok)}.verdict{font-style:italic}.evs{font-size:13px}.ev{margin-right:8px}
.warnline{color:var(--warn)}.legend{font-size:13px}.sw{border:1px solid;border-radius:4px;padding:0 6px;margin-right:4px}
.machine{border-top:1px solid var(--rule);padding-top:6px;margin-top:14px}.machine h4{margin:6px 0}.layerhead{border-left:5px solid;padding-left:8px}
.diagram{overflow-x:auto;padding:6px}svg.sm{max-width:none;font-family:FONT}.nl{font-size:12px}
.el{font-size:11px;fill:DIAGRAMTEXT;text-anchor:middle;paint-order:stroke;stroke:DIAGRAMBG;stroke-width:3px}.fl{font-size:10px;font-weight:700}
.star{font-size:13px}table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
th,td{border-bottom:1px solid var(--rule);text-align:left;padding:4px 6px;vertical-align:top}
.opps{margin-top:34px;border:2px dashed OPPACCENT;border-radius:12px;padding:4px 18px 12px}
.opps h2{border-bottom-color:OPPACCENT}.opp-card{border-top:4px solid OPPACCENT;border-radius:0 0 10px 10px}
.opp{border:1px dashed OPPACCENT;border-radius:8px;padding:8px 12px;margin:8px 0}.opp p{margin:4px 0}.opp ul{margin:4px 0}
.plans{margin-top:34px;border:2px dotted PLANACCENT;border-radius:12px;padding:4px 18px 12px}
.plans h2{border-bottom-color:PLANACCENT}.plan-card{border-top:4px solid PLANACCENT;border-radius:0 0 10px 10px}
.plan{border:1px dotted PLANACCENT;border-radius:8px;padding:8px 12px;margin:8px 0}.milestone{margin:6px 0 10px}
.milestone p,.design{margin:4px 0}
@media print{
 :root{LIGHTVARS}
 body{font-size:11pt;background:#fff;color:#000}.skip,nav.alts{display:none}.done{display:none}
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 .finding,.machine,.card,.opp,tr{break-inside:avoid}.diagram{overflow:visible}
 a{text-decoration:underline}.ev:after{content:""}
 details>*{display:block}
}
"""


def _with_defaults(style: dict[str, Any]) -> dict[str, Any]:
    """A bundle's sidecar may predate a key (a new category, say): fill it from the default style."""
    default = read_json(STYLE_FILE)
    for k, v in default.items():
        if k not in style:
            style[k] = v
        elif isinstance(v, dict) and isinstance(style[k], dict):
            style[k] = {**v, **style[k]}
    return style


def render(model: dict[str, Any], out: Path, link_template: str) -> Path:
    paths = bundle_paths(out, model["bundle"])
    if not paths["style"].exists():
        shutil.copyfile(STYLE_FILE, paths["style"])
    style = _with_defaults(read_json(paths["style"]))
    ctx = Ctx(model, style, link_template)
    sev_borders = "".join(f".sev-{k}{{border-left-color:{v['colour']}}}" for k, v in style["severity"].items())
    css = CSS.replace("FONT", style["font"]).replace("MONO", style["mono"]).replace("SEVBORDERS", sev_borders)
    css = css.replace("OPPACCENT", style["opportunity"]["accent"]).replace("LIGHTVARS", _vars("light")).replace("DARKVARS", _vars("dark"))
    css = css.replace("DIAGRAMBG", DIAGRAM_BG).replace("DIAGRAMTEXT", DIAGRAM_TEXT)
    css = css.replace("PLANACCENT", style["planned"]["accent"])
    title = f"statemap · {model['bundle']}"
    body = f"{delta_section(ctx, out)}{overview(ctx)}{mission_section(ctx)}{working(ctx)}{opportunities_section(ctx)}{planned_section(ctx)}{full(ctx, paths)}"
    # Every section is a named region: its h2 names it.
    body = re.sub(r'<section id="([\w-]+)"((?: class="[^"]*")?)><h2>', r'<section id="\1"\2 aria-labelledby="h-\1"><h2 id="h-\1">', body)
    body = body.replace("<th>", '<th scope="col">')
    page = (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="bundle" content="{esc(model["bundle"])}"><meta name="bundle_role" content="report">'
        f'<meta name="generator" content="statemap"><title>{esc(title)}</title><style>{css}</style></head><body>'
        '<a class="skip" href="#main">Skip to the report</a>'
        f'<header><div class="banner">Generated by statemap from <code>{esc(paths["source"].name)}</code> on {esc(now_iso())}. '
        'Do not hand-edit: change the source or the style sidecar and run <code>statemap render</code>.</div>'
        f'<div class="wrap"><h1>{esc(model["bundle"])}: layered state machine review</h1>'
        f'<p class="muted">Repo <code>{esc(model["repo"])}</code> · model built {esc(model.get("generated", ""))}</p></div></header>'
        '<input type="radio" name="alt" id="alt-o" class="alt" aria-label="Overview altitude">'
        '<input type="radio" name="alt" id="alt-w" class="alt" aria-label="Working altitude" checked>'
        '<input type="radio" name="alt" id="alt-f" class="alt" aria-label="Full altitude">'
        '<nav class="alts" aria-label="Report altitude"><label for="alt-o">Overview</label><label for="alt-w">Working</label><label for="alt-f">Full</label></nav>'
        f'<main id="main" tabindex="-1">{body}</main></body></html>\n'
    )
    paths["report"].write_text(page, encoding="utf-8")
    return paths["report"]
