"""Stage 7: render the bundle's HTML report from the source model and the style sidecar.

Self-contained (no CDN, no JavaScript), three altitudes switched with CSS only,
every item linked back to its evidence. A machine too big to draw ships as its
labelled transition list with a warning on stderr, never silently dropped.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

from . import delta, geom, plain, render_deploy
from . import terms as termlib
from .checks import statuses
from .model import event_key
from .util import SEVERITY_ORDER, STYLE_FILE, bundle_paths, json_for_script, now_iso, read_json, sev_rank, warn, write_text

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


def mdb(text: str) -> str:
    """Our own plain wording: `code` spans and **bold**. Verifier text goes through md() only, so a `**kwargs` stays as typed."""
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", md(text))


def slug(text: str) -> str:
    return "m-" + re.sub(r"[^A-Za-z0-9_]+", "-", text).strip("-").lower()


# The characters XML 1.0 forbids: C0 controls other than tab, newline and carriage return, and U+FFFE and U+FFFF.
XML_BAD = dict.fromkeys([*range(0x00, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20), 0xFFFE, 0xFFFF])


def xml_clean(text: str) -> str:
    """Drop the control characters an SVG picture cannot hold, so a saved drawing always opens."""
    return text.translate(XML_BAD)


READ_STATUSES = ("new", "changed", "unchanged")


class Ctx:
    def __init__(self, model: dict[str, Any], style: dict[str, Any], link_template: str,
                 inventory: list[dict[str, Any]] | None = None):
        self.model = model
        # The inventory's files, when the run has one: which were read, and why the others were not.
        self.inventory = inventory or []
        self.unread = {f["path"]: str(f.get("reason") or f.get("status") or "not read")
                       for f in self.inventory if f.get("path") and f.get("status") not in READ_STATUSES}
        self.dotted = {re.sub(r"\.[^./]+$", "", f["path"]).replace("/", "."): f["path"] for f in self.inventory if f.get("path")}
        self.style = style
        self.repo = Path(model["repo"])
        self.link_template = link_template
        self.exposure = render_deploy.prepare(model, {"files": self.inventory})
        self.walks: dict[str, list[dict[str, Any]]] = {}
        self.mechs: dict[str, dict[str, Any]] = {}
        self.host_ids: set[str] = set()
        self._anchors: dict[str, str] | None = None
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

    def anchor(self, mid: str) -> str:
        """The page id of a machine's section. Machine ids that slug alike (Auth.Login, auth-login) get their own, in the
        model's order, so a sub-process box or a link always reaches the right drawing."""
        if self._anchors is None:
            self._anchors = {}
            taken: set[str] = set()
            for m in self.model.get("machines", []):
                if m["id"] in self._anchors:
                    continue
                base = a = slug(m["id"])
                n = 1
                while a in taken:
                    n += 1
                    a = f"{base}-{n}"
                taken.add(a)
                self._anchors[m["id"]] = a
        return self._anchors.get(mid) or slug(mid)

    def host_id(self, base: str) -> str:
        """A page id for a drawing, never the same twice (machine ids that slug alike still get their own)."""
        hid, n = base, 1
        while hid in self.host_ids:
            n += 1
            hid = f"{base}-{n}"
        self.host_ids.add(hid)
        return hid

    def url(self, ev: dict[str, Any]) -> str:
        abs_path = (self.repo / ev["file"]).as_posix()
        return self.link_template.replace("{abs}", abs_path).replace("{path}", ev["file"]).replace("{line}", str(ev["line"]))

    def link(self, ev: dict[str, Any]) -> str:
        url = self.url(ev)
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
#
# The built-in drawing: shown with scripting off, and before the live viewer builds. Stages are boxes in columns, left
# to right from the start; every path is an arrow with its number. Every word wraps (never cut short), and every number
# and block of words is placed in clear space beside its own line, clear of every box, number, word and other line. If
# something cannot be placed, the drawing is spread out and laid out again.

NODE_FS, LABEL_FS, NUM_FS, FLAG_FS = 12, 11, 10, 10  # px: a stage's name, a path's words, its number, a problem word
NOTE_PAD, NOTE_H, MARKER_W = 5, 18, 28  # px: a note's padding either side, its height, a numbered marker's width
NODE_LH, LABEL_LH = 15, 13  # px between lines of a stage's name, and of a path's words
LABEL_CHARS = 24  # wrap width of a path's words, in characters
STAGE_RADIUS = 14  # px: the corner radius of a stage's box (never more than half its height)
STAGE_WRAP = (96, 200)  # px: the narrowest and widest a stage's name may be wrapped; at most STAGE_LINES lines
STAGE_LINES = 3
PAD_X, PAD_Y = 14, 10  # px: room between a stage's words and the side / top of its box
NODE_H_MIN, NODE_W_MIN, RING = 40, 104, 4  # a stage's smallest box, and how far a problem ring sits outside it
END_INSET, END_RADIUS = 4, 10  # a finishing stage's second outline: how far in, and its corner radius
PORT_GAP = 12.0  # px between lines leaving or meeting the same side of a box
DOT_ROOM = 12.0  # px from a start dot's middle to the nearest line beside it
CLEAR = 4.0  # px the layout keeps between unrelated things (the check asks for at least 2)
NEAR = 16.0  # px: a block of words is at most this far from its own line
SPREADS = 8  # how many times the drawing may be spread out before it gives up on a block of words
SOFT_SEVERITIES = ("low", "info")  # quiet: the soft fill stays, the outline and a ring take the severity grey


def _radius(h: float) -> float:
    return min(STAGE_RADIUS, h / 2)


def _wrap_name(name: str) -> list[str]:
    """A stage's name on as few lines as it can have (at most STAGE_LINES), at a width from STAGE_WRAP; of those the
    smallest box. Words are never broken unless one alone is wider than the widest line, and never cut short."""
    best = None
    # No narrower than the widest word, so a word is split only when it is wider than the widest line.
    widest = max((geom.text_w(w, NODE_FS) for w in name.split()), default=0)
    start = min(STAGE_WRAP[1], max(STAGE_WRAP[0], int(widest) + 1))
    for wpx in sorted({*range(start, STAGE_WRAP[1] + 1, 4), STAGE_WRAP[1]}):
        ls = geom.wrap_px(name, wpx, NODE_FS)
        width = max(geom.text_w(x, NODE_FS) for x in ls)
        key = (len(ls) if len(ls) <= STAGE_LINES else 99 + len(ls), max(NODE_W_MIN, width + 2 * PAD_X) * max(NODE_H_MIN, len(ls) * NODE_LH + 2 * PAD_Y))
        if best is None or key < best[0]:
            best = (key, ls)
    return best[1]


def _shares(lo: float = 0.08, hi: float = 0.92, step: float = 0.04) -> list[float]:
    """Places along a line to try, from its middle outwards."""
    out, k = [0.5], 1
    while True:
        a, b = 0.5 - k * step, 0.5 + k * step
        if a < lo and b > hi:
            return out
        out += [x for x in (a, b) if lo <= x <= hi]
        k += 1


def too_busy(m: dict[str, Any], ctx: Ctx) -> bool:
    """Past this many paths the arrows cannot be told apart: the report gives the from -> condition -> to list instead."""
    return len(m["transitions"]) > ctx.style["diagram"].get("max_edges", 14)


def _ranks(m: dict[str, Any]) -> tuple[dict[str, int], list[str]]:
    ids = [s["id"] for s in m["states"]]
    adj: dict[str, list[str]] = defaultdict(list)
    for t in m["transitions"]:
        if t["from"] != "*":
            adj[t["from"]].append(t["to"])
    start = [i for i in m.get("initial", []) if i in ids] or [s["id"] for s in m["states"] if s["kind"] == "initial"]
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
    return rank, start


