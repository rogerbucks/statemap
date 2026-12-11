"""A geometric check of the drawing component's layout: runs layout() under node on any number of drawings, in both
directions and both wording modes, and lists every place the drawing rules are broken.

Rules checked (the owner's drawing rules):
- nothing overlaps anything it is not part of: stages (rounded boxes, corner-aware), dark boxes (with the kind word
  above them), word blocks and line segments; a line may touch only its own two ends, and its own words only in the
  gap left for them;
- no text outside its shape: a stage's name on at most three lines inside its box with the padding clear (14px at the
  sides, 10px above and below) and clear of the rounded corners, a dark box's name and purpose inside the box,
  a path's words inside their block;
- no two parallel line segments of different paths closer than 6px;
- the start dot within 80px of the stage it points at;
- every word block within 12px of a drawn part of its own line or arc, measured from what is inked (numbers and
  words, not the block's padding), and its path numbers within 12px too: top to bottom every row of numbers (but
  for an arc several paths share), left to right the nearest;
- a path back into the same stage is a small arc: it rises no more than 20px above the stage's outline;
- no two dark boxes in one drawing's data with the same kind and name (one box per outside part);
- no line jogs across the flow by less than 14px;
- everything on the canvas, every line ending exactly on its shape's outline, every segment level or upright;
- a finishing stage's second outline is drawn 4px inside its body (corner 10px) and a problem's 4px outside it;
- words always read level: nothing in the drawn picture is turned (no rotate, no matrix, no upright writing mode).

Run it on a file of drawings: python3 tests/viewer_geometry.py drawings.json  (a JSON object of name -> drawing data).
"""

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEWER = ROOT / "skill/statemap/scripts/smlib/viewer.js"
NODE = shutil.which("node")
CLEAR = 2.0  # px between unrelated things, at the least
PARALLEL = 6.0  # px between parallel segments of different paths, at the least
START_REACH = 80.0  # px from the start dot to the edge of its stage, at most
OWN_REACH = 12.0  # px from a word block to its own line, at most
RING_RISE = 20.0  # px an arc back into its stage rises above the stage's outline, at most
PAD_X, PAD_Y, LINE_H, TEXT_CLEAR = 14.0, 10.0, 16.0, 4.0  # a stage's padding, its line height, and how far a name stays from a corner's curve
JOG = 14.0  # px: a step across the flow shorter than this reads as a mistake (two 7px rounded corners)

# Text is measured as 7px a character, as in the other layout tests. A very small stand-in for the page's document lets
# draw() build the picture, so what it would put on screen can be checked for turned text.
HARNESS = r"""
global.window = {};
function Node(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.textContent = ''; }
Node.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node.prototype.appendChild = function (n) { this.kids.push(n); return n; };
global.document = { readyState: 'complete', querySelectorAll: function () { return []; },
  createElementNS: function (ns, tag) { return new Node(tag); },
  createElement: function () { return { getContext: function () { return { font: '', measureText: function (t) {
    var px = parseFloat(String(this.font).split(' ')[1]) || 14.5;  // 7px a character; the frame's folded text, under 9px, in proportion
    return { width: t.length * (px < 9 ? 7 * px / 14.5 : 7) };
  } }; } }; } };
require(process.argv[process.argv.length - 1]);
function turned(root) {  // every element of the drawn picture that would turn what it holds
  var out = [];
  (function walk(n, path) {
    var tr = n.attrs.transform || '', st = (n.attrs.style || '') + ' ' + (n.attrs['writing-mode'] || '');
    if (/rotate|matrix|skew/.test(tr) || n.attrs.rotate || /writing-mode|vertical|tb-rl|rotate/.test(st.trim() ? st : '')) {
      out.push(path + '<' + n.tag + (n.attrs['class'] ? '.' + n.attrs['class'] : '') + '> ' + (tr || st.trim() || 'rotate=' + n.attrs.rotate));
    }
    n.kids.forEach(function (k) { walk(k, path + n.tag + '/'); });
  })(root, '');
  return out;
}
function drawnStages(root) {  // each stage's rectangles as drawn: {state id: {class: {x, y, w, h, rx}}}
  var out = {};
  (function walk(n) {
    if (n.attrs['class'] === 'node' && n.attrs['data-state']) {
      var rs = {};
      n.kids.forEach(function (k) {
        if (k.tag === 'rect') {
          rs[k.attrs['class']] = { x: +k.attrs.x, y: +k.attrs.y, w: +k.attrs.width, h: +k.attrs.height, rx: +k.attrs.rx };
        }
      });
      out[n.attrs['data-state']] = rs;
    }
    n.kids.forEach(walk);
  })(root);
  return out;
}
var all = JSON.parse(require('fs').readFileSync(0, 'utf8')), res = {};
function W(t) { return String(t).length * 7; }
Object.keys(all).forEach(function (name) {
  var g = all[name], out = {};
  ['LR', 'TB'].forEach(function (dir) {
    ['full', 'numbers'].forEach(function (labels) {
      var L = window.SMV.layout(g, { dir: dir, labels: labels }), shapes = [], lines = [], words = [];
      var info = g.card ? window.SMV.frameRoute(g, L) : null, tgt = info && info.target, own = [];  // the problem the callout points at, and what is its own
      function label(at, l, owner) {
        // What is inked (numbers and words), in the block's own frame, then turned onto the page as the viewer does.
        var left = Infinity, right = 0, top = Infinity, bottom = 0, badges = [];
        function onPage(px, py) { return [at.x - l.lu / 2 + px, at.y - l.lv / 2 + py]; }
        function rect(x0, y0, x1, y1) {
          var a = onPage(x0, y0), b = onPage(x1, y1);
          return { x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), w: Math.abs(a[0] - b[0]), h: Math.abs(a[1] - b[1]) };
        }
        l.rows.forEach(function (r) {
          var gm = r.link ? { bx: r.x, tx: r.text.map(function () { return r.x; }) } : window.SMV.rowGeom(r, l);
          var lo = r.bw ? gm.bx : Infinity, hi = r.bw ? gm.bx + r.bw : 0;
          r.text.forEach(function (s, i) {
            var w = W(s) + (i ? 0 : (r.tagW || 0));
            if (w) { lo = Math.min(lo, gm.tx[i]); hi = Math.max(hi, gm.tx[i] + w); }
          });
          if (hi > lo) { left = Math.min(left, lo); right = Math.max(right, hi); top = Math.min(top, r.y); bottom = Math.max(bottom, r.y + r.h); }
          if (r.bw) { badges.push(rect(gm.bx, gm.by, gm.bx + r.bw, gm.by + 18)); }
        });
        words.push({ id: 'words of ' + owner, owner: owner, x: at.x - l.w / 2, y: at.y - l.h / 2, w: l.w, h: l.h,
                     lu: l.lu, lv: l.lv, left: left, right: right, bottom: bottom,
                     ink: right > left ? rect(left, top, right, bottom) : null, badges: badges });
      }
      L.edges.forEach(function (e, i) {
        var id = e.e.start ? 'start arrow' : e.e.link || e.e.fail ? 'line "' + e.e.words + '"' : 'path ' + e.e.ns.join('+');
        id += ' #' + i;
        lines.push({ id: id, f: e.f, t: e.t, pts: e.pts, gap: e.gap || null, start: !!e.e.start });
        if (e.labelAt) { label(e.labelAt, e.lab, id); }
        if (tgt && tgt.kind === 'edge' && !e.e.start && !e.e.link && !e.e.fail && (e.e.ns || []).indexOf(tgt.id) >= 0) {
          own.push(id); own.push('words of ' + id);
        }
      });
      L.boxes.forEach(function (b) {
        var it = b.it;
        if (it.kind === 'startdot') {
          shapes.push({ id: it.id, kind: 'dot', cx: b.cx, cy: b.cy, hw: it.R, hh: it.R, rad: it.R, R: it.R });
        } else if (it.kind === 'state') {  // a rounded box: half-sizes and corner radius of its outermost outline
          shapes.push({ id: it.id, kind: 'stage', cx: b.cx, cy: b.cy, hw: it.hw, hh: it.hh, rad: it.orad, bw: it.bw, bh: it.bh,
                        brad: it.rad, lines: it.lines.map(W), sev: !!it.sev, end: !!it.end });
          (it.rings || []).forEach(function (rg, k) {
            var id = 'path ' + rg.e.ns.join('+') + ' back into ' + it.id;
            lines.push({ id: id, f: it.id, t: it.id, pts: rg.pts, gap: rg.gap || null, start: false,
                         shared: labels === 'full' && rg.e.ns.length > 1 });  // one arc for several paths' words
            label(rg.at, rg.lab, id);
            if (tgt && tgt.kind === 'edge' && (rg.e.ns || []).indexOf(tgt.id) >= 0) { own.push(id); own.push('words of ' + id); }
          });
        } else if (it.kind === 'any') {  // the marker for paths from any stage: a small ring, its words beside it
          shapes.push({ id: it.id, kind: 'circle', cx: b.cx, cy: b.cy, hw: it.R, hh: it.R, rad: it.R, R: it.R, lines: [] });
          var cw = it.capW, ch = it.capH;  // never turned: above the ring left to right, beside it top to bottom
          words.push({ id: 'words of the marker for ' + it.forId, owner: it.id, x: it.capAt.x - cw / 2, y: it.capAt.y - ch / 2,
                       w: cw, h: ch, lu: cw, lv: ch, left: 0, right: 0, bottom: 0, ink: null, badges: [] });
        } else if (it.kind === 'bbox') {
          var x = b.cx - it.rw / 2, y = b.cy - it.rh / 2;
          shapes.push({ id: it.id, kind: 'box', x: x, y: y, w: it.rw, h: it.rh, tab: { x: x, y: y - 16, w: it.kindW, h: 14 },
                        text: it.name.map(W).concat(it.purpose.map(W)), textH: it.name.length * 17 + it.purpose.length * 15 });
        }
      });
      var svg = window.SMV.draw(g, L, { uid: 'x', labels: labels });
      // The finding's words round the drawing: laid out for a laptop, a phone and a big screen, and with Technical detail and
      // the first term opened (the text size held, as the viewer does), each also drawn so nothing in it can be turned.
      var frames = [], frameTurned = [], texts = 0;
      if (g.card) {
        [[930, 720], [375, 640], [1500, 1000]].forEach(function (vp, vi) {
          var scaleOf = function (e) { return Math.min(1, vp[0] / e.w, vp[1] / e.h); }, base = null;
          (vi ? [{}] : [{}, { tech: true }, { term: 0 }]).forEach(function (open) {
            if (open.term === 0 && !(g.card.terms || []).length) { return; }
            var fr = window.SMV.frameSolve(g.card, L, scaleOf, { route: info, open: open, lock: base ? base.fs : 0 });
            base = base || fr;
            frames.push({ vp: vp, open: open, fs: fr.fs, arr: fr.arr, s: scaleOf(fr), x0: fr.x0, y0: fr.y0, w: fr.w, h: fr.h, items: fr.items,
                          leader: fr.leader, callout: fr.callout, ring: fr.ring, anchors: fr.anchors, reveals: fr.reveals });
            var fsvg = window.SMV.draw(g, L, { uid: 'x', labels: labels, ext: { x0: fr.x0, y0: fr.y0, w: fr.w, h: fr.h }, frame: fr });
            turned(fsvg).forEach(function (t) { frameTurned.push(t); });
          });
        });
      }
      out[dir + '/' + labels] = { dir: dir, w: L.w, h: L.h, crossings: L.crossings, shapes: shapes, lines: lines, words: words,
                                  turned: turned(svg), drawn: drawnStages(svg), frames: frames, frameTurned: frameTurned,
                                  target: tgt ? { kind: tgt.kind, id: tgt.id, rect: tgt.rect, rad: tgt.rad, own: own, routed: !!info.route } : null };
    });
  });
  res[name] = out;
});
process.stdout.write(JSON.stringify(res));
"""