class _Plan:
    """One try at laying out a drawing, at a given spread. Coordinates are worked out first, then drawn."""

    def __init__(self, m: dict[str, Any], ctx: Ctx, drawn: list[tuple[int, dict[str, Any]]], rank: dict[str, int],
                 start: list[str], label_edges: bool, spread: int):
        d = ctx.style["diagram"]
        self.m, self.ctx, self.drawn, self.rank = m, ctx, drawn, rank
        self.failed: list[str] = []
        states = m["states"]
        ids = [s["id"] for s in states]
        columns: dict[int, list[str]] = defaultdict(list)
        for s in ids:
            columns[rank[s]].append(s)
        self.cols = [columns[r] for r in sorted(columns)]
        col_of = {s: i for i, col in enumerate(self.cols) for s in col}
        self.col_of = col_of

        def kind_of(t):
            if t["from"] == t["to"]:
                return "self"
            a, b = col_of[t["from"]], col_of[t["to"]]
            return "forward" if b == a + 1 else ("gutter" if a == b else "lane")
        self.kind = {n: kind_of(t) for n, t in drawn}

        # Where lines meet the side of a box. Moves between the same two stages in neighbouring columns share one
        # stem at each end and part only in the gap between (as the live viewer draws them on one shared line).
        def stem(n, t, role):
            if self.kind[n] == "forward":
                return ("fw", t["to"] if role == "out" else t["from"])
            return ("own", n)
        self.stem = stem
        sides: dict[tuple[str, str], set] = defaultdict(set)
        for n, t in drawn:
            k = self.kind[n]
            if k != "self":
                sides[(t["from"], "r")].add(stem(n, t, "out"))
                sides[(t["to"], "r" if k == "gutter" else "l")].add(stem(n, t, "in"))
        for s in start:
            sides[(s, "l")].add(("start",))
        ports = Counter({sid_: max(len(sides[(sid_, "r")]), len(sides[(sid_, "l")])) for sid_ in ids})
        # Each stage's box: its name wrapped, and the problem word inside it when it has one.
        self.node: dict[str, dict[str, Any]] = {}
        # Each path's words, wrapped: the problem word first when it has one.
        self.lines: dict[int, list[tuple[str, int, str]]] = {}
        for n, t in drawn:
            sev = ctx.edge_flags.get((m["id"], t["id"]))
            lines = [(f"▲ {sev}", FLAG_FS, "fl")] if sev else []
            if label_edges:
                lines += [(ln, LABEL_FS, "el") for ln in geom.wrap(plain.edge_short(t, m, 10_000), LABEL_CHARS)]
            self.lines[n] = lines
        loops = Counter(t["from"] for _, t in drawn if t["from"] == t["to"])
        # Ways back into the same stage are small arcs, half along the top of its box and half along the bottom, far
        # enough apart that each one's words fit beside it.
        loop_step: dict[str, float] = defaultdict(lambda: 40.0)
        loop_room: dict[str, float] = defaultdict(float)
        for n, t in drawn:
            if t["from"] == t["to"]:
                ls = self.lines[n]
                bw = max((geom.text_w(x, fs, c == "fl") for x, fs, c in ls), default=0)
                loop_step[t["from"]] = max(loop_step[t["from"]], bw + 14 + 4 * spread, 40 + 4 * spread)
                loop_room[t["from"]] = max(loop_room[t["from"]], 44 + 6 * spread + len(ls) * LABEL_LH)
        self.loop_step = loop_step
        for s in states:
            sev = ctx.state_flags.get((m["id"], s["id"]))
            lines = [(ln, NODE_FS) for ln in _wrap_name(plain.state_name(s))]
            if sev:
                lines.append((f"▲ {sev}", FLAG_FS))
            w = max(NODE_W_MIN, max(geom.text_w(ln, fs, ln.startswith("▲")) for ln, fs in lines) + 2 * PAD_X,
                    loop_step[s["id"]] * ((loops.get(s["id"], 0) + 1) // 2) + 2 * STAGE_RADIUS + 12)  # wide enough for its ways back into itself, side by side, on the straight top and bottom
            # Tall enough that the lines leaving or meeting one side keep PORT_GAP apart; their numbers and words go out
            # in the gaps between columns, which widen when they need more room, so the box never stretches for them.
            # A start stage keeps the middle of its left side for its start dot, with the lines coming in above and below.
            ins = len(sides[(s["id"], "l")]) - 1 if s["id"] in start else 0
            # Lines meet the straight part of a side, clear of the rounded corners.
            straight = 2 * STAGE_RADIUS
            h = max(NODE_H_MIN, len(lines) * NODE_LH + 2 * PAD_Y, straight + max(ports[s["id"]] - 1, 0) * PORT_GAP + 2,
                    straight + 2 * (DOT_ROOM + PORT_GAP * ((ins + 1) // 2)) if ins else 0)
            self.node[s["id"]] = {"s": s, "sev": sev, "lines": lines, "w": w, "h": h, "pad": RING if sev else 0,
                                  "loops": loops.get(s["id"], 0)}

        # Upright tracks in each gap between columns (gap i is right of column i; gap -1 is the left margin), so no
        # two lines run on top of each other: moves inside a column and ways back leave on the left of a gap, ways
        # into the next column arrive on its right.
        ts = 12 + 4 * spread
        lefts: dict[int, list[int]] = defaultdict(list)
        rights: dict[int, list[int]] = defaultdict(list)
        lanes = [n for n, _ in drawn if self.kind[n] == "lane"]
        for n, t in drawn:
            if self.kind[n] == "gutter":
                lefts[col_of[t["from"]]].append(n)
        for n, t in drawn:
            if self.kind[n] == "lane":
                lefts[col_of[t["from"]]].append(n)
                rights[col_of[t["to"]] - 1].append(n)
        base = d["rank_gap"] + (80 if label_edges else 0) + 40 * spread
        margin = 30 + 22 + ts * len(rights[-1])  # room for the start dot and any ways back into the first column
        x = margin
        self.col_x: dict[int, tuple[float, float]] = {}
        self.track_out: dict[int, float] = {}
        self.track_in: dict[int, float] = {}
        self.zone: dict[int, tuple[float, float]] = {}
        for i, col in enumerate(self.cols):
            colw = max(self.node[s]["w"] + 2 * self.node[s]["pad"] for s in col)
            self.col_x[i] = (x, x + colw)
            for s in col:
                nd = self.node[s]
                nd["x"] = x + (colw - nd["w"]) / 2
            last = i == len(self.cols) - 1
            fanned = sum(1 for n, t in drawn if self.kind[n] == "forward" and col_of[t["from"]] == i)
            # A wide fan of lines into the next column needs room to bend gently out and back in.
            need = 14 + ts * len(lefts[i]) + 14 + ts * len(rights[i]) + (0 if last else 70 + min(160, 10 * max(0, fanned - 3)))
            gap = max(need, 40) if last else max(base, need)
            for k, n in enumerate(lefts[i]):
                self.track_out[n] = x + colw + 14 + ts * k
            # The middle of the gap, clear of its upright tracks, is where lines into the next column bend.
            self.zone[i] = (x + colw + (14 + ts * len(lefts[i]) if lefts[i] else 0),
                            x + colw + gap - (14 + ts * len(rights[i]) if rights[i] else 0))
            x += colw + gap
            for k, n in enumerate(rights[i]):
                self.track_in[n] = x - 14 - ts * k
        for k, n in enumerate(rights[-1]):
            self.track_in[n] = self.col_x[0][0] - 30 - ts * k

        row_gap = d["row_gap"] + 8 * spread
        bottom = 0.0
        for col in self.cols:
            y = 20.0
            for s in col:
                nd = self.node[s]
                y += loop_room[s] + nd["pad"]
                nd["y"] = y
                y += nd["h"] + nd["pad"] + (loop_room[s] if nd["loops"] > 1 else 0)
                bottom = max(bottom, y)
                y += row_gap
        for nd in self.node.values():
            p = nd["pad"]
            nd["box"] = (nd["x"] - p, nd["y"] - p, nd["x"] + nd["w"] + p, nd["y"] + nd["h"] + p)
            nd["cy"] = nd["y"] + nd["h"] / 2

        # Ports: where each line leaves or meets a box, spread along its side in the order of the other end, ways
        # round the bottom lowest, so lines leave and arrive apart and cross as little as possible.
        lane_rank = {n: i for i, n in enumerate(lanes)}
        right: dict[str, list[tuple[float, int, str]]] = defaultdict(list)
        left: dict[str, list[tuple[float, int, str]]] = defaultdict(list)
        for n, t in drawn:
            k = self.kind[n]
            a, b = self.node[t["from"]], self.node[t["to"]]
            if k == "forward":
                right[t["from"]].append((b["cy"], n, "out"))
                left[t["to"]].append((a["cy"], n, "in"))
            elif k == "gutter":
                right[t["from"]].append((b["cy"], n, "out"))
                right[t["to"]].append((a["cy"], n, "in"))
            elif k == "lane":
                right[t["from"]].append((1e9 + lane_rank[n], n, "out"))
                left[t["to"]].append((1e9 + lane_rank[n], n, "in"))
        self.port: dict[tuple[int, str], float] = {}
        initial = set(start)
        tr = dict(drawn)
        for side, table in (("r", right), ("l", left)):
            for s, ends in table.items():
                nd = self.node[s]
                ends.sort()
                groups: list[tuple] = []  # one port per stem, in the order of the ends
                for _, n, role in ends:
                    if stem(n, tr[n], role) not in groups:
                        groups.append(stem(n, tr[n], role))
                if side == "l" and s in initial:  # the middle of the left side is the start dot's: half above it, half below
                    up = len(groups) // 2
                    ys = [nd["cy"] - DOT_ROOM - PORT_GAP * (up - 1 - i) for i in range(up)] + \
                         [nd["cy"] + DOT_ROOM + PORT_GAP * i for i in range(len(groups) - up)]
                else:  # along the straight part of the side, clear of the corners
                    lo, hi = nd["y"] + STAGE_RADIUS, nd["y"] + nd["h"] - STAGE_RADIUS
                    ys = [lo + (hi - lo) * (i + 1) / (len(groups) + 1) for i in range(len(groups))]
                at = dict(zip(groups, ys))
                for _, n, role in ends:
                    self.port[(n, role)] = at[stem(n, tr[n], role)]
        self.start = [s for s in start if s in self.node]

        # Lines into the next column leave their boxes close together, then fan out to a level stretch of their own
        # in the middle of the gap, where their numbers and words sit; so the box never has to stretch. Neighbouring
        # stretches are far enough apart for a block of words to sit plainly nearer its own line than the next one.
        self.mid_y: dict[int, float] = {}
        by_gap: dict[int, list[tuple[float, float, int]]] = defaultdict(list)
        for n, t in drawn:
            if self.kind[n] == "forward":
                y1, y2 = self.port[(n, "out")], self.port[(n, "in")]
                by_gap[col_of[t["from"]]].append(((y1 + y2) / 2, y1, n))
        for ends in by_gap.values():
            ends.sort()
            tallest = max(len(self.lines[n]) for _, _, n in ends) * LABEL_LH
            fan = (tallest + 22.0 if tallest else 22.0) + 8 * spread
            # Each as near its own middle as it can be while keeping FAN below the one before: the closest fit, found by
            # pooling neighbours that would be too close and centring each pool on where its members wanted to be.
            pools: list[list[float]] = []  # [sum of (want - k * fan), count]
            for k, (want, _, _) in enumerate(ends):
                pools.append([want - k * fan, 1])
                while len(pools) > 1 and pools[-2][0] / pools[-2][1] > pools[-1][0] / pools[-1][1]:
                    last = pools.pop()
                    pools[-1][0] += last[0]
                    pools[-1][1] += last[1]
            k = 0
            for total, count in pools:
                for _ in range(int(count)):
                    self.mid_y[ends[k][2]] = total / count + k * fan
                    k += 1

        # Routes. Each is a list of commands, so the drawing can be moved as a whole at the end.
        lane_gap = 12 + 6 * spread
        lane_top = bottom + 22 + 6 * spread
        self.route: dict[int, list[tuple]] = {}
        loop_k: Counter = Counter()
        for n, t in drawn:
            a, b = self.node[t["from"]], self.node[t["to"]]
            k = self.kind[n]
            if k == "self":
                j = loop_k[t["from"]]
                loop_k[t["from"]] += 1
                step = self.loop_step[t["from"]]
                sx = a["box"][2] - STAGE_RADIUS - 6 - step * (j // 2) - 22
                ex = sx + 22
                if j % 2 == 0:
                    top = a["box"][1]
                    self.route[n] = [("M", sx, top), ("C", sx - 4, top - 36, ex + 4, top - 36, ex, top - 2)]
                else:
                    bot = a["box"][3]
                    self.route[n] = [("M", sx, bot), ("C", sx - 4, bot + 36, ex + 4, bot + 36, ex, bot + 2)]
            elif k == "forward":
                ca = col_of[t["from"]]
                x1, y1 = a["box"][2], self.port[(n, "out")]
                x2, y2 = b["box"][0] - 2, self.port[(n, "in")]
                cs, ce = self.zone[ca]
                ym = self.mid_y[n]
                # How far along the gap a line takes to fan out, and to close in again: further the further it travels.
                bend = min((ce - cs) * 0.35, max(36.0, 0.45 * max(abs(ym - y1), abs(ym - y2))))
                r: list[tuple] = [("M", x1, y1)]
                if cs - x1 > 0.5:
                    r.append(("H", cs))
                end = min(ce, x2 - 16)  # level for its last stretch, clear of a start dot beside the box
                r.append(("C", cs + bend / 2, y1, cs + bend / 2, ym, cs + bend, ym))
                r.append(("H", end - bend))
                r.append(("C", end - bend / 2, ym, end - bend / 2, y2, end, y2))
                if x2 - end > 0.5:
                    r.append(("H", x2))
                self.route[n] = r
            elif k == "gutter":
                y1, y2 = self.port[(n, "out")], self.port[(n, "in")]
                gx = self.track_out[n]
                self.route[n] = [("M", a["box"][2], y1), ("H", gx), ("V", y2), ("H", b["box"][2] + 2)]
            else:
                y1, y2 = self.port[(n, "out")], self.port[(n, "in")]
                ly = lane_top + lane_gap * lane_rank[n]
                self.route[n] = [("M", a["box"][2], y1), ("H", self.track_out[n]), ("V", ly), ("H", self.track_in[n]),
                                 ("V", y2), ("H", b["box"][0] - 2)]
        self.pts = {n: geom.path_points(self.d(n)) for n, _ in drawn}

        # Fixed things: boxes, start dots, lines. Then the words, then the numbers, each in the first clear place.
        self.rects: list[tuple[geom.Box, tuple]] = [(nd["box"], ("s", s)) for s, nd in self.node.items()]
        for s in self.start:
            nd = self.node[s]
            cx = nd["box"][0] - 10
            self.rects.append(((cx - 4.5, nd["cy"] - 4.5, cx + 4.5, nd["cy"] + 4.5), ("start", s)))
        # Each path's number and words are placed together, the most hemmed-in paths first: a way back into the
        # same stage, then moves inside a column, then ways round, then the rest.
        self.badge: dict[int, tuple[float, float, float]] = {}
        self.block: dict[int, dict[str, Any]] = {}
        order = {"self": 0, "gutter": 1, "lane": 2, "forward": 3}
        for n, _ in sorted(drawn, key=lambda x: (order[self.kind[x[0]]], x[0])):
            self._place(n, self.lines[n])

    def d(self, n: int, dx: float = 0.0, dy: float = 0.0) -> str:
        out = []
        for c in self.route[n]:
            if c[0] in "ML":
                out.append(f"{c[0]}{c[1] + dx:.1f} {c[2] + dy:.1f}")
            elif c[0] == "H":
                out.append(f"H{c[1] + dx:.1f}")
            elif c[0] == "V":
                out.append(f"V{c[1] + dy:.1f}")
            else:
                out.append("C" + " ".join(f"{v + (dx if i % 2 == 0 else dy):.1f}" for i, v in enumerate(c[1:])))
        return " ".join(out)

    def _ends(self, n: int) -> set[tuple]:
        t = dict(self.drawn)[n]
        return {("s", t["from"]), ("s", t["to"])}

    def _clear(self, box: geom.Box, n: int, own_line: bool) -> bool:
        if any(geom.box_gap(box, r) < CLEAR for r, _ in self.rects):
            return False
        for k, pts in self.pts.items():
            if k == n and not own_line:
                continue
            if geom.line_hits(pts, geom.grow(box, CLEAR)):
                return False
        return True

    def _badge_spots(self, n: int):
        label = str(n)
        bw = 18.0 if len(label) <= 2 else geom.text_w(label, NUM_FS, True) + 10
        pts = self.pts[n]
        total = geom.length(pts)
        for f in _shares():
            (x, y), _ = geom.at(pts, f)
            if total * min(f, 1 - f) < 16:  # keep the number off the line's two ends
                continue
            yield (x, y, bw), (x - bw / 2, y - 9, x + bw / 2, y + 9)

    def _place(self, n: int, lines: list[tuple[str, int, str]]) -> None:
        """The first clear place for the number on its line that also leaves clear room for its words beside it."""
        first = None
        for spot, box in self._badge_spots(n):
            first = first or (spot, box)
            if not self._clear(box, n, own_line=False):
                continue
            self.rects.append((box, ("e", n)))
            if not lines:
                self.badge[n] = spot
                return
            blk = self._place_block(n, lines)
            if blk is not None:
                self.badge[n], self.block[n] = spot, blk
                return
            self.rects.pop()
        if first is None:  # a line too short to carry a number away from its ends: its middle
            (x, y), _ = geom.at(self.pts[n], 0.5)
            first = ((x, y, 18.0), (x - 9, y - 9, x + 9, y + 9))
        self.failed.append(f"path {n}'s number" + (" and words" if lines else ""))
        self.badge[n] = first[0]
        self.rects.append((first[1], ("e", n)))

    def place_notes(self, notes: list[dict[str, Any]]) -> None:
        """A short note beside the line of each marked path, in clear space; where its words do not fit, a small numbered
        marker instead (square, so it is not mistaken for a path's round number); where not even that fits, nothing is
        drawn and the list under the drawing says it. Done last: it never moves anything already placed. Several notes
        may stand on one path: each is placed on its own, keyed by its label (N1, N2 ...)."""
        self.notes: dict[str, dict[str, Any]] = {}
        for nt in sorted(notes, key=lambda x: (x["n"], x["label"])):
            n = nt["n"]
            if n not in self.pts:
                continue
            text = nt["text"]
            blk = None
            if len(text) <= plain.MARK_MAX:
                w = geom.text_w(text, NUM_FS, True) + 2 * NOTE_PAD
                blk = self._place_block(n, [], w, NOTE_H)
                if blk:
                    self.notes[nt["label"]] = dict(nt, kind="text", box=blk["box"])
            if not blk:
                blk = self._place_block(n, [], MARKER_W, NOTE_H)
                if blk:
                    self.notes[nt["label"]] = dict(nt, kind="marker", box=blk["box"])

    def _place_block(self, n: int, lines: list[tuple[str, int, str]], w: float | None = None, h: float | None = None) -> dict[str, Any] | None:
        if w is None or h is None:
            w = max(geom.text_w(s, fs, c == "fl") for s, fs, c in lines)
            h = len(lines) * LABEL_LH
        pts = self.pts[n]
        for g in (5.0, 14.0):  # beside the line; failing that, far enough off it to clear its own number
            for f in _shares(0.04, 0.96, 0.03):
                (x, y), (ux, uy) = geom.at(pts, f)
                if abs(ux) >= abs(uy):  # a level stretch: above or below, centred or to one side
                    cands = [(x - w / 2, y - g - h, "middle"), (x - w / 2, y + g, "middle"), (x - w + 6, y - g - h, "end"),
                             (x - 6, y - g - h, "start"), (x - w + 6, y + g, "end"), (x - 6, y + g, "start")]
                else:  # an upright stretch: to the right or the left
                    cands = [(x + g, y - h / 2, "start"), (x - g - w, y - h / 2, "end"), (x + g, y - h, "start"), (x + g, y, "start"),
                             (x - g - w, y - h, "end"), (x - g - w, y, "end")]
                # and, for a slanting stretch, off one corner, so the block clears the line on its way past
                cands += [(x + g, y - g - h, "start"), (x - g - w, y + g, "end"), (x + g, y + g, "start"), (x - g - w, y - g - h, "end")]
                for x0, y0, anchor in cands:  # the words line up on the side nearest their line
                    box = (x0, y0, x0 + w, y0 + h)
                    if not self._clear(box, n, own_line=True):
                        continue
                    if geom.line_box(pts, box) > NEAR:
                        continue
                    self.rects.append((box, ("e", n)))
                    return {"box": box, "lines": lines, "anchor": anchor}
        return None


def layout_svg(m: dict[str, Any], ctx: Ctx, numbers: dict[str, int] | None = None, sid: str | None = None,
               on_path: set[str] | None = None, notes: list[dict[str, Any]] | None = None) -> str | None:
    """Draw a machine. Every path gets a number that matches the plain list under the drawing; ends are spread along
    a box so arrows do not pile up; a path that cannot run between neighbouring columns (a way back, a jump over a
    column, or a move inside one column) goes round through tracks of its own, never behind a box. Words wrap and are
    never cut short, and sit in clear space beside their own line."""
    d = ctx.style["diagram"]
    states = m["states"]
    if not states:
        return None
    if len(states) > d["max_states"]:
        warn(f"{m['id']}: {len(states)} states is too many to draw; the report shows its transition list instead")
        return None
    if too_busy(m, ctx):
        warn(f"{m['id']}: {len(m['transitions'])} paths is too many to draw readably; the report shows its path list instead")
        return None
    rank, start = _ranks(m)
    # A focused drawing keeps the whole machine's path numbers, so "path 4" means the same everywhere.
    numbered = [(numbers[t["id"]], t) for t in m["transitions"]] if numbers else list(enumerate(m["transitions"], 1))
    ids = {s["id"] for s in states}
    drawn = [(n, t) for n, t in numbered if t["from"] != "*" and t["from"] in ids and t["to"] in ids]
    label_edges = len(m["transitions"]) <= d["label_edges_up_to"]
    plan = None
    for spread in range(SPREADS):
        plan = _Plan(m, ctx, drawn, rank, start, label_edges, spread)
        if not plan.failed:
            break
    if plan.failed:
        warn(f"{m['id']}: could not find clear space for {', '.join(plan.failed)}; the numbered list below the drawing says it in words")
    if notes:
        plan.place_notes(notes)
    return _draw(m, ctx, plan, numbered, sid, on_path)


def _draw(m: dict[str, Any], ctx: Ctx, plan: _Plan, numbered: list[tuple[int, dict[str, Any]]], sid: str | None,
          on_path: set[str] | None) -> str:
    states = m["states"]
    # The whole drawing, moved so it starts a little in from the top left.
    xs, ys = [], []
    for box, _ in plan.rects:
        xs += [box[0], box[2]]
        ys += [box[1], box[3]]
    for pts in plan.pts.values():
        xs += [p[0] for p in pts]
        ys += [p[1] for p in pts]
    dx, dy = 12 - min(xs), 12 - min(ys)
    total_w, total_h = int(max(xs) + dx + 12 + 0.999), int(max(ys) + dy + 12 + 0.999)

    sid = sid or ctx.anchor(m["id"])
    ids = {s["id"] for s in states}
    flagged = [f"{plain.stage_words(m, x[1])} ({sev})" for x, sev in ctx.state_flags.items() if x[0] == m["id"] and x[1] in ids] + \
              [f"path {n} ({ctx.edge_flags[(m['id'], t['id'])]})" for n, t in numbered if (m["id"], t["id"]) in ctx.edge_flags]
    desc = (f'{len(states)} stages and {len(m["transitions"])} paths between them, drawn left to right from the start. '
            + (("Open problems at: " + ", ".join(flagged) + ". ") if flagged else "No open problems on it. ")
            + "The numbered list below the drawing says the same in words: from which stage, on what condition, to which stage.")
    parts = [f'<svg class="sm" viewBox="0 0 {total_w} {total_h}" width="{total_w}" height="{total_h}" role="img" '
             f'aria-labelledby="{sid}-t {sid}-d"><title id="{sid}-t">Picture of {esc(plain.machine_title(m))}: its stages and the paths between them</title>'
             f'<desc id="{sid}-d">{esc(desc)}</desc>'
             f'<defs><marker id="ah-{sid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
             'markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
             '<path d="M1 1L9 5L1 9" fill="none" stroke="context-stroke" stroke-width="1.5"/></marker></defs>']
    edges = ctx.style["edges"]
    sts = states_of(m)
    for n, t in plan.drawn:
        sev = ctx.edge_flags.get((m["id"], t["id"]))
        colour = ctx.sev_colour(sev) if sev else (edges["entry"] if t.get("entry") else edges["default"])
        dash = f' stroke-dasharray="{edges["inferred_dash"]}"' if t.get("sources") == ["inferred"] else ""
        width = 2.2 if sev else 1.4
        if on_path is not None and t["id"] in on_path:
            width += 1.2
        elif on_path is not None:
            dash += ' opacity="0.45"'  # a neighbouring path, drawn for context only
        tip = f"{n}. {plain.edge_sentence(t, m, sts).replace('**', '')}" + (f" ({t['guard']})" if t.get("guard") else "")
        parts.append(f'<g class="edge" data-n="{n}" data-f="{esc(t["from"])}" data-t="{esc(t["to"])}"><title>{esc(tip)}</title>'
                     f'<path d="{plan.d(n, dx, dy)}" fill="none" stroke="{colour}" stroke-linejoin="round" '
                     f'stroke-width="{width}"{dash} marker-end="url(#ah-{sid})"/>')
        bx, by, bw = plan.badge[n]
        bx, by = bx + dx, by + dy
        sw = 2 if sev else 1.2
        if bw <= 18:
            parts.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="9" fill="{DIAGRAM_BG}" stroke="{colour}" stroke-width="{sw}"/>')
        else:
            parts.append(f'<rect class="badge" x="{bx - bw / 2:.1f}" y="{by - 9:.1f}" width="{bw:.1f}" height="18" rx="9" '
                         f'fill="{DIAGRAM_BG}" stroke="{colour}" stroke-width="{sw}"/>')
        parts.append(f'<text x="{bx:.1f}" y="{by + 3.5:.1f}" class="en" font-size="{NUM_FS}" text-anchor="middle">{n}</text></g>')
    kinds = ctx.style["state_kinds"]
    for s in states:
        nd = plan.node[s["id"]]
        x0, y0, w, h = nd["x"] + dx, nd["y"] + dy, nd["w"], nd["h"]
        k = kinds.get(s["kind"], kinds["normal"])
        sev = nd["sev"]
        soft = not sev or sev in SOFT_SEVERITIES
        # A low or info problem stays quiet: the stage keeps its pale fill and dark words, and the severity grey shows
        # in its outline and an outer ring. A medium or worse problem fills the box with its colour, words in white. Either
        # way the outline takes the severity colour, so it can never say a different severity (or "done"); the kind still
        # shows in a dashed or double outline.
        fill = k["fill"] if soft else ctx.sev_colour(sev)
        words = k["text"] if soft else "#FFFFFF"
        stroke = ctx.sev_colour(sev) if sev else k["stroke"]
        sw = max(2.5, k.get("stroke_width", 2)) if sev else k.get("stroke_width", 2)
        outline = k.get("outline", "solid")  # the kind shows in the outline as well as the fill: never colour alone
        dash = ' stroke-dasharray="6 4"' if outline == "dashed" else ""
        tip = f"{plain.state_name(s)}: {plain.STATE_KIND_PLAIN.get(s['kind'], s['kind'])}" + (f" · name in the code: {s['id']}" if s["id"] != plain.state_name(s) else "") \
            + (f" · trust {s['trust']}" if s.get("trust") else "") + (f" · requires {s['requires']}" if s.get("requires") else "") + (f" · open problem: {sev}" if sev else "")
        parts.append(f'<g class="node{" sev-" + esc(sev) if sev else ""}" data-state="{esc(s["id"])}"><title>{esc(tip)}</title>'
                     f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h}" rx="{_radius(h)}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{dash}/>')
        if outline == "double":
            inner = "#FFFFFF" if not soft else stroke
            parts.append(f'<rect x="{x0 + END_INSET:.1f}" y="{y0 + END_INSET:.1f}" width="{w - 2 * END_INSET:.1f}" height="{h - 2 * END_INSET}" rx="{min(END_RADIUS, (h - 2 * END_INSET) / 2):g}" fill="none" stroke="{inner}" stroke-width="1.5"/>')
        if sev:  # a problem: an outer ring as well as the colour, and its word inside the box
            parts.append(f'<rect class="sev-ring" x="{x0 - RING:.1f}" y="{y0 - RING:.1f}" width="{w + 2 * RING:.1f}" height="{h + 2 * RING}" rx="{_radius(h) + RING:g}" '
                         f'fill="none" stroke="{ctx.sev_colour(sev)}" stroke-width="1.5"/>')
        cy = y0 + h / 2
        top = cy - len(nd["lines"]) * NODE_LH / 2
        for i, (ln, fs) in enumerate(nd["lines"]):
            cls = "fl" if fs == FLAG_FS and ln.startswith("▲") else "nl"
            parts.append(f'<text x="{x0 + w / 2:.1f}" y="{top + NODE_LH * i + NODE_LH * 0.72:.1f}" text-anchor="middle" '
                         f'font-size="{fs}" fill="{words}" class="{cls}">{esc(ln)}</text>')
        parts.append("</g>")
        if s["id"] in plan.start:
            parts.append(f'<g class="start" data-state="{esc(s["id"])}"><circle cx="{nd["box"][0] - 10 + dx:.1f}" cy="{nd["cy"] + dy:.1f}" r="4.5" '
                         f'fill="{kinds["initial"]["stroke"]}"/></g>')
    for _k, nt in sorted(getattr(plan, "notes", {}).items(), key=lambda kv: (kv[1]["n"], kv[0])):  # a note on a line: its words, or a square numbered marker
        n = nt["n"]
        x0, y0, x1, y1 = nt["box"]
        x0, x1, y0, y1 = x0 + dx, x1 + dx, y0 + dy, y1 + dy
        colour = "#B3261E" if nt.get("gap") == "missing" else "#9A5B00"
        label = nt["text"] if nt["kind"] == "text" else nt["label"]
        what = (f"Note on path {n}: {nt['full']}" if nt["kind"] == "text" else f"Note {nt['label']} on path {n}: {nt['full']}")
        inner = (f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="{4 if nt["kind"] == "text" else 3}" '
                 f'fill="{DIAGRAM_BG}" stroke="{colour}" stroke-width="1.5"/>'
                 f'<text x="{(x0 + x1) / 2:.1f}" y="{(y0 + y1) / 2 + 3.5:.1f}" class="en" font-size="{NUM_FS}" text-anchor="middle">{esc(label)}</text>')
        if nt.get("href"):
            inner = f'<a href="{esc(nt["href"])}">{inner}</a>'
        parts.append(f'<g class="note {nt["kind"]}" data-n="{n}" data-label="{esc(nt["label"])}"><title>{esc(what)}</title>{inner}</g>')
    for n, t in plan.drawn:  # words last, so no box can cover them
        blk = plan.block.get(n)
        if not blk:
            continue
        sev = ctx.edge_flags.get((m["id"], t["id"]))
        b, anchor = blk["box"], blk["anchor"]
        tx = {"start": b[0], "middle": (b[0] + b[2]) / 2, "end": b[2]}[anchor] + dx
        y0 = b[1] + dy
        parts.append(f'<g class="elab" data-n="{n}">')
        for i, (ln, fs, cls) in enumerate(blk["lines"]):
            fill = f' fill="{ctx.sev_colour(sev)}"' if cls == "fl" else ""
            parts.append(f'<text x="{tx:.1f}" y="{y0 + LABEL_LH * i + 10:.1f}" class="{cls}" font-size="{fs}" text-anchor="{anchor}"{fill}>{esc(ln)}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def term(key: str, text: str | None = None) -> str:
    """A word the page explains on click (with the script) and in the glossary (always)."""
    return f'<dfn class="term" data-term="{esc(key)}">{esc(text or key)}</dfn>'


def steps_ol(steps: list[dict[str, Any]], cls: str = "wsteps") -> str:
    items = []
    for st in steps:
        mark = ' class="problem"' if st.get("problem") else ""
        items.append(f"<li{mark}>{esc(st['caption'])}</li>")
    return f'<ol class="{cls}">' + "".join(items) + "</ol>"


def normal_list(m: dict[str, Any]) -> str:
    steps = plain.normal_flow(m)
    if not steps:
        return ""
    return (f'<details class="walk normal"><summary>The normal flow, step by step</summary>'
            f'<p class="muted">The shortest way from the start to a proper finish: what it looks like when all goes well.</p>{steps_ol(steps)}</details>')


COND_HEAD = {"all": "All of these", "any": "Any one of these", "not": "Not"}


def cond_html(node: dict[str, Any], n: int) -> str:
    """A condition tree as a nested list. Groups are <details>, so they fold and unfold with scripting off."""
    if node["k"] in ("term", "call"):
        code = f' data-code="{esc(node["code"])}"' if node["code"] else ""
        return f'<li><span class="cnd"{code} data-n="{n}">{esc(node["text"])}</span></li>'
    inner = "".join(cond_html(k, n) for k in node["kids"])
    if node["k"] == "not" and node["kids"] and node["kids"][0]["k"] in ("term", "call"):
        return f'<li><span class="grp">Not:</span><ul>{inner}</ul></li>'
    return f'<li><details open class="cgrp"><summary>{COND_HEAD[node["k"]]}:</summary><ul>{inner}</ul></details></li>'


def cond_block(t: dict[str, Any], n: int) -> str:
    """The condition on a move: the old one-level list when it is a plain AND, else the nested tree."""
    if t.get("guard_expr") not in (None, []):
        node = plain.cond_node(t["guard_expr"])
        if plain.is_flat(node):
            head = "This must be true:" if len(node["kids"]) == 1 else "All of these must be true:"
            return f'<div class="conds"><strong>{head}</strong><ul>{"".join(cond_html(k, n) for k in node["kids"])}</ul></div>'
        return f'<div class="conds tree"><ul>{cond_html(node, n)}</ul></div>'
    lines = plain.condition_list(t)
    if not lines:
        return ""
    return f'<div class="conds"><strong>This must be true:</strong><ul>{"".join(f"<li>{esc(c)}</li>" for c in lines)}</ul></div>'


def paths_list(m: dict[str, Any], ctx: Ctx) -> str:
    """Every path in words, numbered as in the drawing: 'From X, when Y, it goes to Z.'"""
    sts = states_of(m)
    items = []
    for n, t in enumerate(m["transitions"], 1):
        sev = ctx.edge_flags.get((m["id"], t["id"]))
        tags = []
        if t.get("entry"):
            tags.append("starts from outside the code")
        if t.get("sources") == ["inferred"]:
            tags.append("guessed, not seen in the code")
        if t.get("can_fail"):
            tags.append("can fail")
        if sev:
            tags.append(f"▲ open {sev} problem")
        auto = plain.move_auto(t) or plain.state_auto(sts.get(t["from"], t["from"])) or plain.state_auto(sts.get(t["to"], t["to"]))
        if auto and not m.get("generated"):
            tags.append("auto-worded from the code names")
        note = f' <span class="muted">({esc("; ".join(tags))})</span>' if tags else ""
        cond_html = cond_block(t, n)
        code_bits = [f"<code>{esc(t['from'])}</code>", f"<code>{esc(t.get('channel', 'internal'))}:{esc(t['event'])}</code>", f"<code>{esc(t['to'])}</code>"]
        small = f'<br><span class="muted code-names">In the code: {" → ".join(code_bits)}' + (f" when <code>{esc(t['guard'])}</code>" if t.get("guard") else "") + "</span>"
        key = f"{m['id']}#{t['id']}"
        check = (f'<details class="chk" data-key="{esc(key)}"><summary>Check this</summary>'
                 f'<p>{mdb(plain.edge_sentence(t, m, sts))}</p><p>Where the code does this: {ctx.links(t.get("evidence", []), 3)}</p></details>')
        items.append(f'<li value="{n}" data-n="{n}">{mdb(plain.edge_sentence(t, m, sts))}{note}{cond_html}{small}{check}</li>')
    if not items:
        return ""
    return ('<h5 class="pl">Every path, in words</h5><p class="muted keyline">The numbers match the circles in the picture. '
            '“Any stage” means the path can happen from wherever it is. “Check this” shows the lines of code behind a path, '
            'so you can see for yourself that it is right.</p>'
            f'<ol class="paths">{"".join(items)}</ol>')


def label_notes_for(m: dict[str, Any], ctx: Ctx) -> list[str]:
    """Where a reader said a plain label does not match the code (from audits and verifiers). Noted, never used to reject a label."""
    out = [n["note"] for n in ctx.model.get("label_notes", []) if n["target"].split("#")[0].split("@")[0] == m["id"]]
    for f in ctx.model.get("findings", []):
        out += [n["note"] for n in f.get("verdict_label_notes", []) if n["target"].split("#")[0].split("@")[0] == m["id"]]
    return list(dict.fromkeys(out))


def wording_note(m: dict[str, Any], ctx: Ctx) -> str:
    """A short note on a machine: how many names are auto-worded, and any label a reader found wrong."""
    parts = []
    n_auto = sum(1 for s in m["states"] if plain.state_auto(s)) + sum(1 for t in m["transitions"] if plain.move_auto(t))
    total = len(m["states"]) + len(m["transitions"])
    if n_auto and not m.get("generated"):  # the system view is drawn by the tool: nobody could label it
        parts.append(f'<p class="muted wnote">{n_auto} of {total} names here are auto-worded from the code names, '
                     'not written by a reader, so they may read stiffly.</p>')
    notes = label_notes_for(m, ctx)
    if notes:
        parts.append('<div class="warnline wnote"><strong>A reader found a label that may not match the code:</strong><ul>'
                     + "".join(f"<li>{esc(x)}</li>" for x in notes) + "</ul></div>")
    return "".join(parts)


def states_of(m: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in m["states"]}


# ---------- sections ----------

def interaction_data(ctx: Ctx) -> str:
    """What the page script needs to explain things on click and to walk a path: all computed here, in plain words,
    so the wording is tested and the script only displays it. JSON inside a script tag the browser never runs."""
    machines: dict[str, Any] = {}
    slug_of = {m["id"]: ctx.anchor(m["id"]) for m in ctx.model["machines"]}
    for m in ctx.model["machines"]:
        if not m["states"]:
            continue
        sts = {s["id"]: s for s in m["states"]}
        machines[slug_of[m["id"]]] = {
            "id": m["id"], "title": plain.machine_title(m),
            "ex": {sid: plain.state_explain(m, sid) for sid in sts},
            "tr": [{"n": n, "f": t["from"], "t": t["to"], "s": re.sub(r"[`*]", "", plain.edge_sentence(t, m, sts)),
                    "ev": [{"t": f"{e['file']}:{e['line']}", "h": ctx.url(e)} for e in t.get("evidence", [])[:4]]}
                   for n, t in enumerate(m["transitions"], 1)],
            "normal": plain.normal_flow(m),
        }
    findings: dict[str, Any] = {}
    for f in ctx.model.get("findings", []):
        p = plain.plain_finding(f, ctx.model)
        steps = [] if f.get("status") == "rejected" else walk_of(f, ctx)
        findings[f["id"]] = {"h": re.sub(r"[`*]", "", p["what"]), "why": re.sub(r"[`*]", "", p["why"]), "impact": re.sub(r"[`*]", "", p["impact"]),
                             "todo": re.sub(r"[`*]", "", p["todo"]), "sure": p["sure"], "ruled": f.get("status") == "rejected",
                             "reason": re.sub(r"[`*]", "", p["ruled_out"]), "steps": steps, "mech": mech_data(f, ctx),
                             "ev": [{"t": f"{e['file']}:{e['line']}", "h": ctx.url(e)} for e in f.get("evidence", [])[:6]]}
    return json_for_script({"machines": machines, "findings": findings, "terms": plain.GLOSSARY})



def finding_text(f: dict[str, Any], ctx: Ctx) -> str:
    """A finding's one-line plain headline, as plain text (for lists, search and the filter)."""
    return re.sub(r"[`*]", "", plain.plain_finding(f, ctx.model)["what"])


def status_group(status: str) -> str:
    """The filter's grouping: real problems, still unsettled, ruled out, fixed."""
    if status == "rejected":
        return "ruled"
    if status in ("fixed", "resolved"):
        return "fixed"
    if status in ("candidate", "uncertain"):
        return "pending"
    return "real"


GAP_LEAD = {"missing": "No check here", "weak": "Check too weak", "wrong_place": "Check in the wrong place",
            "bypassed": "Check got round", "none": ""}


def mech_of(f: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    """How this finding happens (plain.mechanism), worked out once per finding."""
    if f["id"] not in ctx.mechs:
        ctx.mechs[f["id"]] = plain.mechanism(f, ctx.model, walk_of(f, ctx))
    return ctx.mechs[f["id"]]


def mech_source_line(m: dict[str, Any]) -> str:
    """Where the account came from, said once for the whole of it, and naming any step worded from the model when the
    overview was checked against the code: nothing is called checked that was not."""
    own = plain.SOURCE_WORDS.get(m["source"], "")
    if m["source"] == "model":
        return f"This account is {own}."
    loose = [str(s["step"]) for s in m["steps"] if s.get("source", m["source"]) != m["source"]]
    if not loose:
        return f"This account is {own}."
    many = len(loose) > 1
    nums = ", ".join(loose[:-1]) + " and " + loose[-1] if many else loose[0]
    return (f"The overview is {own}; step{'s' if many else ''} {nums} {'are' if many else 'is'} "
            f"{plain.SOURCE_WORDS['model']}.")


def mech_step_source(s: dict[str, Any], m: dict[str, Any]) -> str:
    """A step's own label, only where it differs from the account's."""
    src = s.get("source", m["source"])
    return f"This step is {plain.SOURCE_WORDS.get(src, '')}." if src != m["source"] else ""


def mech_line(s: dict[str, Any]) -> str:
    """One short line for a step: what is wrong with the check here, or what lets the step happen."""
    gap, mark = s.get("gap", "none"), s.get("mark_full") or s.get("mark", "")
    if s.get("line"):  # the step's own line (a path's closing result; overlapping conditions)
        return s["line"]
    if gap == "missing" and mark:  # the note says it already ("no admin check here")
        return mark[:1].upper() + mark[1:]
    if gap != "none":
        return f"{GAP_LEAD.get(gap, 'Check')}: {mark or s.get('stop', '')}".rstrip(": ")
    first = re.split(r"(?<=[.!?])\s+", s.get("lets", ""))[0]
    return "What lets it happen: " + first


def mech_data(f: dict[str, Any], ctx: Ctx) -> dict[str, Any] | None:
    """The mechanism as the page script shows it, without markup: the overall account, where it came from, and per
    step (by its number in the walk) a short line and the full card."""
    if f.get("status") == "rejected":
        return None
    m = mech_of(f, ctx)
    plainly = lambda t: re.sub(r"[`*]", "", t or "")  # noqa: E731
    steps = {}
    for s in m["steps"]:
        steps[str(s["step"])] = {
            "line": plainly(mech_line(s)), "happens": plainly(s.get("happens")), "lets": plainly(s.get("lets")),
            "stop": plainly(s.get("stop")), "gap": s.get("gap", "none"), "gapw": GAP_LEAD.get(s.get("gap", "none"), ""),
            "q": plainly(s.get("question")), "a": plainly(s.get("answer")), "mark": plainly(s.get("mark")), "markFull": plainly(s.get("mark_full") or s.get("mark")),
            "src": f"This step is {plain.SOURCE_WORDS.get(s.get('source', m['source']), '')}.",
            "own": s.get("source", m["source"]) == m["source"],
            "ev": [{"t": f"{e['file']}:{e['line']}", "h": ctx.url(e)} for e in (s.get("evidence") or [])[:4]]}
    return {"o": [plainly(x) for x in m["overall"]], "src": mech_source_line(m), "steps": steps}


def how_details(f: dict[str, Any], ctx: Ctx, tm: Any) -> str:
    """The card's "How this happens": the overall account and each step, with what let it happen, what should have
    stopped it and the lines that show it. Collapsed, and complete with scripting off; the drawing opens it."""
    m = mech_of(f, ctx)
    if not m["overall"]:
        return ""
    mdt = lambda t: tm.mark(md(t))  # noqa: E731
    base = "how-" + slug(f["id"])
    items = []
    for s in m["steps"]:
        gap = s.get("gap", "none")
        stop = (f'<dt>What should have stopped it{" (" + esc(GAP_LEAD[gap].lower()) + ")" if gap != "none" else ""}</dt>'
                f'<dd>{mdt(s["stop"])}</dd>')
        qa = (f'<dt>{mdt(s["question"])}</dt><dd>{mdt(s["answer"])}</dd>' if s.get("question") and s.get("answer") else "")
        qa += f'<dt>The note on its line</dt><dd>{esc(s.get("mark_full") or s["mark"])}</dd>' if s.get("mark") else ""
        ev = f'<dt>Where in the code</dt><dd class="evs">{ctx.links(s["evidence"])}</dd>' if s.get("evidence") else ""
        own = mech_step_source(s, m)
        own = f'<p class="how-src muted">{esc(own)}</p>' if own else ""
        items.append(f'<li id="{base}-{s["step"]}" value="{s["step"]}"{" class=gap" if gap != "none" else ""}>'
                     f'<p>{mdt(s["happens"])}</p>{own}<dl class="plain">'
                     f'<dt>What lets it happen</dt><dd>{mdt(s["lets"])}</dd>{stop}{qa}{ev}</dl></li>')
    steps = f'<h6>Step by step</h6><ol class="how-steps">{"".join(items)}</ol>' if items else ""
    return (f'<details class="how" id="{base}"><summary>How this happens</summary>'
            f'<p class="how-src muted">{esc(mech_source_line(m))}</p>'
            f'<h6>Overview</h6><p class="how-o">{" ".join(mdt(x) for x in m["overall"])}</p>{steps}</details>')


def walk_of(f: dict[str, Any], ctx: Ctx) -> list[dict[str, Any]]:
    if f["id"] not in ctx.walks:
        ctx.walks[f["id"]] = plain.walk_for_finding(f, ctx.model, plain.plain_finding(f, ctx.model)["what"])
    return ctx.walks[f["id"]]


FOCUS_MAX_STATES = 9


def focus_parts(f: dict[str, Any], ctx: Ctx) -> list[tuple[dict[str, Any], set[str], set[str]]]:
    """For each machine the finding's walk passes through: the states and paths it touches (the path), plus the
    paths one step either side of them for context, kept small enough to read at a glance."""
    out = []
    by_m: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for st in walk_of(f, ctx):
        if st.get("m"):
            by_m[st["m"]].append(st)
    if not by_m and f.get("machine"):
        by_m[f["machine"]] = []
    for mid, steps in by_m.items():
        m = next((x for x in ctx.model["machines"] if x["id"] == mid), None)
        if not m:
            continue
        on_path = {m["transitions"][st["n"] - 1]["id"] for st in steps if st.get("n")}
        ids = {s["id"] for s in m["states"]}
        core = {st["state"] for st in steps if st.get("state")}
        for t in m["transitions"]:
            if t["id"] in on_path:
                core.update({t["from"], t["to"]})
        subj = f.get("subject", "")
        core.update(x for x in re.split(r"[|,:#@]", subj) if x in ids)
        core &= ids  # a stage the machine does not declare cannot be drawn
        if not core:
            continue
        keep = set(core)
        for t in m["transitions"]:  # one step either side, while it still fits
            if len(keep) >= FOCUS_MAX_STATES:
                break
            if t["from"] in core and t["to"] in ids:
                keep.add(t["to"])
            elif t["to"] in core and t["from"] in ids:
                keep.add(t["from"])
        out.append((m, keep, on_path))
    return out


VIEWER_JS = (Path(__file__).with_name("viewer.js")).read_text(encoding="utf-8")
VIEWER_CSS = (Path(__file__).with_name("viewer.css")).read_text(encoding="utf-8")


CHANNEL_WORDS = {"http": "Web clients (HTTP)", "queue": "Message queue", "cli": "Person at the command line",
                 "ui": "Person using the screen", "cron": "Timer", "external": "Something outside the code", "db": "Database",
                 "handoff": "Hand-off", "signal": "Signal", "call": "Caller"}
OUT_CHANNELS = {"external", "http", "queue", "cli", "ui", "db"}  # a message on these with no receiver leaves the system
# A message on these with no sender in the code read came from beyond the system's edge. A call or signal with no
# sender is not drawn: it is more likely code inside that was missed or a dead path, which the findings report.
EDGE_CHANNELS = {"http", "queue"}


def _some(names: list[str]) -> str:
    names = list(dict.fromkeys(n for n in names if n))
    return ", ".join(names[:3]) + (f" +{len(names) - 3} more" if len(names) > 3 else "")


def _plain_line(text: str) -> str:
    """One plain sentence: no code marks, only the first sentence."""
    text = re.sub(r"[`*]", "", text or "").strip()
    return re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]


def _callee(event: str, ctx: Ctx) -> tuple[str, str] | None:
    """Where a call with no receiver in the model goes: code that was not read, code not in the repo, or (None) a
    file that was read, which makes it a helper with no states of its own."""
    if not ctx.inventory or "." not in event:
        return None
    mod = event.rsplit(".", 1)[0]
    hits = [p for d, p in ctx.dotted.items()
            if d == mod or d.endswith("." + mod) or d == mod + ".__init__" or d.endswith("." + mod + ".__init__")]
    if not hits:
        return ("absent", mod)
    unread = [p for p in hits if p in ctx.unread]
    return ("unread", unread[0]) if len(unread) == len(hits) else None


def black_boxes(m: dict[str, Any], ctx: Ctx, nums: dict[str, int]) -> list[dict[str, Any]]:
    """The parts a machine's paths touch whose inside is not drawn here: outside systems that start a path or take
    what one sends, sub-processes a stage is expanded by (drawn elsewhere), and code the review did not read.
    Each is tied to the numbers of the paths it touches, or for a sub-process to its stage."""
    if m.get("generated") or m["id"] == "architecture:system":  # the system view draws the outside as a stage already
        return []
    model = ctx.model
    events = model.get("events", {})
    context = {e: c for c in (model.get("mission") or {}).get("context", []) for e in c.get("events", [])}
    sts = states_of(m)
    acc: dict[tuple, dict[str, Any]] = {}

    def note(key: tuple, kind: str, name: str, way: str, n: int, event: str | None, purpose: str | None = None) -> dict[str, Any]:
        """One box per outside part, whichever way its paths run: what starts a path and what a path sends to it."""
        b = acc.setdefault(key, {"kind": kind, "name": name, "purpose": purpose, "in": [], "out": [], "sends": [], "gets": []})
        if n not in b[way]:
            b[way].append(n)
        if event and event not in b["sends" if way == "in" else "gets"]:
            b["sends" if way == "in" else "gets"].append(event)
        return b

    for t in m["transitions"]:
        if t["from"] == "*" or t["from"] not in sts or t["id"] not in nums:
            continue
        n = nums[t["id"]]
        ch = t.get("channel") or "internal"
        key = event_key(ch, t["event"])
        senders = events.get(key, {}).get("emitters", [])
        if key in context:
            c = context[key]
            note(("ctx", c["id"]), "outside", c["id"], "in", n, t["event"], _plain_line(c.get("text", "")))
        elif t.get("entry"):
            way = ch if ch != "internal" else "external"
            note(("chan", way), "outside", CHANNEL_WORDS.get(way, way), "in", n, t["event"])
        elif ch in EDGE_CHANNELS and not senders and not t.get("registered"):
            # Nothing in the code read sends this: it may come from outside, or from code that was not read.
            note(("chan", ch), "outside", CHANNEL_WORDS.get(ch, ch), "in", n, t["event"])["unknown"] = True
        for e in t.get("emits", []):
            ech = e.get("channel", "signal")
            ekey = event_key(ech, e["event"])
            if events.get(ekey, {}).get("consumers"):
                continue
            if ekey in context:
                c = context[ekey]
                note(("ctx", c["id"]), "outside", c["id"], "out", n, e["event"], _plain_line(c.get("text", "")))
            elif ech == "call":
                where = _callee(e["event"], ctx)
                if where and where[0] == "unread":
                    note(("unread", where[1]), "unread", where[1], "out", n, None, ctx.unread[where[1]])
                elif where:
                    note(("absent", where[1]), "unread", where[1], "out", n, None, "its code is not in the repo")
            elif ech in OUT_CHANNELS:
                note(("chan", ech), "outside", CHANNEL_WORDS.get(ech, ech), "out", n, e["event"])
        for ev in t.get("evidence", []):
            if ev.get("file") in ctx.unread:
                note(("unread", ev["file"]), "unread", ev["file"], "out", n, None, ctx.unread[ev["file"]])
    out: list[dict[str, Any]] = []
    for b in acc.values():
        if b["purpose"]:
            purpose = b["purpose"]
        else:  # what it sends and what it is sent, each said once; an unknown sender is said once too
            parts = (["sends " + _some(b["sends"])] if b["sends"] else []) + (["receives " + _some(b["gets"])] if b["gets"] else [])
            purpose = "; ".join(parts)
            if b.get("unknown"):  # the name still says what kind of thing it is
                purpose = "sender not found in the code read; " + purpose
        out.append({"kind": b["kind"], "name": b["name"], "purpose": purpose, "in": sorted(b["in"]), "out": sorted(b["out"])})
    by_id = {x["id"]: x for x in model.get("machines", [])}
    subs: dict[str, dict[str, Any]] = {}  # one box per sub-process, however many stages it expands
    for link in model.get("links", []):
        if link.get("type") != "refines" or not link.get("resolved") or not str(link.get("from", "")).startswith(m["id"] + "@"):
            continue
        st = link["from"].split("@", 1)[1]
        tid = re.split(r"[#@]", str(link.get("to", "")), maxsplit=1)[0]
        target = by_id.get(tid)
        if st not in sts or not target or st in subs.get(tid, {}).get("states", []):
            continue
        if tid not in subs:
            box = {"kind": "sub", "name": plain.machine_title(target), "purpose": _plain_line(plain.summary_of(target, model)),
                   "state": st, "states": [], "in": [], "out": []}
            if target.get("layer") in ctx.style["layers"]:  # its section is on the page: the box leads there
                box["href"] = "#" + ctx.anchor(tid)
            subs[tid] = box
            out.append(box)
        box = subs[tid]
        box["states"].append(st)
        box["in"] = sorted(set(box["in"]) | {nums[t["id"]] for t in m["transitions"] if t["to"] == st and t["id"] in nums})
        box["out"] = sorted(set(box["out"]) | {nums[t["id"]] for t in m["transitions"] if t["from"] == st and t["id"] in nums})
    # Two sub-processes with the same title are told apart by their module, so no two boxes read alike.
    titles = Counter(b["name"] for b in out)
    for tid, box in subs.items():
        if titles[box["name"]] > 1:
            mod = tid.split(":", 1)[0]
            box["name"] = f'{mod.rsplit(".", 1)[-1]}: {box["name"]}'
    if len({b["name"] for b in subs.values()}) < len(subs):
        for tid, box in subs.items():
            box["name"] = f'{tid.split(":", 1)[0]}: {box["name"].split(": ", 1)[-1]}'
    c = xml_clean
    for i, b in enumerate(out, 1):
        b["id"] = f"b{i}"
        b["name"], b["purpose"] = c(b["name"]), c(b["purpose"])
        if "state" in b:
            b["state"] = c(b["state"])
            b["states"] = [c(x) for x in b["states"]]
    return out


def viewer_data(m: dict[str, Any], ctx: Ctx, numbers: dict[str, int] | None = None, path: list[int] | None = None) -> dict[str, Any]:
    """What the drawing component needs for one machine (or the part of one an issue is about)."""
    nums = numbers or {t["id"]: n for n, t in enumerate(m["transitions"], 1)}
    sts = states_of(m)
    start = [i for i in m.get("initial", []) if i in sts] or [s["id"] for s in m["states"] if s["kind"] == "initial"]
    c = xml_clean
    # An end is a stage with no way out in the whole machine, not only in the part drawn here.
    whole = next((x for x in ctx.model.get("machines", []) if x["id"] == m["id"]), m)
    leaves = {t["from"] for t in whole["transitions"] if t["to"] != t["from"]}
    anywhere = any(t["from"] == "*" for t in whole["transitions"])
    return {
        "title": c(plain.machine_title(m)), "start": [c(i) for i in start], "path": path,
        "states": [{"id": c(s["id"]), "name": c(plain.state_name(s)), "kind": s["kind"], "sev": ctx.state_flags.get((m["id"], s["id"])),
                    "end": s["kind"] == "terminal" or (not anywhere and s["id"] not in leaves)}
                   for s in m["states"]],
        "boxes": black_boxes(m, ctx, nums),
        "edges": [{"n": nums[t["id"]], "f": c(t["from"]), "t": c(t["to"]), "label": c(plain.edge_short(t, m, 999)),
                   "sentence": c(plain.edge_sentence(t, m, sts).replace("**", "")), "sev": ctx.edge_flags.get((m["id"], t["id"])),
                   "inferred": t.get("sources") == ["inferred"]}
                  for t in m["transitions"]],  # a path from any stage has "*" as its start: the drawing gives it a marker
        # where a path can fail, and the stage a failure leads to: drawn as a quiet dashed line
        "fails": [{"n": nums[t["id"]], "f": c(t["from"]), "t": c(t["failure_to"])}
                  for t in m["transitions"] if t.get("failure_to") and t["failure_to"] in sts and t["id"] in nums],
    }


def viewer_host(data: dict[str, Any], hid: str, fallback: str, mid_attr: str) -> str:
    """The drawing component's place on the page. With scripting off, the fallback inside it shows instead."""
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f'<div class="smv-host" id="{esc(hid)}" {mid_attr} data-g="{esc(blob)}">{fallback}</div>'


def card_data(f: dict[str, Any], ctx: Ctx, number: int | None, tm: TermMarks) -> dict[str, Any]:
    """A finding card's words as the drawing shows them around itself: plain text, no markup. The HTML card keeps
    saying the same things (it is what scripting off and print show); when the drawing is built the page hides
    those parts and the drawing's own frame says them, so they zoom with it."""
    p = plain.plain_finding(f, ctx.model)
    clean = lambda t: xml_clean(re.sub(r"[`*]", "", str(t or ""))).strip()  # noqa: E731
    overall = [clean(x) for x in mech_of(f, ctx).get("overall", []) if clean(x)]
    summary = " ".join(overall[:2]) if overall and len(" ".join(overall[:2])) <= 300 else (overall[0] if overall else "")
    return {
        "n": number, "sev": f["severity"], "sevLabel": sev_label(ctx.style, f["severity"]), "sevColour": ctx.sev_colour(f["severity"]),
        "title": clean(p["what"]), "summary": summary or clean(p["what"]), "why": clean(p["why"]), "impact": clean(p["impact"]),
        # every place the finding names (the card's own Technical detail lists up to 12); none is lost when the drawing says them
        "where": [{"t": f"{e['file']}:{e['line']}", "h": ctx.url(e)} for e in f.get("evidence", [])[:12]],
        "todo": clean(p["todo"]), "sure": clean(p["sure"]),
        "tech": {"check": f["check"], "id": f["id"], "said": clean(f.get("message")), "suggestion": clean(f.get("suggestion")),
                 "ruling": clean(f.get("verdict_reason")),
                 # what the card's Technical detail also holds: the machine's own section, and the path of the finding
                 "machine": {"t": "machine " + clean(f["machine"]), "h": "#" + ctx.anchor(f["machine"])} if f.get("machine") else None,
                 "path": " → ".join(clean(x) for x in f.get("path", []) if clean(x))},
        # the words a reader may not know; the drawing marks the first place each appears and opens its meaning on a press
        "terms": [{"k": f"{tm.base}-{i}", "term": clean(t["term"]), "meaning": clean(t["meaning"]),
                   "here": clean(t.get("here") or t.get("example")), "forms": [clean(w) for w in t["found"] if clean(w)]}
                  for i, t in enumerate(tm.found)],
    }


def focus_notes(f: dict[str, Any], ctx: Ctx) -> list[dict[str, Any]]:
    """The short notes on this finding's lines, in step order, each numbered N1, N2 ... as its marker is: the machine,
    the path's number, the words drawn (at most MARK_MAX characters, else the marker stands for them), the whole note
    and the step's own account on the page."""
    if f.get("status") == "rejected":
        return []
    walk, out = walk_of(f, ctx), []
    base = "how-" + slug(f["id"])
    for s in mech_of(f, ctx)["steps"]:
        mark = s.get("mark")
        st = walk[s["step"] - 1] if 0 < s["step"] <= len(walk) else None
        if mark and st and st.get("m") and st.get("n"):
            out.append({"m": st["m"], "n": st["n"], "step": s["step"], "text": mark, "full": s.get("mark_full") or mark,
                        "gap": s.get("gap", "none"), "label": f"N{len(out) + 1}", "href": f"#{base}-{s['step']}"})
    return out


def notes_list(notes: list[dict[str, Any]], drawn: set[str]) -> str:
    """What the notes say, under the drawing: with scripting off this is where a numbered marker is read."""
    if not notes:
        return ""
    items = "".join(f'<li><strong>{esc(x["label"])}</strong> '
                    f'{"" if x["label"] in drawn else "(not drawn: no clear space beside its line) "}on path {x["n"]}: {esc(x["full"])}</li>'
                    for x in notes)
    return f'<ul class="notes-list" aria-label="Notes on the lines">{items}</ul>'


def focus_views(f: dict[str, Any], ctx: Ctx, card: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """What the drawings of one finding are made from, with no markup: for each machine part (see focus_parts), the
    machine (`m`), the cut-down machine to draw (`sub`), the whole machine's path numbers (`nums`), the paths on the
    finding's route (`on_path`), the notes on its lines (`notes`) and the viewer's data (`data`; None where the part has
    no stage to draw). The first part carries the card's words (`card`), which the drawing frames itself with.
    The report's drawings (focus_drawing) and the views sidecar (views.py) are both built from this, so they agree."""
    parts = focus_parts(f, ctx)
    all_notes = focus_notes(f, ctx) if parts else []
    out = []
    for i, (m, keep, on_path) in enumerate(parts):
        nums = {t["id"]: n for n, t in enumerate(m["transitions"], 1)}
        sub = dict(m, states=[s for s in m["states"] if s["id"] in keep],
                   transitions=[t for t in m["transitions"] if t["from"] in keep and t["to"] in keep],
                   initial=[x for x in m.get("initial", []) if x in keep])
        if not sub["initial"] and not any(s["kind"] == "initial" for s in sub["states"]):
            first = next((t["from"] for t in sub["transitions"] if t["id"] in on_path), None)
            sub["initial"] = [first] if first else []
        mine = [x for x in all_notes if x["m"] == m["id"] and x["n"] in nums.values()]
        data = None
        if sub["states"]:
            data = viewer_data(sub, ctx, nums, sorted(nums[x] for x in on_path))
            if card and i == 0:
                data["card"] = card
        out.append({"m": m, "sub": sub, "nums": nums, "on_path": on_path, "notes": mine, "data": data})
    return out


def focus_drawing(f: dict[str, Any], ctx: Ctx, card: dict[str, Any] | None = None) -> str:
    """The part of the state machine this finding is about, drawn inside its own card. The first drawing of the card
    carries the card's words (`card`), which the drawing frames itself with."""
    blocks = []
    for i, view in enumerate(focus_views(f, ctx, card)):
        m, sub, nums, on_path, mine, data = (view[k] for k in ("m", "sub", "nums", "on_path", "notes", "data"))
        sid = f'{slug(f["id"])}-{i}'
        svg = layout_svg(sub, ctx, numbers=nums, sid=sid, on_path=on_path or None, notes=mine)
        name = esc(plain.machine_title(m))
        link = f'<a href="#{ctx.anchor(m["id"])}" class="muted lvl-f">whole machine</a>'
        drawn_notes = set(re.findall(r'<g class="note [a-z]+" data-n="\d+" data-label="([^"]+)"', svg or ""))
        fallback = (f'<div class="diagram" tabindex="0" aria-label="Part of {name}, scrolls sideways">{svg}</div>'
                    f'{notes_list(mine, drawn_notes)}' if svg
                    else '<p class="muted">The steps below say it in words.</p>')
        fmid = f'data-fmid="{esc(m["id"])}"'
        if data is not None:
            drawing = viewer_host(data, ctx.host_id("v-" + sid), fallback, fmid)
        else:  # nothing to draw: keep the plain fallback rather than an empty viewer
            drawing = f'<div {fmid}>{fallback}</div>'
        blocks.append(f'<figure class="focus"><figcaption>Where it happens in <strong>{name}</strong>: the stages involved, '
                      f'the path to the problem in blue (or in its problem colour), nearby paths in grey. {link}</figcaption>'
                      f'{drawing}</figure>')
    return "".join(blocks)


_TAG = re.compile(r"(<[^>]+>)")
TERM_LABEL = {"glossary": "statemap word", "checker": "in this code"}


class TermMarks:
    """The words of one issue card a reader may not know: the first place each appears in the card is marked, in the
    order the card shows its text, and a "Words used here" list says what each one means. The page script turns each
    mark into a button that opens the meaning right under its sentence; with scripting off the list is there instead."""

    def __init__(self, f: dict[str, Any], ctx: Ctx):
        self.base = "tm-" + slug(f["id"])[2:]
        self.found = termlib.terms_for_finding(f, termlib.load_glossary(), ctx.model)
        have = {termlib.term_key(t["term"]) for t in self.found if t["source"] == "checker"}
        seen: set[str] = set()
        self.extra = []  # the checker's notes on words the card's text does not use
        for t in f.get("verdict_terms") or []:
            k = termlib.term_key(t.get("term", "")) if isinstance(t, dict) else ""
            if k and k not in have and k not in seen and t.get("meaning"):
                seen.add(k)
                self.extra.append(t)
        self.placed: set[int] = set()  # the terms mark() has put in the card's shown text
        self.pending = []
        for i, t in enumerate(self.found):
            forms = sorted({w for w in t["found"] if w}, key=len, reverse=True)
            pats = [x for x in (termlib.form_pattern(esc(w), checker=t["source"] == "checker") for w in forms) if x]
            if pats:
                self.pending.append((re.compile("|".join(pats), re.I), i, t["source"], len(forms[0])))
        self.pending.sort(key=lambda x: -x[3])  # where two could claim the same words, the longer one does

    def mark(self, fragment: str) -> str:
        """`fragment` (escaped HTML) with the first place of each term still unmarked in this card wrapped in a mark."""
        if not self.pending:
            return fragment
        parts = _TAG.split(fragment)
        inside: list[tuple[bool, bool]] = []  # for each part: inside <code>, inside a link
        code = link = 0
        for part in parts:
            if part.startswith("<"):
                name = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
                tag = name.group(1).lower() if name else ""
                step = -1 if part.startswith("</") else 1
                if tag == "code":
                    code = max(0, code + step)
                elif tag == "a":
                    link = max(0, link + step)
            inside.append((code > 0, link > 0))
        spans: dict[int, list[tuple[int, int, int]]] = {}
        left = []
        for rx, i, source, _n in self.pending:
            hit = None
            for k, part in enumerate(parts):
                if part.startswith("<") or inside[k][1] or (inside[k][0] and source != "checker"):
                    continue
                for m in rx.finditer(part):
                    if not any(m.start() < e and s0 < m.end() for s0, e, _ in spans.get(k, [])):
                        hit = (k, m.start(), m.end())
                        break
                if hit:
                    break
            if hit:
                spans.setdefault(hit[0], []).append((hit[1], hit[2], i))
                self.placed.add(i)
            else:
                left.append((rx, i, source, _n))
        self.pending = left
        for k, marks in spans.items():
            text, out, at = parts[k], [], 0
            for s0, e, i in sorted(marks):
                out.append(text[at:s0] + f'<span class="tm" data-tm="{self.base}-{i}">{text[s0:e]}</span>')
                at = e
            parts[k] = "".join(out) + text[at:]
        return "".join(parts)

    def words_used(self) -> str:
        """The meanings, as a list under the card: what scripting off shows, and what the page script opens in place.
        Only the words the card shows are listed: a term found only in text this card does not show (a ruled-out card
        hides why, impact, what to do and how sure) is left out, unless it is the checker's note, which goes with the
        other notes on words the text does not use."""
        unplaced = [t for i, t in enumerate(self.found) if i not in self.placed and t["source"] == "checker"]
        extras = self.extra + unplaced
        if not self.placed and not extras:
            return ""

        def item(t: dict[str, Any], wid: str, source: str) -> str:
            more = (f'<p class="tm-more">For example: {esc(t["example"])}</p>' if source == "glossary" and t.get("example")
                    else f'<p class="tm-more">Here: {md(t["here"])}</p>' if t.get("here") else "")
            return (f'<dt id="{wid}">{esc(t["term"])} <span class="tm-src">{TERM_LABEL[source]}</span></dt>'
                    f'<dd><p>{md(t["meaning"])}</p>{more}</dd>')

        rows = "".join(item(t, f"{self.base}-{i}", t["source"]) for i, t in enumerate(self.found) if i in self.placed)
        extra = ""
        if extras:
            extra = ('<p class="tm-also muted">The checker also noted these words in the code:</p><dl>'
                     + "".join(item(t, f"{self.base}-x{i}", "checker") for i, t in enumerate(extras)) + "</dl>")
        return (f'<details class="words-here"><summary>Words used here</summary>'
                f'{"<dl>" + rows + "</dl>" if rows else ""}{extra}</details>')


def finding_card(f: dict[str, Any], ctx: Ctx, number: int | None = None) -> str:
    """Answers, in plain words and in this order: what is wrong, why it matters, what happens if it is left,
    what to do, how sure we are. Names, ids and evidence come below, smaller. A ruled-out finding is quiet:
    what it claimed and why that was a false alarm."""
    status = f.get("status", "candidate")
    st = status_style(ctx.style, status)
    done = " done" if status in DONE else ""
    ruled = status == "rejected"
    p = plain.plain_finding(f, ctx.model)
    tm = TermMarks(f, ctx)

    def mdt(text: str) -> str:  # the card's own words, with the first place of each term marked
        return tm.mark(md(text))

    mlink = f' · <a href="#{ctx.anchor(f["machine"])}">machine {esc(f["machine"])}</a>' if f.get("machine") else ""
    text = finding_text(f, ctx)
    head = (f'<article class="finding sev-{f["severity"]}{done}{" ruled" if ruled else ""} lvl-w" id="{esc(f["id"])}" '
            f'data-sev="{esc(f["severity"])}" data-category="{esc(f["category"])}" data-group="{status_group(status)}" data-text="{esc((text + " " + f["check"] + " " + (f.get("machine") or "")).lower())}">'
            f'<div class="fh"><span class="pill" style="background:{ctx.sev_colour(f["severity"])}">{esc(sev_label(ctx.style, f["severity"]))}</span> '
            f'<span class="pill" style="background:{st["colour"]}">{esc(st["label"])}</span> '
            f'<span class="muted">{esc(ctx.style["categories"].get(f["category"], f["category"]))}</span></div>')
    if ruled:
        body = (f'<h4 class="fwhat"><span class="muted">What the tool claimed:</span> {mdt(p["what"])}</h4>'
                f'<dl class="plain"><dt>Why it was a false alarm</dt><dd>{mdt(p["ruled_out"])}</dd></dl>')
    else:
        where = (render_deploy.finding_where(f, ctx) if f["category"] == "deployment"
                 else f'<dt>Where in the code</dt><dd class="evs">{ctx.links(f.get("evidence", []))}</dd>')
        body = (f'<h4 class="fwhat">{f"<span class=fnum>Issue {number}.</span> " if number else ""}{mdt(p["what"])}</h4><dl class="plain">'
                f'<dt>Why it matters</dt><dd>{mdt(p["why"])}</dd>'
                f'<dt>If it is not fixed</dt><dd>{mdt(p["impact"])}</dd>{where}</dl>')
    walk = ""
    if not ruled:
        steps = walk_of(f, ctx)
        walk = (f'<div class="walk-in"><h5>How it happens</h5>{focus_drawing(f, ctx, card_data(f, ctx, number, tm))}{steps_ol(steps)}{how_details(f, ctx, tm)}</div>'
                f'<dl class="plain"><dt>What to do</dt><dd>{mdt(p["todo"])}</dd>'
                f'<dt>How sure we are</dt><dd>{mdt(p["sure"])}</dd></dl>'
                '<p class="concern muted">Spot a concern with this one? Note its issue number.</p>')
    tech = ['<details class="tech"><summary class="tl">Technical detail</summary> ',
            f'check <code>{esc(f["check"])}</code> · {esc(f["id"])}{mlink}']
    tech.append(f'<p>The tool said: {mdt(f["message"])}</p>')
    if f.get("path"):
        tech.append('<p>Path: ' + " → ".join(f"<code>{esc(x)}</code>" for x in f["path"]) + "</p>")
    if f.get("suggestion"):
        tech.append(f'<p>Suggested fix: {mdt(f["suggestion"])}</p>')
    if f.get("verdict_reason"):
        tech.append(f"<p>Verifier&#39;s ruling: {mdt(f['verdict_reason'])}</p>")
    tech.append(f'<p class="evs">{ctx.links(f.get("evidence", []), 12)}</p></details>')
    return head + body + walk + "".join(tech) + tm.words_used() + "</article>"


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


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def lede(ctx: Ctx) -> str:
    """The opening paragraph, in plain words: what was looked at, what was found, how sure we are, what matters most."""
    model = ctx.model
    findings = model.get("findings", [])
    cov = model.get("coverage", {})
    from .checks import CHECKS
    real = [f for f in findings if f.get("status", "candidate") in statuses("real")]
    ruled = [f for f in findings if f.get("status") == "rejected"]
    gone = [f for f in findings if f.get("status") in ("fixed", "resolved")]
    name = Path(model["repo"]).name or model["bundle"]
    n_skip = cov.get("test_data_skipped", 0)
    skipped_note = f" (leaving out {plural(n_skip, 'test data file')})" if n_skip else ""
    bits = [f"This report is about the <strong>{esc(name)}</strong> project. We read {plural(cov.get('files', 0), 'source file')}{skipped_note} and drew "
            f"{plural(len(model['machines']), 'small picture')} of how its parts behave. Each picture (we call it a {term('machine')}) shows the "
            f"{term('stage', 'stages')} a part can be in, and what moves it from one stage to the next. "
            f"Then {len(CHECKS)} automatic checks hunted for gaps, clashes and risks, such as a stage you can get into but never leave."]
    if not findings:
        bits.append("They found nothing to report.")
    else:
        sent = f"They raised {plural(len(findings), 'possible problem')}."
        checked = [f"<strong>{len(real)} {'is' if len(real) == 1 else 'are'} real</strong>", f"{len(ruled)} {'was a false alarm' if len(ruled) == 1 else 'were false alarms'}"]
        unsure = [f for f in findings if f.get("status") == "uncertain"]
        fresh = [f for f in findings if f.get("status", "candidate") == "candidate"]
        if unsure:
            checked.append(f"{len(unsure)} {'is' if len(unsure) == 1 else 'are'} not settled")
        if gone:
            checked.append(f"{len(gone)} {'was' if len(gone) == 1 else 'were'} real but {'has' if len(gone) == 1 else 'have'} since been fixed")
        if len(fresh) < len(findings):
            sent += " A second reader checked them against the real code: " + ", ".join(checked[:-1]) + (" and " if len(checked) > 1 else "") + checked[-1] + "."
        if fresh:
            sent += f" {len(fresh)} {'has' if len(fresh) == 1 else 'have'} not been checked yet, so treat {'it' if len(fresh) == 1 else 'them'} as guesses."
        bits.append(sent)
    sev = Counter(f["severity"] for f in real if f.get("status") in OPEN)
    if sev:
        worst = next(s for s in SEVERITIES if sev[s])
        bits.append(f"The most serious open problem is rated <strong>{esc(sev_label(ctx.style, worst).lower())}</strong> ({esc(plain.SEV_PLAIN.get(worst, '').rstrip('.').lower())}). "
                    "The list below puts the most important first.")
    elif findings:
        bits.append("No real problem is open right now.")
    return "<p class=\"lede\">" + " ".join(bits) + "</p>"


def top_problems(ctx: Ctx, limit: int = 5) -> str:
    """The most important open problems in plain words, each linking to its full card."""
    real = [f for f in ctx.model.get("findings", []) if f.get("status", "candidate") in OPEN]
    real.sort(key=lambda f: (f.get("status", "candidate") not in statuses("real"), sev_rank(f["severity"]), f["id"]))
    if not real:
        return ""
    lis = "".join(
        f'<li><span class="pill" style="background:{ctx.sev_colour(f["severity"])}">{esc(sev_label(ctx.style, f["severity"]))}</span> '
        f'<a href="#{esc(f["id"])}">{esc(finding_text(f, ctx))}</a> '
        f'<span class="muted">({esc(status_style(ctx.style, f.get("status", "candidate"))["label"].lower())})</span></li>'
        for f in real[:limit])
    more = f'<p class="muted">{len(real) - limit} more open: see Findings, below.</p>' if len(real) > limit else ""
    return f'<h3>The most important problems, in plain words</h3><ol class="top">{lis}</ol>{more}'


def glossary() -> str:
    return ('<details class="gloss"><summary>Words used in this report</summary><dl class="plain">'
            + "".join(f'<dt id="term-{esc(k.replace(" ", "-"))}">{esc(k.capitalize())}</dt><dd>{esc(v)}</dd>' for k, v in plain.GLOSSARY.items())
            + "</dl></details>")


def overview(ctx: Ctx) -> str:
    model, style = ctx.model, ctx.style
    findings = model.get("findings", [])
    cov = model.get("coverage", {})
    files, frags = cov.get("files", 0), cov.get("fragments", 0)
    pct = min(100, int(100 * frags / files)) if files else 0
    layers = Counter(m["layer"] for m in model["machines"])
    cards = [
        f'<div class="card"><div class="big">{frags}/{files}</div><div>files modelled</div>'
        f'<div class="bar"><span style="width:{pct}%"></span></div></div>',
        f'<div class="card"><div class="big">{len(model["machines"])}</div><div>machines (pictures)</div>'
        f'<div class="muted">{sum(len(m["states"]) for m in model["machines"])} stages · '
        f'{sum(len(m["transitions"]) for m in model["machines"])} paths</div></div>',
    ]
    for layer, info in style["layers"].items():
        cards.append(f'<div class="card" style="border-top:4px solid {info["colour"]};border-radius:0 0 10px 10px">'
                     f'<div class="big">{layers.get(layer, 0)}</div><div>{esc(info["label"])} machines</div></div>')
    cards.append(render_deploy.overview_card(ctx))
    open_f = [f for f in findings if f.get("status", "candidate") in OPEN]
    cat_cards = []
    for cat, label in style["categories"].items():
        mine = [f for f in open_f if f["category"] == cat]
        sev = Counter(f["severity"] for f in mine)
        segs = "".join(f'<span style="width:{100 * sev[s] / len(mine):.1f}%;background:{ctx.sev_colour(s)}" title="{sev[s]} {s}"></span>'
                       for s in SEVERITIES if sev[s]) if mine else ""
        words = ", ".join(f"{sev[s]} {s}" for s in SEVERITIES if sev[s]) or "none open"
        cat_cards.append(f'<a class="card" href="#working"><div class="big">{len(mine)}</div><div>{esc(label)}'
                         f'<span class="sr"> open findings</span></div><div class="sevbar" aria-hidden="true">{segs}</div>'
                         f'<div class="muted">{esc(words)}</div></a>')
    status = Counter(f.get("status", "candidate") for f in findings)
    status_line = " ".join(f'<span class="pill" style="background:{status_style(style, s)["colour"]}">{status[s]} {esc(status_style(style, s)["label"].lower())}</span>'
                           for s in [*style["status"], *sorted(set(status) - set(style["status"]))] if status[s])
    sev_legend = "".join(f'<li><span class="pill" style="background:{v["colour"]}">{esc(v["label"])}</span> {esc(plain.SEV_PLAIN.get(k, ""))}</li>'
                         for k, v in style["severity"].items())
    problems = model.get("problems", [])
    prob = f'<p class="warnline">{len(problems)} build problem(s): see Full view.</p>' if problems else ""
    return (f'<section id="overview"><h2>Overview</h2>{lede(ctx)}{top_problems(ctx)}<div class="cards">{"".join(cards)}</div>'
            f'<h3>Open findings by kind</h3><div class="cards">{"".join(cat_cards)}</div>'
            f'<p>{status_line or "No findings."}</p><h3>What the colours mean</h3><ul class="legend sevkey">{sev_legend}</ul>{prob}{glossary()}</section>')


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
    """The findings, by kind. Open ones lead; fixed-and-gone and ruled-out ones sit in collapsed groups at Full only."""
    findings = ctx.model.get("findings", [])
    out = ['<section id="working"><h2>Findings</h2>'
           '<p class="muted lvl-w">One issue at a time, worst first. Each is complete in itself: what is wrong, why it matters, '
           'where in the code, a drawing of just the part of the state machine involved, the steps that lead to it, what to do and how sure we are. '
           'Ruled-out findings and ones already fixed are at the end, in the Full view.</p>']
    # One list, worst first, each issue numbered and complete in itself: read top to bottom, no jumping about.
    order = {s: i for i, s in enumerate(("confirmed", "reopened", "needs_decision", "uncertain", "candidate", "fixed"))}
    live = sorted((f for f in findings if f.get("status", "candidate") not in DONE),
                  key=lambda f: (order.get(f.get("status", "candidate"), 9), sev_rank(f["severity"]), f["id"]))
    out.append(f'<h3 class="lvl-w">Open issues, worst first ({len(live)})</h3><ol class="issues lvl-w">' + "".join(f'<li>{finding_card(f, ctx, n)}</li>' for n, f in enumerate(live, 1)) + "</ol>"
               if live else '<p class="muted lvl-w">No open findings.</p>')
    for cat, label in ctx.style["categories"].items():
        mine = [f for f in findings if f["category"] == cat]
        out.append(f'<div class="cat" id="cat-{cat}">')
        for status, title, blurb in (("rejected", "Ruled out", "checked against the code and found not to be real problems"),
                                     ("resolved", "Fixed and gone", "were real and are no longer in the code")):
            grp = [f for f in mine if f.get("status") == status]
            if grp:
                out.append(f'<details class="ruled-out lvl-f"><summary>{esc(label)}: {title.lower()} ({len(grp)}), {blurb}</summary>'
                           + "".join(finding_card(f, ctx) for f in grp) + "</details>")
        out.append("</div>")
    out.append("</section>")
    return "".join(out)


def machine_section(m: dict[str, Any], ctx: Ctx) -> str:
    layer = ctx.style["layers"].get(m["layer"], {"colour": FALLBACK, "label": m["layer"]})
    svg = layout_svg(m, ctx)
    files = ", ".join(f"<code>{esc(f)}</code>" for f in m.get("files", [])[:8]) or '<span class="muted">derived</span>'
    rows = []
    for n, t in enumerate(m["transitions"], 1):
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
        rows.append(f'<tr{mark} data-n="{n}"><td>{n}</td><td><code>{esc(t["from"])}</code></td><td><code>{esc(t.get("channel", "internal"))}:{esc(t["event"])}</code>'
                    f'{"<br><span class=muted>" + esc(t["guard"]) + "</span>" if t.get("guard") else ""}</td>'
                    f'<td><code>{esc(t["to"])}</code></td><td>{esc(", ".join(t.get("sources", [])))}</td>'
                    f'<td>{esc(" ".join(flags))}</td><td>{ctx.links(t.get("evidence", []), 2)}</td></tr>')
    table = (f'<table><caption class="sr">Technical table of the paths of {esc(m["id"])}</caption><thead><tr><th>No.</th><th>From</th><th>Event / guard</th><th>To</th><th>Source</th><th>Flags</th><th>Evidence</th></tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table>') if rows else '<p class="muted">No paths.</p>'
    fs = ctx.by_machine.get(m["id"], [])
    flist = ("<h5 class=\"pl\">Findings about this machine</h5><ul>" + "".join(
        f'<li class="{"done" if f.get("status") in DONE else ""}"><span class="pill" style="background:{ctx.sev_colour(f["severity"])}">{esc(sev_label(ctx.style, f["severity"]))}</span> '
        f'<a href="#{esc(f["id"])}">{esc(finding_text(f, ctx))}</a> '
        f'<span class="muted">({esc(status_style(ctx.style, f.get("status", "candidate"))["label"].lower())})</span></li>' for f in fs) + "</ul>") if fs else ""
    if svg:
        fallback = f'<div class="diagram" role="group" tabindex="0" aria-label="Picture of {esc(plain.machine_title(m))}, scrolls sideways">{svg}</div>'
    elif m["states"]:
        why = (f'it has {len(m["transitions"])} paths, too many to draw so you can tell the arrows apart' if too_busy(m, ctx)
               else f'it has {len(m["states"])} stages, too many to draw')
        fallback = f'<p class="warnline">No picture: {why}. The list of paths below says the same in words.</p>'
    else:
        fallback = ""
    if m["states"] and len(m["transitions"]) <= ctx.style["diagram"].get("viewer_max_edges", 160):
        drawing = viewer_host(viewer_data(m, ctx), ctx.host_id("v-" + ctx.anchor(m["id"])), fallback, "")
    else:
        drawing = fallback
    internal = f' <span class="pill ghost">{term("internal helper")}</span>' if m.get("kind") == "function" and plain.is_internal(m["id"]) else ""
    text = " ".join([plain.machine_title(m), m["id"], plain.summary_of(m, ctx.model)]).lower()
    return (f'<section class="machine lvl-f" id="{ctx.anchor(m["id"])}" data-mid="{esc(m["id"])}" aria-labelledby="{ctx.anchor(m["id"])}-h" data-text="{esc(text)}">'
            f'<h4 id="{ctx.anchor(m["id"])}-h"><span class="pill" style="background:{layer["colour"]}">{esc(layer["label"])}</span> '
            f'{esc(plain.machine_title(m))}{internal}</h4>'
            f'<p class="msum">{md(plain.summary_of(m, ctx.model))}</p><p class="mstart"><strong>What starts it:</strong> {md(plain.starts_text(m, ctx.model))}</p>'
            f'<p class="muted tech">Name in the code <code>{esc(m["id"])}</code> · {esc(plain.KIND_PLAIN.get(m["kind"], m["kind"]))} · '
            f'part “{esc(m.get("component", ""))}”{" · meant to run for ever" if m.get("long_lived") else ""} · files: {files}</p>'
            f'{drawing}{wording_note(m, ctx)}{normal_list(m)}{paths_list(m, ctx)}{flist}'
            f'<details><summary>Technical table: {len(m["transitions"])} paths of {esc(plain.machine_title(m))}</summary>{table}</details></section>')


def full(ctx: Ctx, paths: dict[str, Path]) -> str:
    model, style = ctx.model, ctx.style
    border = {"thick": "3px solid", "dashed": "2px dashed", "double": "4px double", "solid": "2px solid"}
    outline_words = {"thick": " (a thicker outline)", "dashed": " (a dashed outline)", "double": " (a double outline)"}

    def how(kind: str) -> str:
        k = style["state_kinds"].get(kind, {})
        return outline_words.get(k.get("outline", "solid"), " (red)" if kind == "error" else "")
    kinds = " ".join(f'<span class="sw" style="background:{v["fill"]};border:{border[v.get("outline", "solid")]} {v["stroke"]};color:{v["text"]}">{esc(v["label"])}</span>'
                     for v in style["state_kinds"].values())
    legend = ('<div class="lvl-f howto"><h3>How to read a picture</h3><ul>'
              f'<li><strong>Boxes are stages</strong>: situations the part can be in. The outline and fill say what kind: {kinds}. '
              f'In words: <em>Initial</em> is where it starts{how("initial")}, <em>Waiting</em> is waiting for something{how("wait")}, '
              f'<em>Terminal</em> is finished{how("terminal")}, <em>Error</em> is something went wrong{how("error")}, and any other stage has a plain outline.</li>'
              '<li><strong>A small dot</strong> to the left of a box marks where it starts.</li>'
              '<li><strong>Arrows are paths</strong>: a move from one stage to another. Each has a <strong>number in a circle</strong>; '
              'the numbered list under the picture says in words, “From this stage, if this is true, it goes to that stage.” '
              'An arrow that goes round below or beside the boxes is a way back, a jump over a column, or a move inside one column: it never runs behind a box.</li>'
              f'<li><span style="color:{style["edges"]["entry"]}"><strong>Purple arrow</strong></span> = a path that something outside the code starts (an entry point). '
              '<strong>Dashed arrow</strong> = guessed, not seen in the code. “Any stage” in a list means the path can happen from wherever it is.</li>'
              '<li><strong>A short framed phrase beside a line</strong> (red where a check is missing, amber where it is too weak) is a note on that path. '
              'Where the note does not fit in clear space there, a <strong>small square marker numbered N1, N2 and so on</strong> stands in for it: '
              'unlike the round path numbers it is square and starts with N. Press it (or the step, in the live drawing) to read the whole note; '
              'with scripts off the list under the picture gives every note in full.</li>'
              '<li><strong>An open problem</strong> is marked by a ▲ with its severity word, an outer ring round the stage, and a coloured arrow; colour is never the only cue. '
              'A <strong>medium, high or critical</strong> problem fills its stage in the severity colour, with white words. '
              'A <strong>low or info</strong> problem stays quiet: the stage keeps its pale fill, with a grey outline and a grey outer ring. '
              'There are no lines without an arrowhead: every line is a path, apart from the dotted lines to the dark boxes described below.</li>'
              '<li><strong>In the live drawing</strong> (when scripts run), stages are <strong>filled rounded boxes</strong> with their names inside. '
              'A box with a <strong>second outline</strong> is an end: no path leaves it. A medium, high or critical problem fills the box in its colour and adds an outer ring; '
              'a low or info one leaves it pale, with a grey outline and outer ring. '
              'Each path is its own line with <strong>its words written along it</strong>; “Numbers only” shows just the numbers. '
              '<strong>Dark boxes</strong> are parts whose inside is not drawn there, named above the box: an <em>outside system</em>, '
              'a <em>sub-process</em> (press it to go to its own drawing), or code that was <em>not read</em>. '
              'Their dotted lines say which paths they touch.</li>'
              '<li>Hover a box or an arrow for a short description.</li></ul></div>')
    out = [f'<section id="full"><h2 class="lvl-f">Machines</h2>{legend}']
    order = list(style["layers"])
    for layer in order:
        ms = [m for m in model["machines"] if m["layer"] == layer]
        if not ms:
            continue
        out.append(f'<h3 class="layerhead lvl-f" style="border-color:{style["layers"][layer]["colour"]}">{esc(style["layers"][layer]["label"])} ({len(ms)})</h3>')
        out.extend(machine_section(m, ctx) for m in ms)
    out.append('<div class="lvl-f">')
    ev_rows = "".join(
        f'<tr><td><code>{esc(k)}</code></td><td>{", ".join(esc(e["machine"]) for e in v["emitters"][:4]) or "<em>none</em>"}</td>'
        f'<td>{", ".join(esc(c["machine"]) for c in v["consumers"][:4]) or "<em>none</em>"}</td></tr>'
        for k, v in model.get("events", {}).items())
    if ev_rows:
        out.append(f'<h2>Events</h2><p class="muted">An event is a message or call one part sends and another receives.</p><table><caption class="sr">Events, who emits them and who consumes them</caption><thead><tr><th>Event</th><th>Emitted by</th><th>Consumed by</th></tr></thead><tbody>{ev_rows}</tbody></table>')
    if model.get("problems"):
        out.append("<h2>Build problems</h2><ul>" + "".join(
            f'<li><code>{esc(p["type"])}</code> {esc(p.get("file") or p.get("machine") or p.get("target") or "")}: {esc(p.get("detail", ""))}</li>'
            for p in model["problems"]) + "</ul>")
    rows = "".join(f"<tr><td>{esc(role)}</td><td><code>{esc(p.name)}</code></td><td>{desc}</td></tr>" for role, p, desc in [
        ("source", paths["source"], "The model and findings. The only member that is edited, and only by statemap."),
        ("report", paths["report"], "This page. Derived; regenerate with <code>statemap render</code>."),
        ("style", paths["style"], "Colours and diagram sizes. Edit this to change the look."),
        ("tasks", paths["tasks"], "Confirmed findings as an action list. Derived; regenerate with <code>statemap tasks</code>."),
        ("views", paths["views"], "Each finding's drawing as data, for the results server. Derived; regenerate with <code>statemap render</code>."),
    ])
    out.append(f'<h2>Bundle</h2><table><caption class="sr">The files of this bundle</caption><thead><tr><th>Role</th><th>File</th><th>What it is</th></tr></thead><tbody>{rows}</tbody></table></div></section>')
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
HL = "#0B57D0"  # a path being walked or explained, on the drawing (3:1 against it)
PROBLEM = "#A32D2D"  # the step where the problem is, on the drawing (4.5:1 against it)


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
html{scroll-padding-top:7rem}
[hidden]{display:none!important}
a:focus-visible,summary:focus-visible,main:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible,.diagram:focus-visible,article:focus-visible,section:focus-visible,.cat:focus-visible,details:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
#alt-o:focus-visible~nav label[for=alt-o],#alt-w:focus-visible~nav label[for=alt-w],#alt-f:focus-visible~nav label[for=alt-f]{outline:3px solid var(--focus);outline-offset:2px}
.banner{background:var(--banner-bg);color:var(--banner-fg);padding:6px 16px;font-size:13px}
header,main{max-width:1200px;margin:0 auto;padding:0 20px}header{max-width:none;padding:0}header .wrap{max-width:1200px;margin:0 auto;padding:0 20px}
main{display:block;overflow-wrap:anywhere}header{overflow-wrap:anywhere}main:focus{outline:none}
h1{font-weight:600;margin:18px 0 4px}h2{margin-top:28px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3.kind{border-left:6px solid;padding-left:8px}
.alt{position:absolute;opacity:0}
nav.alts{position:sticky;top:0;z-index:20;background:var(--bg);border-bottom:1px solid var(--rule);margin:0;padding:8px 20px}
nav.alts .in{max-width:1160px;margin:0 auto;display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center}
nav.alts .views{display:flex;gap:8px}
nav.alts label{border:1px solid var(--line);border-radius:20px;padding:5px 14px;cursor:pointer;min-height:28px;display:inline-block}
ul.toc{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:2px 6px;font-size:14px}
ul.toc a{display:inline-block;padding:4px 8px;min-height:28px;border-radius:6px}
.tools{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:flex-end;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:12px 0}
.tools label,.tools legend{font-size:13px;display:block}.tools fieldset{border:0;margin:0;padding:0}.tools fieldset label{display:inline-block;margin-right:10px;padding:2px 0}
.tools input[type=search],.tools select{font:inherit;min-height:32px;padding:3px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
.tools input[type=checkbox]{width:18px;height:18px;vertical-align:-3px;margin-right:4px}
.tools button{font:inherit;min-height:32px;padding:3px 12px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);cursor:pointer}
.tools .live{flex-basis:100%;margin:0;font-size:13px}
details.chk{margin:4px 0 2px;font-size:14px}details.chk summary{cursor:pointer;min-height:24px;color:var(--focus)}
.tick{border:0;margin:6px 0;padding:0}.tick label{display:inline-block;margin-right:10px;padding:2px 0}.tick input{width:18px;height:18px;vertical-align:-3px;margin-right:4px}
.cnd[role=button]{cursor:pointer;text-decoration:underline dotted;text-underline-offset:3px}.cgrp>summary{cursor:pointer;font-weight:600;min-height:24px}.grp{font-weight:600}.codeline{font-family:ui-monospace,Menlo,monospace;font-size:13px;overflow-wrap:anywhere}
.conds{margin:4px 0 2px;font-size:14px}.conds ul{margin:2px 0 2px 20px;padding:0}.code-names{font-size:12px}.wnote{font-size:13px}
#alt-o:checked~nav label[for=alt-o],#alt-w:checked~nav label[for=alt-w],#alt-f:checked~nav label[for=alt-f]{background:var(--fg);color:var(--bg)}
#alt-o:checked~main .lvl-w,#alt-o:checked~main .lvl-f,#alt-w:checked~main .lvl-f{display:none}
#alt-o:checked~main .done,#alt-w:checked~main .done{display:none}
#full:target .lvl-f,#working:target .lvl-w:not(.done),main .lvl-w:target,main .lvl-f:target,main .cat:target .lvl-w:not(.done),main .ruled-out:has(:target){display:block!important}
.cards{display:flex;flex-wrap:wrap;gap:10px}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:150px;text-decoration:none}
.big{font-size:26px;font-weight:600}.bar,.sevbar{height:6px;background:var(--rule);border-radius:3px;overflow:hidden;display:flex;margin-top:6px}
.bar span{background:var(--ok)}.sevbar span{display:block;height:100%}
.pill{display:inline-block;color:#fff;border-radius:10px;padding:0 8px;font-size:12px}.pill.ghost{background:none;color:var(--fg);border:1px solid var(--fg)}
.finding{border:1px solid var(--line);border-left:5px solid var(--muted);border-radius:0 8px 8px 0;padding:8px 12px;margin:8px 0;background:var(--card)}
SEVBORDERS
.finding p{margin:4px 0}.evs{font-size:13px}.ev{margin-right:8px}
.fwhat{font-size:17px;line-height:1.35;margin:8px 0 6px}.finding.ruled .fwhat{font-size:15px;font-weight:500}
dl.plain{margin:6px 0}dl.plain dt{font-weight:600;margin-top:6px}dl.plain dd{margin:0 0 0 0}
.finding.ruled{border-style:dashed;border-left-width:3px;background:none;font-size:14px}
.tech{font-size:12.5px;color:var(--muted);border-top:1px solid var(--rule);margin-top:8px;padding-top:4px}.tech p{margin:3px 0}.tl{font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.lede{font-size:17px;max-width:70ch}ol.top{padding-left:22px}ol.top li{margin:6px 0}ul.sevkey{list-style:none;padding:0}ul.sevkey li{margin:3px 0}
.gloss,.howto{margin:10px 0}.gloss summary,.ruled-out>summary{cursor:pointer;font-weight:600}.ruled-out{margin:10px 0;border:1px dashed var(--line);border-radius:8px;padding:6px 10px}
.msum{font-size:16px;margin:4px 0}.mstart{margin:4px 0}.machine .tech{border:0;margin:2px 0;padding:0}.pl{font-size:15px;margin:12px 0 2px}.keyline{font-size:13px;margin:0 0 4px}
ol.paths{margin:4px 0 8px;padding-left:34px}ol.paths li{margin:4px 0}.cat{margin-top:6px}
.warnline{color:var(--warn)}.legend{font-size:13px}.sw{border:1px solid;border-radius:4px;padding:0 6px;margin-right:4px}
.machine{border-top:1px solid var(--rule);padding-top:6px;margin-top:14px}.machine h4{margin:6px 0}.layerhead{border-left:5px solid;padding-left:8px}
.diagram{overflow-x:auto;padding:6px}svg.sm{max-width:none;font-family:FONT}.nl{font-size:12px}
.notes-list{font-size:13px;margin:4px 0 8px;padding-left:20px}svg.sm .note text{fill:DIAGRAMTEXT}svg.sm .note a:focus-visible rect{stroke-width:3}
.el{font-size:11px;fill:DIAGRAMTEXT}.en{font-size:10px;font-weight:700;fill:DIAGRAMTEXT}.fl{font-size:10px;font-weight:700}
.star{font-size:13px}table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
th,td{border-bottom:1px solid var(--rule);text-align:left;padding:4px 6px;vertical-align:top}
.opps{margin-top:34px;border:2px dashed OPPACCENT;border-radius:12px;padding:4px 18px 12px}
.opps h2{border-bottom-color:OPPACCENT}.opp-card{border-top:4px solid OPPACCENT;border-radius:0 0 10px 10px}
.opp{border:1px dashed OPPACCENT;border-radius:8px;padding:8px 12px;margin:8px 0}.opp p{margin:4px 0}.opp ul{margin:4px 0}
.plans{margin-top:34px;border:2px dotted PLANACCENT;border-radius:12px;padding:4px 18px 12px}
.plans h2{border-bottom-color:PLANACCENT}.plan-card{border-top:4px solid PLANACCENT;border-radius:0 0 10px 10px}
.plan{border:1px dotted PLANACCENT;border-radius:8px;padding:8px 12px;margin:8px 0}.milestone{margin:6px 0 10px}
.milestone p,.design{margin:4px 0}
dfn.term{font-style:normal;border-bottom:1px dotted currentColor}
.tm[role=button]{border-bottom:1px dotted currentColor;cursor:pointer;border-radius:2px}.tm[role=button]:hover{background:var(--bg)}
.tm[role=button]:focus-visible{outline:3px solid var(--focus);outline-offset:1px}.tm[aria-expanded=true]{background:var(--bg);border-bottom-style:solid}
.tm-x{display:block;margin:6px 0 10px;padding:7px 11px;border-left:3px solid var(--line);background:var(--bg);border-radius:0 6px 6px 0;font-size:14px;font-weight:400;line-height:1.45}
.tm-x .tm-head,.tm-x .tm-line{display:block}.tm-x .tm-line+.tm-line{margin-top:3px}
.tm-src{display:inline-block;padding:0 7px;border:1px solid var(--line);border-radius:9px;font-size:11.5px;font-weight:400;color:var(--muted);vertical-align:1px}
details.words-here{margin:8px 0 2px;font-size:14px}details.words-here>summary{cursor:pointer;color:var(--muted)}
details.words-here dl{margin:6px 0 0}details.words-here dt{font-weight:600;margin-top:6px}details.words-here dd{margin:2px 0 0 14px}details.words-here dd p{margin:2px 0}
ol.issues{list-style:none;padding:0;margin:0}ol.issues>li{margin:0 0 22px}.fnum{color:var(--muted);font-weight:700;margin-right:4px}.walk-in{margin:10px 0;padding:8px 10px;border:1px solid var(--rule);border-radius:8px;background:var(--bg)}.walk-in h5{margin:0 0 6px;font-size:15px}.focus{margin:0 0 8px}.focus figcaption{font-size:13px;color:var(--muted);margin-bottom:4px}.concern{font-size:13px;margin:6px 0 0}details.tech summary{cursor:pointer}.walk{margin:8px 0}.walk summary{cursor:pointer;font-weight:600}.walk .problem,.wsteps .problem{font-weight:600}
details.how{margin:8px 0 0}details.how>summary{cursor:pointer;font-weight:600}details.how h6{margin:8px 0 4px;font-size:14px}.how-src{font-size:13px;margin:4px 0}.how-o{margin:0 0 6px}ol.how-steps{margin:0;padding-left:22px}ol.how-steps>li{margin:0 0 8px}ol.how-steps>li>p{margin:0 0 2px}ol.how-steps li.gap>p{font-weight:600}ol.how-steps dl.plain{margin:0}
ol.how-chain{padding-left:22px}ol.how-chain li{margin:0 0 6px}ol.how-chain .linkish{vertical-align:top}.ctx .linkish{font:inherit;text-align:left;padding:0;border:0;background:none;color:var(--focus);text-decoration:underline;cursor:pointer}.how-gap{color:#9A5B00;font-weight:600}
.tools button,.ctx button,button.walk-btn,button.flow-btn,button.why-btn{font:inherit;min-height:32px;padding:3px 12px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);cursor:pointer}
button.walk-btn{margin-left:8px;font-size:13px}button.why-btn{min-height:28px;padding:0 8px;font-size:12px;margin-left:6px}button.flow-btn{font-size:13px;min-height:28px}
.ctx{position:fixed;z-index:60;right:12px;bottom:12px;width:min(400px,calc(100vw - 24px));max-height:calc(100vh - 24px);overflow:auto;background:var(--card);color:var(--fg);border:2px solid var(--line);border-radius:12px;padding:8px 14px 10px;box-shadow:0 4px 18px rgba(0,0,0,.28)}
.ctx[hidden]{display:none}.ctx h2{font-size:18px;margin:6px 0;border:0;padding:0}.ctx h3{font-size:15px;margin:10px 0 2px}.ctx-head{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}
.ctx ul,.ctx ol{margin:4px 0;padding-left:20px}.ctx-foot{font-size:12px;margin:8px 0 0}.ctx-acts{display:flex;gap:6px;flex:none}.ctx .ctx-grip,.ctx .ctx-min{display:none}
.wsteps li[aria-current=step]{background:var(--rule);border-radius:4px}
@media (max-width:640px){nav.alts{position:static}html{scroll-padding-top:1rem}}
@media (min-width:1100px){body.ctx-open{padding-right:430px}}
@media (max-width:1099px){.ctx{left:12px;right:12px;width:auto;max-height:55vh}body.ctx-open{padding-bottom:58vh}}
@media (max-width:639.98px),(pointer:coarse){
 html .ctx,html .smv .ctx.ctx-in-view{position:fixed;z-index:70;left:0;right:0;top:auto;bottom:0;width:auto;min-height:0;height:50vh;max-height:none;border-radius:14px 14px 0 0;border-width:2px 0 0;padding:0 14px 10px;overflow:auto}
 html .smv.smv-flowing .ctx.ctx-in-view{bottom:0}
 html body .ctx[data-sheet=min],html .smv .ctx.ctx-in-view[data-sheet=min]{height:64px;overflow:hidden}
 html body .ctx[data-sheet=full],html .smv .ctx.ctx-in-view[data-sheet=full]{height:calc(100vh - 8px);height:calc(100dvh - 8px)}
 .ctx .ctx-grip{display:block;position:sticky;top:0;z-index:1;width:calc(100% + 28px);min-height:26px;margin:0 -14px 2px;padding:0;border:0;border-radius:0;background:var(--card);cursor:ns-resize;touch-action:none}
 .ctx .ctx-grip::before{content:"";display:block;width:44px;height:5px;margin:0 auto;border-radius:3px;background:var(--line)}
 .ctx .ctx-min{display:inline-block}
 body.ctx-open{padding-bottom:52vh}
}
svg.js-i g.node,svg.js-i g.edge{cursor:pointer}g.node:focus-visible,g.edge:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
svg.sm .hl-done path{stroke:HLCOL!important;stroke-width:2.6!important}svg.sm .hl-now path{stroke:HLCOL!important;stroke-width:3.6!important}
svg.sm .hl-problem path{stroke:PROBLEMCOL!important;stroke-width:3.8!important}
svg.sm path.hit{stroke:transparent!important}svg.sm .edge-row.hl-done>rect,svg.sm .edge-row.hl-now>rect{fill:HLCOL!important}svg.sm .edge-row.hl-problem>rect{fill:PROBLEMCOL!important}svg.sm .edge.hl-done circle,svg.sm .edge.hl-now circle{stroke:HLCOL!important;stroke-width:2.6!important}svg.sm .edge.hl-problem circle{stroke:PROBLEMCOL!important;stroke-width:3!important}
svg.sm .node.hl-done rect,svg.sm .node.hl-now rect{stroke:HLCOL!important;stroke-width:3!important}svg.sm .node.hl-problem rect{stroke:PROBLEMCOL!important;stroke-width:3.5!important}
svg.sm .node.hl-done rect.hl-ring,svg.sm .node.hl-now rect.hl-ring{stroke:HLCOL!important;stroke-width:3!important}svg.sm .node.hl-problem rect.hl-ring{stroke:PROBLEMCOL!important;stroke-width:3.5!important}svg.sm .node.hl-done rect.body,svg.sm .node.hl-now rect.body{stroke:HLCOL!important;stroke-width:3.5!important}svg.sm .node.hl-problem rect.body{stroke:PROBLEMCOL!important;stroke-width:3.5!important}
svg.sm .node.hl-done circle.hl-ring,svg.sm .node.hl-now circle.hl-ring{stroke:HLCOL!important;stroke-width:3!important}svg.sm .node.hl-problem circle.hl-ring{stroke:PROBLEMCOL!important;stroke-width:3.5!important}svg.sm .node.hl-done circle.body,svg.sm .node.hl-now circle.body{stroke:HLCOL!important;stroke-width:3.5!important}svg.sm .node.hl-problem circle.body{stroke:PROBLEMCOL!important;stroke-width:3.5!important}svg.sm .edge-row.hl-done text.w,svg.sm .edge-row.hl-now text.w{fill:HLCOL!important;font-weight:600}svg.sm .edge-row.hl-problem text.w{fill:PROBLEMCOL!important;font-weight:600}
li.hl-done,li.hl-now,li.hl-problem,tr.hl-done,tr.hl-now,tr.hl-problem{border-left:4px solid var(--focus);background:var(--rule)}
a.hl-ev{outline:3px solid var(--focus);outline-offset:2px;background:var(--rule)}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
@media print{
 :root{LIGHTVARS}
 body{font-size:11pt;background:#fff;color:#000}.skip,nav.alts{display:none}.done,.tools,.ctx,.walk-btn,.flow-btn,.why-btn{display:none}
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 .finding,.machine,.card,.opp,tr,svg{break-inside:avoid}.diagram{overflow:visible}
 a{text-decoration:underline}.ev:after{content:""}
 details>*{display:block}
}
"""


# Progressive enhancement only. The page is complete without it: every finding, machine and path is in the HTML,
# the altitudes are CSS radios, <details> and the contents list work natively. The script adds a filter bar,
# expand/collapse all, and makes a link into a part hidden at this altitude open that part. Inline: no CDN, no network.
JS = """(function(){
'use strict';
var d=document,main=d.getElementById('main');
if(!main||!d.querySelectorAll||!main.classList){return;}
function all(sel,root){return Array.prototype.slice.call((root||d).querySelectorAll(sel));}
function shown(el){return !!(el.offsetWidth||el.offsetHeight||el.getClientRects().length);}
function altitude(id){var r=d.getElementById(id);if(r){r.checked=true;}}
function reveal(el){
  var p=el;
  while(p&&p!==main){if(p.hidden){p.hidden=false;}if(p.tagName==='DETAILS'){p.open=true;}p=p.parentNode;}
  if(!shown(el)){altitude('alt-f');}
}
function go(id){
  var el=id&&d.getElementById(id);
  if(!el){return;}
  if(id==='working'&&d.getElementById('alt-o').checked){altitude('alt-w');}
  if(id==='full'&&!d.getElementById('alt-f').checked){altitude('alt-f');}
  reveal(el);
  if(!el.hasAttribute('tabindex')){el.setAttribute('tabindex','-1');}
  el.scrollIntoView();
  try{el.focus({preventScroll:true});}catch(e){el.focus();}
}
function fromHash(){var h=location.hash;if(h.length>1){try{go(decodeURIComponent(h.slice(1)));}catch(e){}}}
d.addEventListener('click',function(e){
  var a=e.target.closest?e.target.closest('a[href^="#"]'):null;
  if(a&&a.getAttribute('href').length>1){var id=a.getAttribute('href').slice(1);setTimeout(function(){go(id);},0);}
});
window.addEventListener('hashchange',fromHash);

var items=all('.finding,.machine');
var bar=d.createElement('div');
bar.className='tools';bar.id='tools';bar.setAttribute('role','search');bar.setAttribute('aria-label','Filter the findings and machines');
bar.innerHTML=
 '<div><label for="q">Search findings and machines</label><input type="search" id="q" autocomplete="off"></div>'+
 '<fieldset><legend>Show severity</legend>'+
 ['critical','high','medium','low','info'].map(function(s){return '<label><input type="checkbox" class="sv" value="'+s+'" checked>'+s.charAt(0).toUpperCase()+s.slice(1)+'</label>';}).join('')+
 '</fieldset>'+
 '<div><label for="grp">Status</label><select id="grp"><option value="all">All</option><option value="real">Real problems</option>'+
 '<option value="pending">Not checked yet, or not sure</option><option value="ruled">Ruled out (false alarms)</option><option value="fixed">Fixed</option></select></div>'+
 '<div><button type="button" id="expand">Expand all</button> <button type="button" id="collapse">Collapse all</button></div>'+
 '<p class="live" id="live" role="status" aria-live="polite"></p>';
main.insertBefore(bar,main.firstChild);
var q=d.getElementById('q'),grp=d.getElementById('grp'),live=d.getElementById('live'),sv=all('.sv',bar);
function apply(){
  var text=q.value.trim().toLowerCase(),g=grp.value,on={},nf=0,tf=0,nm=0,tm=0;
  sv.forEach(function(c){on[c.value]=c.checked;});
  items.forEach(function(el){
    var f=el.classList.contains('finding'),ok=true;
    if(text&&(el.getAttribute('data-text')||'').indexOf(text)<0){ok=false;}
    if(f){
      if(!on[el.getAttribute('data-sev')]){ok=false;}
      if(g!=='all'&&el.getAttribute('data-group')!==g){ok=false;}
      tf++;if(ok){nf++;}
    }else{tm++;if(ok){nm++;}}
    el.hidden=!ok;
  });
  if(g==='ruled'||g==='fixed'){
    all('.ruled-out',main).forEach(function(x){x.open=true;});
    altitude('alt-f');
  }
  var filtering=text||g!=='all'||sv.some(function(c){return !c.checked;});
  live.textContent=filtering?nf+' of '+tf+' findings and '+nm+' of '+tm+' machines match. Some may sit in a view that is not showing: switch to Full to see all of them.':'';
}
q.addEventListener('input',apply);grp.addEventListener('change',apply);
sv.forEach(function(c){c.addEventListener('change',apply);});
q.addEventListener('keydown',function(e){if(e.key==='Escape'&&q.value){q.value='';apply();}});
function setAll(open){
  all('details',main).forEach(function(x){x.open=open;});
  live.textContent=open?'All sections expanded.':'All sections collapsed.';
}
d.getElementById('expand').addEventListener('click',function(){setAll(true);});
d.getElementById('collapse').addEventListener('click',function(){setAll(false);});
/* ---- explanations on click, and the flow ---- */
var DATA={machines:{},findings:{},terms:{}};
try{DATA=JSON.parse(d.getElementById('sm-data').textContent);}catch(e){}
var motion=window.matchMedia?window.matchMedia('(prefers-reduced-motion: reduce)'):{matches:false};
function mk(tag,text,cls){var e=d.createElement(tag);if(text){e.textContent=text;}if(cls){e.className=cls;}return e;}
function ul(items){var u=mk('ul');items.forEach(function(t){u.appendChild(mk('li',t));});return u;}
function esc1(x){return String(x).split('"').join('');}
function sec(mid){return d.querySelector('[data-mid="'+esc1(mid)+'"]');}
var panel=mk('aside','','ctx');panel.id='ctx';panel.hidden=true;
panel.setAttribute('role','complementary');panel.setAttribute('aria-labelledby','ctx-h');
panel.innerHTML='<button type="button" class="ctx-grip" id="ctx-grip" aria-label="Height of this explanation: drag, or press to step between small, half and full height"></button>'+
 '<div class="ctx-head"><h2 id="ctx-h" tabindex="-1"></h2><span class="ctx-acts"><button type="button" id="ctx-min" class="ctx-min" aria-expanded="true">Minimise</button>'+
 '<button type="button" id="ctx-x">Close</button></span></div>'+
 '<div id="ctx-body"></div>'+
 '<p class="muted ctx-foot">Press Escape to close this box.</p>';
d.body.appendChild(panel);
var pH=d.getElementById('ctx-h'),pB=d.getElementById('ctx-body'),grip=d.getElementById('ctx-grip'),pMin=d.getElementById('ctx-min');
var cur=null,flowScope=null,lastTrigger=null,hlEv=[];
function flowing(){return !!(window.SMV&&SMV.flowActive&&SMV.flowActive());}
function clearHL(keepEv){
  all('.hl-done,.hl-now,.hl-problem').forEach(function(e){e.classList.remove('hl-done','hl-now','hl-problem');});
  if(!keepEv){hlEv.forEach(function(e){e.classList.remove('hl-ev');});hlEv=[];}
}
/* On a phone the explanation is a sheet from the bottom: small, half or full height, by dragging its grip or pressing it. */
function sheet(s){
  panel.setAttribute('data-sheet',s);panel.style.height='';
  pMin.textContent=s==='min'?'Open':'Minimise';pMin.setAttribute('aria-expanded',s==='min'?'false':'true');
}
var sheetDrag=null,sheetSkip=false;
grip.addEventListener('pointerdown',function(e){sheetDrag={id:e.pointerId,y:e.clientY,moved:false};try{grip.setPointerCapture(e.pointerId);}catch(x){}});
grip.addEventListener('pointermove',function(e){
  if(!sheetDrag||sheetDrag.id!==e.pointerId){return;}
  if(Math.abs(e.clientY-sheetDrag.y)>4){sheetDrag.moved=true;}
  if(sheetDrag.moved){panel.style.height=Math.max(56,Math.min(window.innerHeight-8,window.innerHeight-e.clientY))+'px';}
});
function sheetUp(e){
  if(!sheetDrag||sheetDrag.id!==e.pointerId){return;}
  var moved=sheetDrag.moved,H=window.innerHeight,h=H-e.clientY;sheetDrag=null;
  if(moved){sheetSkip=true;sheet(h<H*0.3?'min':h>H*0.75?'full':'half');}
}
grip.addEventListener('pointerup',sheetUp);grip.addEventListener('pointercancel',sheetUp);
grip.addEventListener('click',function(){
  if(sheetSkip){sheetSkip=false;return;}
  var s=panel.getAttribute('data-sheet');sheet(s==='min'?'half':s==='half'?'full':'min');
});
pMin.addEventListener('click',function(){sheet(panel.getAttribute('data-sheet')==='min'?'half':'min');});
function openPanel(title,trigger,inWrap){
  var tg=trigger||d.activeElement;if(panel.hidden||!panel.contains(tg)){lastTrigger=tg;}
  // From a flow's step, or in full screen, the explanation opens inside the drawing's view.
  var fh=inWrap||(window.SMV&&SMV.fullHost?SMV.fullHost():null);
  if(fh){if(panel.parentNode!==fh){fh.appendChild(panel);}panel.classList.add('ctx-in-view');panel.setAttribute('data-home',inWrap?'view':'full');d.body.classList.remove('ctx-open');}
  else{panel.classList.remove('ctx-in-view');if(panel.parentNode!==d.body){d.body.appendChild(panel);}d.body.classList.add('ctx-open');}
  if(flowing()){SMV.pauseFlow();}else{clearHL();}  // a flow keeps its marks while one of its parts is explained
  sheet('half');
  pH.textContent=title;pB.textContent='';panel.hidden=false;pH.focus();
}
function closePanel(){
  if(panel.hidden){return;}
  if(!flowing()){clearHL();}
  panel.hidden=true;d.body.classList.remove('ctx-open');
  if(lastTrigger&&d.body.contains(lastTrigger)){try{lastTrigger.focus();}catch(e){}}
}
d.getElementById('ctx-x').addEventListener('click',closePanel);
d.addEventListener('keydown',function(e){if(e.key==='Escape'&&!panel.hidden){closePanel();e.preventDefault();}});

function stateBody(m,sid){
  var x=m.ex[sid];
  pB.appendChild(mk('p',x.what));pB.appendChild(mk('h3','How it gets here'));pB.appendChild(ul(x.before));
  pB.appendChild(mk('h3','What happens next'));pB.appendChild(ul(x.next));
  pB.appendChild(mk('p','Part of: '+m.title,'muted'));
}
function edgeBody(m,t){
  pB.appendChild(mk('p',t.s));
  pB.appendChild(mk('h3','How it gets to '+(t.f==='*'?'this point':'“'+(m.ex[t.f]?m.ex[t.f].title:t.f)+'”')));
  pB.appendChild(ul(t.f==='*'?['This path can happen from any stage.']:(m.ex[t.f]?m.ex[t.f].before:['This stage is not declared in the code.'])));
  pB.appendChild(mk('h3','What happens next, from “'+(m.ex[t.t]?m.ex[t.t].title:t.t)+'”'));pB.appendChild(ul(m.ex[t.t]?m.ex[t.t].next:['This stage is not declared in the code.']));
}
function explainState(mid,sid,trigger){
  var s=sec(mid),m=s&&DATA.machines[s.id];if(!m||!m.ex[sid]){return;}
  openPanel('Stage: '+m.ex[sid].title,trigger);stateBody(m,sid);
}
function explainEdge(mid,n,trigger,at){
  var s=sec(mid),m=s&&DATA.machines[s.id];if(!m){return;}
  var t=m.tr.filter(function(x){return x.n===+n;})[0];if(!t){return;}
  openPanel('Path '+n,trigger);edgeBody(m,t);
  if(!flowing()){mark({m:mid,n:+n,state:t.t},'hl-now',at);}
}
function explainCond(mid,n,el){
  var s=sec(mid),m=s&&DATA.machines[s.id],t=m&&m.tr.filter(function(x){return x.n===+n;})[0];if(!t){return;}
  openPanel('A condition on path '+n,el);
  pB.appendChild(mk('p',el.textContent));
  pB.appendChild(mk('h3','How the code says it'));
  pB.appendChild(mk('p',el.getAttribute('data-code'),'codeline'));
  pB.appendChild(mk('h3','Where the code does this'));
  if(t.ev.length){var u=mk('ul');t.ev.forEach(function(e){var li=mk('li'),a=mk('a',e.t);a.href=e.h;li.appendChild(a);u.appendChild(li);});pB.appendChild(u);}
  else{pB.appendChild(mk('p','No evidence line was recorded.'));}
  pB.appendChild(mk('p','This is one part of path '+n+': '+t.s,'muted'));
}
function explainTerm(key,trigger){
  var def=DATA.terms[key];if(!def){return;}
  openPanel(key.charAt(0).toUpperCase()+key.slice(1),trigger);pB.appendChild(mk('p',def));
  var g=d.getElementById('term-'+key.split(' ').join('-'));
  if(g){var a=mk('a','See all the words used in this report');a.href='#term-'+key.split(' ').join('-');
    a.addEventListener('click',function(){var p=g.closest('details');if(p){p.open=true;}});pB.appendChild(a);}
}
// Where a step is drawn: in the card or section the flow was started from if it has that machine, else its own section.
function where(step){
  if(!step||!step.m){return null;}
  var h=flowScope&&flowScope.querySelector('[data-fmid="'+esc1(step.m)+'"]');
  return h||sec(step.m);
}
function hostOf(r){return r?(r.classList.contains('smv-host')?r:r.querySelector('.smv-host')):null;}
function mark(step,cls,at){
  var s=at||where(step);if(!s){return;}
  if(window.SMV){(s.classList.contains('smv-host')?[s]:all('.smv-host',s)).forEach(function(h){SMV.ensure(h);});}
  if(step.n){all('[data-n="'+step.n+'"],[data-ns~="'+step.n+'"]',s).forEach(function(e){e.classList.add(cls);});}
  if(step.state){all('.node',s).forEach(function(g){if(g.getAttribute('data-state')===step.state){g.classList.add(cls);}});}
}
// Mark the steps so far (the last one as now, or as the problem), with each one's section revealed before its drawing is built;
// or, for the whole flow, every step at once. The viewer moves along them; this page only marks.
function draw(i,whole){
  if(!cur){return;}
  clearHL(true);
  for(var q=0;q<=i;q++){var sq=where(cur.steps[q]);if(sq){reveal(sq);}}
  for(var k=0;k<=i;k++){var st=cur.steps[k];mark(st,st.problem&&(whole||k===i)?'hl-problem':(whole||k===i?'hl-now':'hl-done'));}
  var step=cur.steps[whole?0:i],s=where(step);
  if(s&&!hostOf(s)){s.scrollIntoView({behavior:motion.matches?'auto':'smooth',block:'center'});}  // no drawing to play in: bring the words into view
  if(cur.list){all('li',cur.list).forEach(function(li,j){if(!whole&&j===i){li.setAttribute('aria-current','step');}else{li.removeAttribute('aria-current');}});}
  hlEv.forEach(function(e){e.classList.add('hl-ev');});
}
function explainStep(i,el,wrap){
  if(!cur||!cur.steps[i]){return;}
  var st=cur.steps[i],s=st.m?sec(st.m):null,m=s&&DATA.machines[s.id];
  openPanel('Step '+(i+1)+' of '+cur.steps.length,el,wrap);
  var t=m&&st.n?m.tr.filter(function(x){return x.n===+st.n;})[0]:null;
  // A plain step says no more than its path does; a problem step adds only the problem, as the path's own sentence follows.
  var cap=String(st.caption||''),k=t?cap.indexOf('The problem:'):-1;if(k>0){cap=cap.slice(k);}
  if(st.problem||!t){pB.appendChild(mk('p',cap,'fwhat'));}
  if(t){edgeBody(m,t);}else if(m&&st.state&&m.ex[st.state]){stateBody(m,st.state);}
}
// A flow plays inside the drawing (see the viewer): it opens on the whole flow moving, and this page says what each step marks.
// How this happens: the overall account, as a short numbered chain whose items go to their step.
function howCard(){return cur&&cur.scope?cur.scope.querySelector('details.how'):null;}
function overview(trigger,wrap){
  var mc=cur&&cur.mech;if(!mc){return;}
  var dt=howCard();if(dt){dt.open=true;}  // the card's own account opens too, for reading on after the flow
  openPanel('How this happens',trigger,wrap);
  pB.appendChild(mk('p',mc.o.join(' ')));
  pB.appendChild(mk('h3','Step by step'));
  var ol=mk('ol','','how-chain');
  cur.steps.forEach(function(st,i){
    var s=mc.steps[String(i+1)],li=mk('li'),b=mk('button',String(st.caption||'').replace(/^Step \\d+\\.\\s*/,''),'linkish');
    b.type='button';b.setAttribute('aria-label','Go to step '+(i+1)+': '+b.textContent);
    b.addEventListener('click',function(){closePanel();SMV.flowTo(i,true);});
    li.appendChild(b);
    if(s&&s.gap!=='none'){li.appendChild(mk('span',' '+s.line.replace(/[.!?\\s]+$/,'')+'.','how-gap'));}
    if(s&&!s.own){li.appendChild(mk('span',' '+s.src,'muted'));}
    ol.appendChild(li);
  });
  pB.appendChild(ol);
  pB.appendChild(mk('p',mc.src,'muted'));
}
function startWalk(title,steps,scope,trigger,evidenceEls,mech){
  if(!window.SMV||!SMV.flow||!steps.length){return;}
  SMV.stopFlow();closePanel();
  flowScope=scope;cur={steps:steps,list:scope?scope.querySelector('ol.wsteps'):null,mech:mech||null,scope:scope};
  hlEv=evidenceEls||[];
  SMV.flow({title:title,steps:steps,trigger:trigger,
    hostFor:function(i){return hostOf(where(steps[i]));},
    show:function(i,whole){draw(i,whole);},
    explain:explainStep,
    mech:mech?function(i){return mech.steps[String(i+1)]||null;}:null,
    overview:mech?overview:null,
    opened:function(){var dt=howCard();if(dt){dt.open=true;}},
    clear:function(){if(cur&&cur.list){all('li',cur.list).forEach(function(li){li.removeAttribute('aria-current');});}cur=null;flowScope=null;clearHL();}});
}

function explainFinding(fid,trigger){
  var f=DATA.findings[fid];if(!f){return;}
  var card=d.getElementById(fid),evs=card?all('a.ev',card):[];
  if(!f.ruled&&f.steps.length){startWalk('How this happens',f.steps,card,trigger,evs,f.mech);return;}
  openPanel('Finding',trigger);
  pB.appendChild(mk('p',f.h,'fwhat'));
  if(f.ruled){pB.appendChild(mk('p','Ruled out: '+f.reason));}
  else{
    [['Why it matters',f.why],['If it is not fixed',f.impact],['What to do',f.todo],['How sure we are',f.sure]].forEach(function(r){
      pB.appendChild(mk('h3',r[0]));pB.appendChild(mk('p',r[1]));});
  }
  if(f.ev.length){
    pB.appendChild(mk('h3','Where in the code'));var u=mk('ul');
    f.ev.forEach(function(e){var li=mk('li'),a=mk('a',e.t);a.href=e.h;li.appendChild(a);u.appendChild(li);});pB.appendChild(u);
  }
  hlEv=evs;hlEv.forEach(function(e){e.classList.add('hl-ev');});
}
function normalFlow(mid,trigger){
  var s=sec(mid),m=s&&DATA.machines[s.id];if(!m||!m.normal.length){return;}
  startWalk('Normal flow: '+m.title,m.normal,s,trigger,[]);
}
// What a drawing's own "Show the flow" control plays: the problem's steps in a finding's card, the normal flow in a machine's section.
window.SMV_HOOKS={flowFor:function(host){
  var card=host.closest('article.finding'),f=card&&DATA.findings[card.id];
  if(f&&!f.ruled&&f.steps.length){return function(t){explainFinding(card.id,t);};}
  var ms=host.closest('.machine'),m=ms&&DATA.machines[ms.id];
  if(m&&m.normal.length){return function(t){normalFlow(ms.getAttribute('data-mid'),t);};}
  return null;
}};

/* ---- make the drawings, lists, cards and words clickable ---- */
all('svg.sm').forEach(function(svg){
  var m=svg.closest('.machine');if(!m){return;}
  svg.setAttribute('role','group');svg.classList.add('js-i');
  all('g.node,g.edge',svg).forEach(function(g){
    var t=g.querySelector('title');
    g.setAttribute('tabindex','0');g.setAttribute('role','button');
    g.setAttribute('aria-label',(t?t.textContent:'')+'. Press Enter for an explanation.');
  });
});
d.addEventListener('click',function(e){
  var t=e.target;if(!t.closest){return;}
  var tm=t.closest('.tm[aria-controls]');if(tm){openTerm(tm);return;}
  var g=t.closest('g.node,g.edge-row,g.edge'),dfn=t.closest('dfn.term'),w=t.closest('button.walk-btn'),nf=t.closest('button.flow-btn'),ex=t.closest('button.why-btn');
  if(g){var m=g.closest('[data-mid],[data-fmid]'),mid=m&&(m.getAttribute('data-mid')||m.getAttribute('data-fmid'));
    if(g.classList.contains('node')){explainState(mid,g.getAttribute('data-state'),g);}else{explainEdge(mid,g.getAttribute('data-n'),g,m);}return;}
  if(dfn){explainTerm(dfn.getAttribute('data-term'),dfn);return;}
  if(w){explainFinding(w.getAttribute('data-f'),w);return;}
  if(nf){normalFlow(nf.getAttribute('data-m'),nf);return;}
  if(ex){var mm=ex.closest('.machine');explainEdge(mm.getAttribute('data-mid'),ex.getAttribute('data-n'),ex);}
});
d.addEventListener('keydown',function(e){
  if(e.key!=='Enter'&&e.key!==' '){return;}
  var t=e.target;if(!t.closest){return;}
  var g=t.closest('g.node,g.edge-row,g.edge'),dfn=t.closest('dfn.term'),tm=t.closest('.tm[aria-controls]');
  if(tm){e.preventDefault();openTerm(tm);return;}
  if(g||dfn){e.preventDefault();(g||dfn).dispatchEvent(new MouseEvent('click',{bubbles:true}));}
});
// A word in an issue card a reader may not know: pressing it opens its meaning right under its sentence, in the text
// (not over it); pressing it again closes it. The meaning comes from the card's own "Words used here" list.
var tmSeq=0;
function openTerm(t){
  var x=d.getElementById(t.getAttribute('aria-controls'));if(!x){return;}
  var on=t.getAttribute('aria-expanded')!=='true';
  x.hidden=!on;t.setAttribute('aria-expanded',on?'true':'false');
}
all('article.finding .tm[data-tm]').forEach(function(t){
  var src=d.getElementById(t.getAttribute('data-tm')),dd=src&&src.nextElementSibling;if(!dd){return;}
  var x=mk('span',null,'tm-x');x.id=t.getAttribute('data-tm')+'-open'+(++tmSeq);x.hidden=true;
  var head=mk('span',null,'tm-head');head.appendChild(mk('strong',src.firstChild.textContent.trim()));
  var lab=src.querySelector('.tm-src');if(lab){head.appendChild(d.createTextNode(' '));head.appendChild(lab.cloneNode(true));}
  x.appendChild(head);
  all('p',dd).forEach(function(p){var line=mk('span',null,'tm-line '+p.className);Array.prototype.forEach.call(p.childNodes,function(n){line.appendChild(n.cloneNode(true));});x.appendChild(line);});
  var blk=t.closest('p,dd,li,h4')||t.parentNode;
  if(blk.tagName==='H4'){blk.parentNode.insertBefore(x,blk.nextSibling);}else{blk.appendChild(x);}
  t.setAttribute('role','button');t.setAttribute('tabindex','0');t.setAttribute('aria-expanded','false');t.setAttribute('aria-controls',x.id);
  t.title='What “'+t.textContent+'” means';
});
all('dfn.term').forEach(function(x){x.setAttribute('tabindex','0');x.setAttribute('role','button');
  x.setAttribute('aria-label',x.textContent+': press Enter for the meaning');});
all('article.finding').forEach(function(a){
  var fh=a.querySelector('.fh');if(!fh||!DATA.findings[a.id]){return;}
  var b=mk('button',DATA.findings[a.id].ruled?'Why it was ruled out':'Show how this happens','walk-btn');
  b.type='button';b.setAttribute('data-f',a.id);fh.appendChild(b);
});
all('.machine').forEach(function(m){
  var data=DATA.machines[m.id];
  if(data&&data.normal.length){
    var b=mk('button','Show the normal flow','flow-btn');b.type='button';b.setAttribute('data-m',m.getAttribute('data-mid'));
    var after=m.querySelector('.mstart');if(after){after.appendChild(d.createTextNode(' '));after.appendChild(b);}
  }
  all('ol.paths li[data-n]',m).forEach(function(li){
    var b=mk('button','Explain','why-btn');b.type='button';b.setAttribute('data-n',li.getAttribute('data-n'));
    b.setAttribute('aria-label','Explain path '+li.getAttribute('data-n'));li.appendChild(d.createTextNode(' '));li.appendChild(b);
    all('.cnd[data-code]',li).forEach(function(c){
      c.setAttribute('role','button');c.setAttribute('tabindex','0');
      c.setAttribute('aria-label','Show the code behind: '+c.textContent);
      var go=function(){explainCond(m.getAttribute('data-mid'),c.getAttribute('data-n'),c);};
      c.addEventListener('click',go);
      c.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();go();}});
    });
  });
});
/* "Check this": a tick that stays in this browser only (localStorage). Nothing is sent anywhere. */
var CK='statemap-checks:'+location.pathname,marks={};
try{marks=JSON.parse(localStorage.getItem(CK)||'{}')||{};}catch(e){marks={};}
function keep(){try{localStorage.setItem(CK,JSON.stringify(marks));}catch(e){}}
var chks=all('details.chk'),ckn=mk('p','','live'),ckc=0;
ckn.id='chk-count';ckn.setAttribute('role','status');ckn.setAttribute('aria-live','polite');bar.appendChild(ckn);
function recount(){
  var n=0,r=0,w=0;
  chks.forEach(function(k){var v=marks[k.getAttribute('data-key')];if(v){n++;if(v==='right'){r++;}else{w++;}}});
  ckn.textContent='Checked '+n+' of '+chks.length+' paths: '+r+' look right, '+w+' look wrong. Your ticks stay in this browser only.';
}
chks.forEach(function(det){
  var key=det.getAttribute('data-key'),sum=det.querySelector('summary'),id='ck'+(ckc++);
  var fs=d.createElement('fieldset');fs.className='tick';
  var pn=(det.closest('li')||{getAttribute:function(){return '';}}).getAttribute('data-n'),pl=pn?' path '+pn:' this path';
  fs.innerHTML='<legend>Does'+pl+' look right to you?</legend>'+
   '<label><input type="radio" name="'+id+'" value="right"> Looks right</label> '+
   '<label><input type="radio" name="'+id+'" value="wrong"> Looks wrong</label> '+
   '<button type="button" class="clr" aria-label="Clear my tick for'+pl+'">Clear</button>';
  det.appendChild(fs);
  function show(){
    var v=marks[key];all('input',fs).forEach(function(i){i.checked=(i.value===v);});
    sum.textContent='Check this'+(v?' (you marked it: looks '+v+')':'');
  }
  all('input',fs).forEach(function(i){i.addEventListener('change',function(){marks[key]=i.value;keep();show();recount();});});
  fs.querySelector('.clr').addEventListener('click',function(){delete marks[key];keep();show();recount();});
  show();
});
recount();
fromHash();
})();"""


def _with_defaults(style: dict[str, Any]) -> dict[str, Any]:
    """A bundle's sidecar may predate a key (a new category, say): fill it from the default style."""
    def merge(mine: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
        out = dict(mine)
        for k, v in base.items():
            if k not in out:
                out[k] = v
            elif isinstance(v, dict) and isinstance(out[k], dict):
                out[k] = merge(out[k], v)  # a key added inside a kind (its outline, say) is filled too
        return out
    return merge(style, read_json(STYLE_FILE))


def render(model: dict[str, Any], out: Path, link_template: str) -> Path:
    paths = bundle_paths(out, model["bundle"])
    if not paths["style"].exists():
        shutil.copyfile(STYLE_FILE, paths["style"])
    style = _with_defaults(read_json(paths["style"]))
    inventory = None
    inv_path = out / "inventory.json"
    if inv_path.exists():
        try:
            loaded = read_json(inv_path)
            inventory = loaded.get("files") if isinstance(loaded, dict) and isinstance(loaded.get("files"), list) else None
        except (OSError, ValueError):
            warn("inventory.json could not be read: the drawings show no boxes for code that was not read")
    ctx = Ctx(model, style, link_template, inventory)
    sev_borders = "".join(f".sev-{k}{{border-left-color:{v['colour']}}}" for k, v in style["severity"].items())
    css = CSS.replace("FONT", style["font"]).replace("MONO", style["mono"]).replace("SEVBORDERS", sev_borders)
    css = css.replace("OPPACCENT", style["opportunity"]["accent"]).replace("LIGHTVARS", _vars("light")).replace("DARKVARS", _vars("dark"))
    css = css.replace("HLCOL", HL).replace("PROBLEMCOL", PROBLEM).replace("DIAGRAMBG", DIAGRAM_BG).replace("DIAGRAMTEXT", DIAGRAM_TEXT)
    css = css.replace("PLANACCENT", style["planned"]["accent"])
    ex = style["exposure"]
    css = css + render_deploy.CSS.replace("EXGROUND", ex["ground"]).replace("EXTEXT", ex["text"]).replace("EXLINE", ex["line"])
    title = f"statemap · {model['bundle']}"
    body = f"{delta_section(ctx, out)}{overview(ctx)}{mission_section(ctx)}{working(ctx)}{render_deploy.section(ctx)}{opportunities_section(ctx)}{planned_section(ctx)}{full(ctx, paths)}"
    # Every section is a named region: its h2 names it.
    body = re.sub(r'<section id="([\w-]+)"((?: class="[^"]*")?)><h2((?: class="[^"]*")?)>', r'<section id="\1"\2 aria-labelledby="h-\1"><h2 id="h-\1"\3>', body)
    body = body.replace("<th>", '<th scope="col">')
    toc = "".join(f'<li><a href="#{i}">{esc(label)}</a></li>' for i, label in (
        ("delta", "Since last scan"), ("overview", "Overview"), ("mission", "Mission"), ("working", "Findings"),
        ("exposure", "Exposure map"), ("opportunities", "Ideas"), ("planned", "Planned features"), ("full", "Machines")) if f'id="{i}"' in body)
    page = (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="bundle" content="{esc(model["bundle"])}"><meta name="bundle_role" content="report">'
        f'<meta name="generator" content="statemap"><title>{esc(title)}</title><style>{css}{VIEWER_CSS}</style></head><body>'
        '<a class="skip" href="#main">Skip to the report</a>'
        f'<header><div class="banner">Generated by statemap from <code>{esc(paths["source"].name)}</code> on {esc(now_iso())}. '
        'Do not hand-edit: change the source or the style sidecar and run <code>statemap render</code>.</div>'
        f'<div class="wrap"><h1>{esc(model["bundle"])}: layered state machine review</h1>'
        f'<p class="muted">Repo <code>{esc(model["repo"])}</code> · model built {esc(model.get("generated", ""))}</p></div></header>'
        '<input type="radio" name="alt" id="alt-o" class="alt" aria-label="Overview altitude">'
        '<input type="radio" name="alt" id="alt-w" class="alt" aria-label="Working altitude" checked>'
        '<input type="radio" name="alt" id="alt-f" class="alt" aria-label="Full altitude">'
        f'<nav class="alts" aria-label="Report view and contents"><div class="in"><div class="views" role="group" aria-label="Level of detail">'
        '<label for="alt-o">Overview</label><label for="alt-w">Working</label><label for="alt-f">Full</label></div>'
        f'<ul class="toc">{toc}</ul></div></nav>'
        f'<main id="main" tabindex="-1">{body}</main><script type="application/json" id="sm-data">{interaction_data(ctx)}</script><script>{JS}\n{VIEWER_JS}</script></body></html>\n'
    )
    for problem in render_deploy.wording_problems(page):  # fail loudly: a deployment report never claims what the files cannot show
        warn(f"exposure wording: {problem}")
    write_text(paths["report"], page)
    from . import views  # here, not at the top: views reads the drawings' data from this module
    views.write(ctx, paths)
    return paths["report"]