def lay_out(drawings: dict) -> dict:
    """Every drawing laid out four ways: {name: {"LR/full": geometry, ...}}."""
    done = subprocess.run([NODE, "-e", HARNESS, str(VIEWER)], input=json.dumps(drawings), capture_output=True, text=True,
                          timeout=600)
    if done.returncode:
        raise RuntimeError(done.stderr)
    return json.loads(done.stdout)


# ---------- geometry ----------

def rect_gap(a: dict, b: dict) -> float:
    """Distance between two rectangles; negative when they overlap."""
    dx = max(a["x"] - (b["x"] + b["w"]), b["x"] - (a["x"] + a["w"]))
    dy = max(a["y"] - (b["y"] + b["h"]), b["y"] - (a["y"] + a["h"]))
    if dx < 0 and dy < 0:
        return max(dx, dy)
    return math.hypot(max(dx, 0), max(dy, 0))


def point_rect(px: float, py: float, r: dict) -> float:
    dx = max(r["x"] - px, 0, px - r["x"] - r["w"])
    dy = max(r["y"] - py, 0, py - r["y"] - r["h"])
    if dx == 0 and dy == 0:
        return -min(px - r["x"], r["x"] + r["w"] - px, py - r["y"], r["y"] + r["h"] - py)
    return math.hypot(dx, dy)


def is_round(s: dict) -> bool:
    """A stage (rounded box), a marker or the start dot (circles): all are an inner rectangle grown by a corner radius."""
    return s.get("kind", "box") != "box"


def inner(s: dict) -> dict:
    """The rectangle a rounded shape is grown from (a circle's is a point)."""
    return {"x": s["cx"] - (s["hw"] - s["rad"]), "y": s["cy"] - (s["hh"] - s["rad"]), "w": 2 * (s["hw"] - s["rad"]),
            "h": 2 * (s["hh"] - s["rad"])}


def outer(s: dict) -> dict:
    """The rectangle that holds a rounded shape."""
    return {"x": s["cx"] - s["hw"], "y": s["cy"] - s["hh"], "w": 2 * s["hw"], "h": 2 * s["hh"]}


def round_rect(c: dict, r: dict) -> float:
    """Distance from a rounded shape's outline to a rectangle; negative when they overlap."""
    return rect_gap(inner(c), r) - c["rad"]


def round_round(a: dict, b: dict) -> float:
    return rect_gap(inner(a), inner(b)) - a["rad"] - b["rad"]


def point_round(px: float, py: float, s: dict) -> float:
    """Signed distance from a point to a rounded shape's outline: negative inside."""
    return point_rect(px, py, inner(s)) - s["rad"]


def seg_point(p, q, x, y) -> float:
    dx, dy = q[0] - p[0], q[1] - p[1]
    k = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((x - p[0]) * dx + (y - p[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] + k * dx - x, p[1] + k * dy - y)


def seg_rect(p, q, r: dict) -> float:
    """Distance from an axis-aligned segment to a rectangle; negative or zero when it enters it."""
    s = {"x": min(p[0], q[0]), "y": min(p[1], q[1]), "w": abs(p[0] - q[0]), "h": abs(p[1] - q[1])}
    return rect_gap(s, r)


def shape_rects(s: dict) -> list:
    if s["kind"] == "box":
        return [{"x": s["x"], "y": s["y"], "w": s["w"], "h": s["h"]}, s["tab"]]
    return []


def dist_shape_shape(a: dict, b: dict) -> float:
    if is_round(a) and is_round(b):
        return round_round(a, b)
    if a["kind"] == "box" and b["kind"] == "box":
        return min(rect_gap(x, y) for x in shape_rects(a) for y in shape_rects(b))
    c, bx = (a, b) if is_round(a) else (b, a)
    return min(round_rect(c, r) for r in shape_rects(bx))


def dist_shape_rect(s: dict, r: dict) -> float:
    if s["kind"] == "box":
        return min(rect_gap(x, r) for x in shape_rects(s))
    return round_rect(s, r)


def dist_seg_shape(p, q, s: dict) -> float:
    if s["kind"] == "box":
        return min(seg_rect(p, q, r) for r in shape_rects(s))
    return seg_rect(p, q, inner(s)) - s["rad"]


def drawn_pieces(ln: dict) -> list:
    """The segments a line draws, with the gap left for its words taken out."""
    pts, gap = ln["pts"], ln["gap"]
    segs = list(zip(pts, pts[1:]))
    if not gap:
        return segs
    out = []
    for p, q in segs:
        if on(p, q, gap[0]) and on(p, q, gap[1]):
            a, b = (gap[0], gap[1]) if math.dist(p, gap[0]) <= math.dist(p, gap[1]) else (gap[1], gap[0])
            if math.dist(p, a) > 0.01:
                out.append((p, a))
            if math.dist(b, q) > 0.01:
                out.append((b, q))
        else:
            out.append((p, q))
    return out


def on(p, q, x) -> bool:
    return (min(p[0], q[0]) - 0.05 <= x[0] <= max(p[0], q[0]) + 0.05 and min(p[1], q[1]) - 0.05 <= x[1] <= max(p[1], q[1]) + 0.05
            and abs((q[0] - p[0]) * (x[1] - p[1]) - (q[1] - p[1]) * (x[0] - p[0])) < 0.5 * max(1.0, math.dist(p, q)))


def level(p, q) -> bool:
    return abs(p[1] - q[1]) < 0.6


def upright(p, q) -> bool:
    return abs(p[0] - q[0]) < 0.6


def crossings(lines: list) -> int:
    """Places where two lines cross at right angles, away from their ends."""
    segs = [(ln["id"], p, q) for ln in lines for p, q in zip(ln["pts"], ln["pts"][1:])]
    n = 0
    for a in range(len(segs)):
        for b in range(a + 1, len(segs)):
            i, p, q = segs[a]
            j, r, s = segs[b]
            if i == j or level(p, q) == level(r, s):
                continue
            (hp, hq), (vp, vq) = ((p, q), (r, s)) if level(p, q) else ((r, s), (p, q))
            x, y = vp[0], hp[1]
            if min(hp[0], hq[0]) + 1 < x < max(hp[0], hq[0]) - 1 and min(vp[1], vq[1]) + 1 < y < max(vp[1], vq[1]) - 1:
                n += 1
    return n


# ---------- the rules ----------

def seg_seg(p, q, a, b) -> float:
    """Distance between two segments (zero where they cross)."""
    def side(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    d1, d2, d3, d4 = side(p, q, a), side(p, q, b), side(a, b, p), side(a, b, q)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and 0 not in (d1, d2, d3, d4):
        return 0.0
    return min(seg_point(p, q, a[0], a[1]), seg_point(p, q, b[0], b[1]), seg_point(a, b, p[0], p[1]), seg_point(a, b, q[0], q[1]))


FRAME_PAD_MIN = 0.0  # px: every word of the frame stands inside its border
LEADER_END = 1.0  # px: the leader starts on the outline of what it points at and ends on the callout's edge


def inside(r: dict, outer_r: dict, slack: float = 0.5) -> bool:
    return (r["x"] >= outer_r["x"] - slack and r["y"] >= outer_r["y"] - slack
            and r["x"] + r["w"] <= outer_r["x"] + outer_r["w"] + slack and r["y"] + r["h"] <= outer_r["y"] + outer_r["h"] + slack)


def frame_problems(geo: dict, fr: dict) -> list:
    """Every broken rule of one finding's frame (its words, the callout and the leader line), against the machine drawn in `geo`.

    - every word, the callout and the title stand inside the frame's border and nowhere on the machine's own canvas;
    - no two things of the frame overlap, unless one holds the other (words in the callout, words in a term's box);
    - the leader line starts on the outline of the stage or path it points at and ends on the callout, and touches nothing else:
      no stage, dark box, path, path words, nor any of the frame's own words (CLEAR px at the least);
    - where no leader could be routed, the problem is ringed instead, and the ring touches no other stage, path or words;
    - the text is never turned (checked where it is drawn)."""
    out = []
    items = fr["items"]
    border = {"x": fr["x0"], "y": fr["y0"], "w": fr["w"], "h": fr["h"]}
    canvas = {"x": 0, "y": 0, "w": geo["w"], "h": geo["h"]}
    kinds = {it["kind"] for it in items}
    for it in items:
        if not inside(it, border):
            out.append(f"frame {it['kind']} '{it['sec']}' leaves the frame's border")
        if rect_gap(it, canvas) < CLEAR:
            out.append(f"frame {it['kind']} '{it['sec']}' is {rect_gap(it, canvas):.1f}px from the drawing")
    if not inside(fr["callout"], border):
        out.append("the callout leaves the frame's border")
    if rect_gap(fr["callout"], canvas) < CLEAR:
        out.append("the callout is on the drawing")
    holders = ("callout", "popup")  # a callout holds its words, a term's box holds its words (and a callout may hold a term's box)
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            if (a["kind"] in holders and inside(b, a)) or (b["kind"] in holders and inside(a, b)):
                continue
            if rect_gap(a, b) < 0.5:
                out.append(f"frame {a['kind']} '{a['sec']}' overlaps {b['kind']} '{b['sec']}'")
    for it in items:  # a thing inside a callout or a term's box stays inside it
        if it.get("within"):
            box = [c for c in items if c["kind"] == it["within"] and inside(it, c, 0.5)]
            if not box:
                out.append(f"frame {it['kind']} '{it['sec']}' is not inside its {it['within']}")
    tg = geo.get("target")
    lead = fr.get("leader")
    if lead and tg:
        pieces = list(zip(lead, lead[1:]))
        first = lead[0]
        if tg["kind"] == "state":
            st = next(s for s in geo["shapes"] if s["id"] == tg["id"])
            d = abs(point_round(first[0], first[1], st))
            if d > LEADER_END:
                out.append(f"the leader starts {d:.1f}px from the outline of {tg['id']}")
        else:
            r = tg["rect"]
            if rect_gap({"x": first[0], "y": first[1], "w": 0, "h": 0}, r) > LEADER_END:
                out.append("the leader does not start on the path it points at")
        call = fr["callout"]
        end = lead[-1]
        if not (call["x"] - 0.5 <= end[0] <= call["x"] + call["w"] + 0.5 and (abs(end[1] - call["y"]) < 0.5 or abs(end[1] - call["y"] - call["h"]) < 0.5)):
            out.append("the leader does not end on the callout's edge")
        for p, q in pieces:
            if not (level(p, q) or upright(p, q)):
                out.append("a stretch of the leader is neither level nor upright")
            for s in geo["shapes"]:
                if tg["kind"] == "state" and s["id"] == tg["id"]:
                    continue
                d = dist_seg_shape(p, q, s)
                if d < CLEAR:
                    out.append(f"the leader is {d:.1f}px from {s['kind']} {s['id'].replace(chr(0), '')}")
            for w in geo["words"]:
                if w["id"] in tg["own"]:
                    continue
                d = seg_rect(p, q, w)
                if d < CLEAR:
                    out.append(f"the leader is {d:.1f}px from {w['id']}")
            for ln in geo["lines"]:
                if ln["id"] in tg["own"]:
                    continue
                for a, b in drawn_pieces(ln):
                    d = seg_seg(p, q, a, b)
                    if d < CLEAR:
                        out.append(f"the leader is {d:.1f}px from {ln['id']}")
            for it in items:
                if it["kind"] == "callout":
                    continue
                d = seg_rect(p, q, it)
                if d < CLEAR:
                    out.append(f"the leader is {d:.1f}px from frame {it['kind']} '{it['sec']}'")
    ring = fr.get("ring")
    if ring:
        rs = {"id": "ring", "kind": "stage", "cx": ring["x"] + ring["w"] / 2, "cy": ring["y"] + ring["h"] / 2, "hw": ring["w"] / 2, "hh": ring["h"] / 2,
              "rad": min(ring["rx"], ring["h"] / 2, ring["w"] / 2), "bw": ring["w"], "bh": ring["h"], "brad": ring["rx"], "lines": []}
        for s in geo["shapes"]:
            if tg and tg["kind"] == "state" and s["id"] == tg["id"]:
                continue
            d = dist_shape_shape(rs, s)
            if d < CLEAR:
                out.append(f"the ring is {d:.1f}px from {s['kind']} {s['id'].replace(chr(0), '')}")
        for w in geo["words"]:
            if tg and w["id"] in tg["own"]:
                continue
            d = dist_shape_rect(rs, w)
            if d < CLEAR:
                out.append(f"the ring is {d:.1f}px from {w['id']}")
        for ln in geo["lines"]:
            if tg and ln["id"] in tg["own"]:
                continue
            for a, b in drawn_pieces(ln):
                d = dist_seg_shape(a, b, rs)
                if d < CLEAR:
                    out.append(f"the ring is {d:.1f}px from {ln['id']}")
    if not kinds:
        out.append("the frame has no words")
    return out


def problems(geo: dict) -> list:
    """Every broken drawing rule in one laid-out drawing, in words."""
    out = []
    shapes, lines, words = geo["shapes"], geo["lines"], geo["words"]
    by_id = {s["id"]: s for s in shapes}
    nice = {s["id"]: ("start dot" if s["kind"] == "dot" else s["kind"] + " " + s["id"].replace("\u0000", "")) for s in shapes}

    # Shapes and word blocks never meet one another.
    for i, a in enumerate(shapes):
        for b in shapes[i + 1:]:
            d = dist_shape_shape(a, b)
            if d < CLEAR:
                out.append(f"{nice[a['id']]} and {nice[b['id']]} are {d:.1f}px apart")
        for w in words:
            d = dist_shape_rect(a, w)
            if d < CLEAR:
                out.append(f"{w['id']} is {d:.1f}px from {nice[a['id']]}")
    for i, a in enumerate(words):
        for b in words[i + 1:]:
            d = rect_gap(a, b)
            if d < CLEAR:
                out.append(f"{a['id']} and {b['id']} are {d:.1f}px apart")

    # Everything on the canvas.
    for s in shapes:
        rects = shape_rects(s) or [outer(s)]
        for r in rects:
            if r["x"] < -0.5 or r["y"] < -0.5 or r["x"] + r["w"] > geo["w"] + 0.5 or r["y"] + r["h"] > geo["h"] + 0.5:
                out.append(f"{nice[s['id']]} leaves the canvas")
    for w in words:
        if w["x"] < -0.5 or w["y"] < -0.5 or w["x"] + w["w"] > geo["w"] + 0.5 or w["y"] + w["h"] > geo["h"] + 0.5:
            out.append(f"{w['id']} leave the canvas")

    # Text inside its shape.
    for s in shapes:
        if s["kind"] == "stage":
            n = len(s["lines"])
            if n > 3:
                out.append(f"the name of {nice[s['id']]} is on {n} lines")
            if s["bw"] < 104 - 0.01 or s["bh"] < 40 - 0.01:
                out.append(f"{nice[s['id']]} is smaller than 104 x 40")
            if any(w > s["bw"] - 2 * PAD_X + 0.01 for w in s["lines"]) or n * LINE_H > s["bh"] - 2 * PAD_Y + 0.01:
                out.append(f"the name of {nice[s['id']]} is not inside its padding")
            body = {"cx": s["cx"], "cy": s["cy"], "hw": s["bw"] / 2, "hh": s["bh"] / 2, "rad": s["brad"]}
            top = s["cy"] - n * LINE_H / 2
            for k, w in enumerate(s["lines"]):  # each line's four corners stay inside the rounded outline, clear of it
                for x in (s["cx"] - w / 2, s["cx"] + w / 2):
                    for y in (top + k * LINE_H, top + (k + 1) * LINE_H):
                        if point_round(x, y, body) > -TEXT_CLEAR + 0.01:
                            out.append(f"the name of {nice[s['id']]} runs into a corner of its box")
        elif s["kind"] == "box":
            if any(t > s["w"] - 2 * 12 + 0.5 for t in s["text"]) or s["textH"] > s["h"] - 2 * 9 + 0.5:
                out.append(f"the words of {nice[s['id']]} run outside it")
    for sid, rects in (geo.get("drawn") or {}).items():  # the outlines as drawn match the body: inset 4 (corner 10) and outside 4
        s = by_id.get(sid)
        if not s or s["kind"] != "stage":
            continue
        want = {"body": (0, s["brad"])}
        if s["end"]:
            want["end-ring"] = (4, 10)
        if s["sev"]:
            want["sev-ring"] = (-4, s["brad"] + 4)
        for cls, (inset, rx) in want.items():
            r = rects.get(cls)
            exact = r and all(abs(a - b) < 0.06 for a, b in (
                (r["x"], s["cx"] - s["bw"] / 2 + inset), (r["y"], s["cy"] - s["bh"] / 2 + inset),
                (r["w"], s["bw"] - 2 * inset), (r["h"], s["bh"] - 2 * inset), (r["rx"], rx)))
            if not exact:
                out.append(f"the {cls} outline of {nice[sid]} is not drawn {inset}px in from its body with corner {rx:.0f}: {r}")
    for w in words:
        if w["right"] > w["lu"] + 0.5 or w["bottom"] > w["lv"] + 0.5 or w.get("left", 0) < -0.5:
            out.append(f"{w['id']} run outside their block")

    # Lines: on their shapes, square, clear of everything they are not part of.
    for ln in lines:
        pts = ln["pts"]
        if not all(math.isfinite(c) for p in pts for c in p):
            out.append(f"{ln['id']} has a point that is not a number")
            continue
        for end, sid in ((pts[0], ln["f"]), (pts[-1], ln["t"])):
            s = by_id.get(sid)
            if not s:
                out.append(f"{ln['id']} ends at {sid}, which is not drawn")
                continue
            d = point_round(end[0], end[1], s) if is_round(s) else min(abs(point_rect(end[0], end[1], r)) for r in shape_rects(s)[:1])
            if abs(d) > 1:
                out.append(f"{ln['id']} ends {d:.1f}px off {nice[sid]}")
        for p, q in zip(pts, pts[1:]):
            if not (level(p, q) or upright(p, q)):
                out.append(f"{ln['id']} has a slanted segment {p} {q}")
        segs = list(zip(pts, pts[1:]))
        for k in range(1, len(segs) - 1):  # a turn is a clear step, never a jog of a few px
            p, q = segs[k]
            if math.dist(p, q) < JOG - 0.05 and not ln["f"] == ln["t"]:
                out.append(f"{ln['id']} jogs {math.dist(p, q):.1f}px")
        for k, (p, q) in enumerate(segs):
            for s in shapes:
                own = (k == 0 and s["id"] == ln["f"]) or (k == len(segs) - 1 and s["id"] == ln["t"])
                if own:
                    continue
                d = dist_seg_shape(p, q, s)
                if d < CLEAR:
                    out.append(f"{ln['id']} runs {d:.1f}px from {nice[s['id']]}")
        for p, q in drawn_pieces(ln):
            for w in words:
                if w["owner"] == ln["id"]:  # its own words: the line stops at their ends, never runs into them
                    shrunk = {"x": w["x"] + 1, "y": w["y"] + 1, "w": w["w"] - 2, "h": w["h"] - 2}
                    if seg_rect(p, q, shrunk) < 0:
                        out.append(f"{ln['id']} runs into its own words")
                    continue
                d = seg_rect(p, q, w)
                if d < CLEAR:
                    out.append(f"{ln['id']} runs {d:.1f}px from {w['id']}")

    # Parallel segments of different paths keep 6px apart.
    segs = [(ln["id"], p, q) for ln in lines for p, q in drawn_pieces(ln) if math.dist(p, q) > 0.5]
    for a in range(len(segs)):
        for b in range(a + 1, len(segs)):
            i, p, q = segs[a]
            j, r, s = segs[b]
            if i == j:
                continue
            if level(p, q) and level(r, s):
                lo, hi = max(min(p[0], q[0]), min(r[0], s[0])), min(max(p[0], q[0]), max(r[0], s[0]))
                d = abs(p[1] - r[1])
            elif upright(p, q) and upright(r, s):
                lo, hi = max(min(p[1], q[1]), min(r[1], s[1])), min(max(p[1], q[1]), max(r[1], s[1]))
                d = abs(p[0] - r[0])
            else:
                continue
            if hi - lo > 0.5 and d < PARALLEL:
                out.append(f"{i} and {j} run side by side {d:.1f}px apart")

    # Words always read level: nothing in the drawn picture is turned.
    for t in geo.get("turned", []):
        out.append(f"turned text in the picture: {t}")

    # Words sit beside their own line; an arc back into a stage stays small.
    by_line = {ln["id"]: ln for ln in lines}
    for w in words:
        ln = by_line.get(w["owner"])
        if ln:
            pieces = drawn_pieces(ln)
            d = min((seg_rect(p, q, w.get("ink") or w) for p, q in pieces), default=math.inf)
            if d > OWN_REACH:
                out.append(f"{w['id']} are {d:.0f}px from their own line")
            # The number that names each path sits beside its line or arc too. Top to bottom that is every row of
            # numbers in the block (one row per path when words are shown; a row of several numbers when only numbers
            # are). Left to right, and where so many paths back into one stage share an arc that their words stack in
            # one block, only the nearest row is held to it: the rest stack away from it.
            rows = {}
            every = geo.get("dir") == "TB" and not ln.get("shared")
            for b in w.get("badges") or []:
                rows.setdefault(round(b["y"]) if every else 0, []).append(b)
            for y in sorted(rows):
                d = min((seg_rect(p, q, b) for b in rows[y] for p, q in pieces), default=math.inf)
                if d > OWN_REACH:
                    out.append(f"the numbers in {w['id']} are {d:.0f}px from their own line")
                    break
    for ln in lines:
        s = by_id.get(ln["f"])
        if ln["f"] == ln["t"] and s and s["kind"] == "stage":
            rise = max(point_round(p[0], p[1], s) for p in ln["pts"])
            if rise > RING_RISE:
                out.append(f"{ln['id']} rises {rise:.0f}px above its stage")

    # The start dot sits just before its stage.
    for ln in lines:
        if ln["start"]:
            dot, st = by_id.get(ln["f"]), by_id.get(ln["t"])
            if dot and st:
                d = point_round(dot["cx"], dot["cy"], st)
                if d > START_REACH:
                    out.append(f"the start dot is {d:.0f}px from {nice[st['id']]}")
    for t in geo.get("frameTurned", []):
        out.append(f"the frame's words are turned: {t}")
    for fr in geo.get("frames", []):
        out += [f"frame {fr['vp']} {fr['open'] or 'closed'}: {p}" for p in frame_problems(geo, fr)]
    return sorted(set(out))


def data_problems(g: dict) -> list:
    """Rules on a drawing's data: one dark box per outside part, so no two share a kind and a name."""
    seen, out = set(), []
    for b in g.get("boxes", []):
        k = (b.get("kind"), b.get("name"))
        if k in seen:
            out.append(f"two {k[0]} boxes are both called {k[1]!r}")
        seen.add(k)
    return out


def report(drawings: dict) -> dict:
    """{name: {mode: [problems]}} for the drawings that break a rule, and the crossings each has."""
    bad, crossed = {}, {}
    for name, modes in lay_out(drawings).items():
        if data_problems(drawings[name]):
            bad.setdefault(name, {})["data"] = data_problems(drawings[name])
        for mode, geo in modes.items():
            p = problems(geo)
            if p:
                bad.setdefault(name, {})[mode] = p
            c = crossings(geo["lines"])
            if c:
                crossed.setdefault(name, {})[mode] = c
    return {"problems": bad, "crossings": crossed}


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text())
    res = report(data)
    for name, modes in res["problems"].items():
        for mode, ps in modes.items():
            print(f"== {name} {mode}: {len(ps)}")
            for p in ps[: int(sys.argv[2]) if len(sys.argv) > 2 else 8]:
                print("   ", p)
    print("drawings with problems:", len(res["problems"]), "of", len(data))
    print("crossings:", sum(sum(m.values()) for m in res["crossings"].values()), "in", len(res["crossings"]), "drawings")
