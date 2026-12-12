"""The state machine drawing component: its data on the page, and the drawing rules its layout must keep."""

import html
import json
import re
import shutil
import subprocess
import unittest

import viewer_geometry as vg

from helpers import ROOT, gold_out, machine, model, run

VIEWER = ROOT / "skill/statemap/scripts/smlib/viewer.js"
NODE = shutil.which("node")

# Runs the layout outside a browser: text is measured as 7px a character.
HARNESS = r"""
global.window = {};
global.document = { readyState: 'complete', querySelectorAll: function () { return []; },
  createElement: function () { return { getContext: function () { return { font: '', measureText: function (t) { return { width: t.length * 7 }; } }; } }; } };
require(process.argv[process.argv.length - 1]);
var g = JSON.parse(require('fs').readFileSync(0, 'utf8'));
var out = {};
['LR', 'TB'].forEach(function (dir) {
  ['full', 'numbers'].forEach(function (labels) {
    var L = window.SMV.layout(g, { dir: dir, labels: labels });
    var labelsAt = [], lines = [];
    function finite(pts) { return pts.every(function (p) { return isFinite(p[0]) && isFinite(p[1]); }); }
    function lab(at, l, n, owner) {  // the real box the words take on screen (turned, top to bottom)
      labelsAt.push({ x: at.x - l.w / 2, y: at.y - l.h / 2, w: l.w, h: l.h, n: n, owner: owner, lu: l.lu, lv: l.lv });
    }
    L.edges.forEach(function (e, i) {
      var id = 'e' + i;
      lines.push({ id: id, f: e.f, t: e.t, pts: e.pts, gap: e.gap, link: !!e.e.link, ns: e.e.ns, words: e.e.words || null,
                   start: !!e.e.start, finite: finite(e.pts) });
      if (e.labelAt) { lab(e.labelAt, e.lab, e.e.link ? 'link ' + e.e.words : e.e.n, id); }
    });
    var shapes = [];
    L.boxes.forEach(function (b, i) {
      var it = b.it;
      if (it.kind === 'startdot') {
        shapes.push({ id: it.id, kind: 'dot', cx: b.cx, cy: b.cy, hw: it.R, hh: it.R, rad: it.R, R: it.R,
                      x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R });
      } else if (it.kind === 'state') {  // a rounded box: its outermost outline's half-sizes and corner radius, and its body
        shapes.push({ id: it.id, kind: 'stage', cx: b.cx, cy: b.cy, hw: it.hw, hh: it.hh, rad: it.orad, bw: it.bw, bh: it.bh, brad: it.rad,
                      end: it.end, sev: !!it.sev, lines: it.lines.map(function (l) { return l.length * 7; }), nlines: it.lines.length,
                      x: b.cx - it.hw, y: b.cy - it.hh, w: 2 * it.hw, h: 2 * it.hh });
        (it.rings || []).forEach(function (rg, k) {  // a path back into the same stage: its hook and its words
          var id = 'ring' + k + ' of ' + it.id;
          lines.push({ id: id, f: it.id, t: it.id, pts: rg.pts, gap: rg.gap, link: false, ns: rg.e.ns, finite: finite(rg.pts) });
          lab(rg.at, rg.lab, id, id);
        });
      } else if (it.kind === 'any') {  // where paths from any stage start: a small ring and its words
        shapes.push({ id: it.id, kind: 'dot', cx: b.cx, cy: b.cy, hw: it.R, hh: it.R, rad: it.R, R: it.R,
                      x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R });
        labelsAt.push({ x: it.capAt.x - it.capW / 2, y: it.capAt.y - it.capH / 2, w: it.capW, h: it.capH, n: 'from any stage', owner: it.id });
      } else if (it.kind === 'bbox') {
        var x = b.cx - it.rw / 2, y = b.cy - it.rh / 2;
        shapes.push({ id: it.id, kind: 'box', boxKind: it.box.kind, kindWord: it.kindWord, x: x, y: y, w: it.rw, h: it.rh,
                      tab: { x: x, y: y - 16, w: it.kindW, h: 14 }, href: it.box.href || null });
      }
    });
    out[dir + '/' + labels] = { w: L.w, h: L.h, nboxes: L.boxes.length, crossings: L.crossings,
      boxes: shapes.filter(function (s) { return s.kind === 'stage'; }).map(function (s) { return { id: s.id, x: s.x, y: s.y, w: s.w, h: s.h }; }),
      shapes: shapes, labels: labelsAt,
      edges: lines.filter(function (e) { return !e.link && !e.start && e.f !== e.t; }),
      lines: lines };
  });
});
process.stdout.write(JSON.stringify(out));
"""


def graph(states, edges, start=None, boxes=None):
    return {"title": "t", "start": states[:1] if start is None else start, "path": None,
            "states": [{"id": s, "name": s.replace("_", " "), "kind": "normal", "sev": None} for s in states],
            "edges": [{"n": i, "f": f, "t": t, "label": lab, "sentence": lab, "sev": None, "inferred": False}
                      for i, (f, t, lab) in enumerate(edges, 1)],
            "boxes": boxes or []}


def overlap(a, b, gap=0.5):
    return a["x"] < b["x"] + b["w"] - gap and b["x"] < a["x"] + a["w"] - gap and a["y"] < b["y"] + b["h"] - gap and b["y"] < a["y"] + a["h"] - gap


def seg_box(p, q, pad=0.0):
    """The thin box a square line segment takes."""
    return {"x": min(p[0], q[0]) - pad, "y": min(p[1], q[1]) - pad, "w": abs(p[0] - q[0]) + 2 * pad, "h": abs(p[1] - q[1]) + 2 * pad}


def on_seg(p, q, x):
    return min(p[0], q[0]) - 0.05 <= x[0] <= max(p[0], q[0]) + 0.05 and min(p[1], q[1]) - 0.05 <= x[1] <= max(p[1], q[1]) + 0.05


def crossings(lines):
    """Places where two lines cross at right angles, away from their ends."""
    segs = [(i, p, q) for i, ln in enumerate(lines) for p, q in zip(ln["pts"], ln["pts"][1:])]
    n = 0
    for a in range(len(segs)):
        for b in range(a + 1, len(segs)):
            i, p, q = segs[a]
            j, r, s = segs[b]
            if i == j:
                continue
            h1, h2 = abs(p[1] - q[1]) < 0.6, abs(r[1] - s[1]) < 0.6
            if h1 == h2:
                continue
            (hp, hq), (vp, vq) = ((p, q), (r, s)) if h1 else ((r, s), (p, q))
            x, y = vp[0], hp[1]
            if min(hp[0], hq[0]) + 1 < x < max(hp[0], hq[0]) - 1 and min(vp[1], vq[1]) + 1 < y < max(vp[1], vq[1]) - 1:
                n += 1
    return n


@unittest.skipUnless(NODE, "needs node to run the drawing component's layout")
class Layout(unittest.TestCase):
    def lay(self, g):
        done = subprocess.run([NODE, "-e", HARNESS, str(VIEWER)], input=json.dumps(g), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    ADMIN = graph(["idle", "exporting", "cancelling"],
                  [("idle", "exporting", "anyone asks for the order export, with no sign-in check"),
                   ("exporting", "idle", "after all orders are read from the database and sent back"),
                   ("idle", "cancelling", "anyone asks to cancel unpaid orders in bulk, with no sign-in check"),
                   ("cancelling", "idle", "after every unpaid order has been marked cancelled and saved")])
    BUSY = graph([f"s{i}" for i in range(8)],
                 [(f"s{i}", f"s{j}", f"when event {i}{j} happens in the system") for i in range(8) for j in range(8)
                  if i != j and (i * 3 + j) % 4 == 0] + [("s1", "s1", "retry the same step")])
    BOXED = graph(["waiting", "charging", "charged", "failed"],
                  [("waiting", "charging", "a customer pays"), ("charging", "charged", "the bank says yes"),
                   ("charging", "failed", "the bank says no"), ("failed", "waiting", "try again")],
                  boxes=[{"id": "b1", "kind": "outside", "name": "Web clients (HTTP)", "purpose": "sends POST /pay", "in": [1], "out": []},
                         {"id": "b2", "kind": "unread", "name": "payments.gateway", "purpose": "its code is not in the repo", "in": [], "out": [2, 3]},
                         {"id": "b3", "kind": "sub", "name": "Charge job", "purpose": "Takes the money.", "state": "charging",
                          "href": "#m-charge-job", "in": [1], "out": [2, 3]}])

    def check_clean(self, g):
        lays = self.lay(g)
        for mode, lay in lays.items():
            shapes, labels, lines = lay["shapes"], lay["labels"], lay["lines"]
            solid = [dict(s, id="shape " + s["id"]) for s in shapes] + [dict(s["tab"], id="kind word of " + s["id"]) for s in shapes if s["kind"] == "box"]
            for i, a in enumerate(solid):  # stages, boxes and their kind words never overlap one another
                for b in solid[i + 1:]:
                    both_round = vg.is_round(a) and vg.is_round(b)
                    gap = vg.dist_shape_shape(a, b) if both_round else None
                    self.assertFalse(gap < 0.5 if both_round else overlap(a, b), f"{mode}: {a['id']} and {b['id']} overlap")
                for lab in labels:  # a stage is a rounded box: words may sit beside it, inside its square corner
                    hit = vg.round_rect(a, lab) < 0.5 if a.get("kind") in ("stage", "circle", "dot") else overlap(a, lab)
                    self.assertFalse(hit, f"{mode}: the words of {lab['n']} are over {a['id']}")
            for item in solid + labels:  # everything stays on the canvas, so Fit never cuts anything off
                self.assertGreaterEqual(item["x"], -0.5, f"{mode}: {item} leaves the canvas")
                self.assertGreaterEqual(item["y"], -0.5, f"{mode}: {item} leaves the canvas")
                self.assertLessEqual(item["x"] + item["w"], lay["w"] + 0.5, f"{mode}: {item} leaves the canvas")
                self.assertLessEqual(item["y"] + item["h"], lay["h"] + 0.5, f"{mode}: {item} leaves the canvas")
            for i, a in enumerate(labels):
                for b in labels[i + 1:]:
                    self.assertFalse(overlap(a, b), f"{mode}: the words of {a['n']} and {b['n']} overlap")
            by_id = {s["id"]: s for s in shapes}
            for ln in lines:
                self.assertTrue(ln["finite"], f"{mode}: {ln['id']} has a point that is not a number: {ln['pts']}")
                for end, sid in ((ln["pts"][0], ln["f"]), (ln["pts"][-1], ln["t"])):  # every line ends on its shape's edge
                    s = by_id[sid]
                    if s["kind"] in ("stage", "circle", "dot"):
                        dist = vg.point_round(end[0], end[1], s)  # signed: exactly on the outline is zero, corners included
                        self.assertAlmostEqual(dist, 0, delta=1, msg=f"{mode}: {ln['id']} ends off the outline of {sid}: {end}")
                    else:
                        on_side = (abs(end[0] - s["x"]) < 1 or abs(end[0] - s["x"] - s["w"]) < 1) and s["y"] - 1 <= end[1] <= s["y"] + s["h"] + 1
                        on_top = (abs(end[1] - s["y"]) < 1 or abs(end[1] - s["y"] - s["h"]) < 1) and s["x"] - 1 <= end[0] <= s["x"] + s["w"] + 1
                        self.assertTrue(on_side or on_top, f"{mode}: {ln['id']} ends off its box {sid}: {end}")
                for p, q in zip(ln["pts"], ln["pts"][1:]):
                    self.assertTrue(abs(p[0] - q[0]) < 0.6 or abs(p[1] - q[1]) < 0.6, f"{mode}: slanted line segment {p} {q}")
                    for s in shapes:  # a line never runs over a shape it does not belong to
                        if s["id"] in (ln["f"], ln["t"]):
                            continue
                        hit = vg.dist_seg_shape(p, q, s) < -0.5 if s["kind"] in ("stage", "circle", "dot") else overlap(seg_box(p, q), s, 1)
                        self.assertFalse(hit, f"{mode}: {ln['id']} runs over {s['id']}")
                    for lab in labels:  # nor through any words but its own, and those only in the gap left for them
                        own = lab["owner"] == ln["id"]
                        if own and ln["gap"] and on_seg(p, q, ln["gap"][0]) and on_seg(p, q, ln["gap"][1]):
                            continue
                        self.assertFalse(overlap(seg_box(p, q), lab, 1), f"{mode}: {ln['id']} runs through the words of {lab['n']}")
                if ln["gap"]:  # the gap is as long as the words, along the line
                    (gx, gy), (hx, hy) = ln["gap"]
                    lab = next(x for x in labels if x["owner"] == ln["id"])
                    self.assertAlmostEqual(abs(gx - hx) + abs(gy - hy), lab["lu"], delta=1, msg=f"{mode}: {ln['id']}")
            for s in shapes:  # the name fits inside its box: 14px at the sides, 10px above and below, clear of the corners
                if s["kind"] != "stage":
                    continue
                self.assertLessEqual(len(s["lines"]), 3, f"{mode}: {s['id']}")
                self.assertGreaterEqual(s["bw"], 104 - 0.01, f"{mode}: {s['id']} is narrower than 104")
                self.assertGreaterEqual(s["bh"], 40 - 0.01, f"{mode}: {s['id']} is shorter than 40")
                self.assertLessEqual(s["brad"], 14 + 0.01)
                self.assertLessEqual(s["brad"], s["bh"] / 2 + 0.01, "a corner is never more than half the height")
                self.assertLessEqual(len(s["lines"]) * 16, s["bh"] - 20 + 0.01, f"{mode}: the name of {s['id']} is not 10px inside its top and bottom")
                self.assertTrue(all(w <= s["bw"] - 28 + 0.01 for w in s["lines"]), f"{mode}: the name of {s['id']} is not 14px inside its sides")
                self.assertEqual(vg.problems({"w": 1e6, "h": 1e6, "shapes": [s], "lines": [], "words": []}), [], f"{mode}: {s['id']}")
        return lays

    def test_a_small_machine_draws_with_no_crossings_and_nothing_overlapping(self):
        lays = self.check_clean(self.ADMIN)
        for mode, lay in lays.items():
            self.assertEqual(lay["crossings"], 0, mode)
            self.assertEqual(crossings(lay["lines"]), 0, mode)

    # A real drawing (this tool's own check of expectations) where a line carried a hair off its port once lost its end.
    CHECK = graph(["start", "checking", "shape_refused", "passed", "refused"],
                  [("start", "checking", "another part of the tool asks for this check"),
                   ("checking", "shape_refused", "the shape is wrong, it stops and gives those errors"),
                   ("checking", "passed", "no rule was broken"), ("checking", "refused", "at least one rule was broken")])
    for _s, _name in zip(CHECK["states"], ["a record has been handed in", "its rules are being checked",
                                            "stopped early because the shape is wrong", "no problems were found",
                                            "one or more problems were found"]):
        _s["name"] = _name
    for _s in CHECK["states"][2:]:
        _s["end"] = True

    def test_every_point_of_every_line_is_a_number_and_the_start_arrow_is_checked_too(self):
        for mode, lay in self.check_clean(self.CHECK).items():
            self.assertTrue(any(ln["start"] for ln in lay["lines"]), mode)

    def test_a_busy_machine_keeps_words_stages_and_lines_clear(self):
        self.check_clean(self.BUSY)

    def test_words_wrap_narrow_and_short_enough_whichever_way_the_drawing_runs(self):
        for mode, lay in self.lay(self.ADMIN).items():
            if mode.endswith("full"):  # three lines left to right; top to bottom narrower (160px), so up to four
                most = 3 if mode.startswith("LR") else 4
                self.assertTrue(all(lab["lv"] <= most * 15 + 8 for lab in lay["labels"]), f"{mode}: words on too many lines")
        lays = self.lay(self.ADMIN)
        lr = {lab["n"]: lab["lu"] for lab in lays["LR/full"]["labels"] if isinstance(lab["n"], int)}
        tb = {lab["n"]: lab["lu"] for lab in lays["TB/full"]["labels"] if isinstance(lab["n"], int)}
        self.assertTrue(tb and all(tb[n] <= lr[n] for n in tb), "top to bottom, words wrap no wider than left to right")
        self.assertTrue(any(tb[n] < lr[n] for n in tb), "top to bottom, words between the lines wrap narrower, for a phone")
        g = graph(["a", "b", "c"], [("a", "b", "the customer pays for the whole order"), ("b", "c", "the bank says yes"),
                                    ("c", "a", "after the nightly job has read every order, matched each payment against the bank's "
                                               "statement and written a summary of the differences, it starts over")])
        for mode, lay in self.check_clean(g).items():  # never cut: long wording wraps and widens a little
            if mode.endswith("full"):
                most = 3 if mode.startswith("LR") else 4
                self.assertTrue(all(lab["lu"] <= 406 for lab in lay["labels"]), "words far wider than their wrapping length")
                self.assertTrue(all(lab["lv"] <= most * 15 + 8 for lab in lay["labels"]), f"{mode}: words on too many lines")

    def test_long_names_wrap_inside_a_box_instead_of_stretching_it(self):
        g = graph(["a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b"],
                  [("a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b", "x " * 60)])
        for lay in self.check_clean(g).values():
            self.assertTrue(all(len(s["lines"]) <= 3 for s in lay["shapes"] if s["kind"] == "stage"))
            self.assertTrue(all(s["bw"] <= 200 + 28 + 0.01 for s in lay["shapes"] if s["kind"] == "stage"), "a box far wider than its name needs")

    def test_a_stage_is_a_rounded_box_with_a_name_on_as_few_lines_as_it_can(self):
        g = graph(["go", "a_name_of_about_six_words_long", "x"], [("go", "a_name_of_about_six_words_long", "a"), ("a_name_of_about_six_words_long", "x", "b")])
        for lay in self.check_clean(g).values():
            st = {s["id"]: s for s in lay["shapes"] if s["kind"] == "stage"}
            self.assertEqual(st["go"]["nlines"], 1)
            self.assertEqual((st["go"]["bw"], st["go"]["bh"]), (104, 40), "a short name sits in the smallest box")
            self.assertEqual(st["go"]["brad"], 14)
            self.assertLessEqual(st["a_name_of_about_six_words_long"]["nlines"], 2, "it does not need three lines")

    def test_a_finishing_stage_and_a_problem_stage_are_drawn_with_a_second_outline(self):
        g = graph(["a", "b", "c"], [("a", "b", "go"), ("a", "c", "stop")])
        g["states"][1]["end"] = True
        g["states"][2]["sev"] = "high"
        for mode, geo in vg.lay_out({"d": g})["d"].items():
            st = {s["id"]: s for s in geo["shapes"] if s["kind"] == "stage"}
            d = geo["drawn"]
            for sid, s in st.items():  # every body is the box the layout made, its corners 14px
                b = d[sid]["body"]
                self.assertAlmostEqual(b["w"], s["bw"], delta=0.06, msg=mode)
                self.assertAlmostEqual(b["h"], s["bh"], delta=0.06, msg=mode)
                self.assertAlmostEqual(b["x"] + b["w"] / 2, s["cx"], delta=0.06, msg=mode)
                self.assertAlmostEqual(b["rx"], s["brad"], delta=0.06, msg=mode)
            e, body = d["b"]["end-ring"], d["b"]["body"]  # a finish: a second outline 4px inside, corner 10
            self.assertEqual((e["x"] - body["x"], e["y"] - body["y"], body["w"] - e["w"], body["h"] - e["h"], e["rx"]), (4, 4, 8, 8, 10), mode)
            p, body = d["c"]["sev-ring"], d["c"]["body"]  # a problem: an outline 4px outside, its corner 4px bigger
            self.assertEqual((body["x"] - p["x"], body["y"] - p["y"], p["w"] - body["w"], p["h"] - body["h"], p["rx"] - body["rx"]),
                             (4, 4, 8, 8, 4), mode)
            self.assertNotIn("end-ring", d["a"], mode)
            self.assertNotIn("sev-ring", d["a"], mode)
            self.assertEqual(vg.problems(geo), [], mode)

    def test_with_words_every_path_has_its_own_line_and_numbers_only_shares_one(self):
        g = graph(["a", "b"], [("a", "b", "one"), ("a", "b", "two"), ("a", "b", "three")])
        lays = self.check_clean(g)
        for mode, lay in lays.items():
            if mode.endswith("full"):
                self.assertEqual(sorted(e["ns"] for e in lay["edges"]), [[1], [2], [3]], mode)
            else:
                self.assertEqual(len(lay["edges"]), 1, mode)
                self.assertEqual(lay["edges"][0]["ns"], [1, 2, 3], mode)

    def test_a_stage_with_no_way_out_is_marked_as_an_end(self):
        g = graph(["a", "b"], [("a", "b", "go")])
        g["states"][1]["end"] = True
        for lay in self.lay(g).values():
            ends = {s["id"]: s["end"] for s in lay["shapes"] if s["kind"] == "stage"}
            self.assertEqual(ends, {"a": False, "b": True})

    def test_black_boxes_of_every_kind_draw_clear_and_say_which_kind(self):
        lays = self.check_clean(self.BOXED)
        for mode, lay in lays.items():
            boxes = {s["boxKind"]: s for s in lay["shapes"] if s["kind"] == "box"}
            self.assertEqual(set(boxes), {"outside", "sub", "unread"}, mode)
            self.assertEqual({k: b["kindWord"] for k, b in boxes.items()},
                             {"outside": "outside system", "sub": "sub-process", "unread": "not read"}, mode)
            self.assertEqual(boxes["sub"]["href"], "#m-charge-job")
            links = [ln for ln in lay["lines"] if ln["link"]]
            ends = {(ln["f"], ln["t"]) for ln in links}
            ids = {k: b["id"] for k, b in boxes.items()}
            self.assertIn((ids["outside"], "waiting"), ends, mode)  # what starts path 1 points at the stage it leaves
            self.assertIn(("charging", ids["unread"]), ends, mode)  # paths 2 and 3 leave charging and call the code
            self.assertIn(("charging", ids["sub"]), ends, mode)
            if mode.endswith("full"):
                self.assertIn("starts path 1", {ln["words"] for ln in links})
                self.assertIn("paths 2 and 3 call it", {ln["words"] for ln in links})

    def test_a_box_whose_paths_are_not_drawn_is_left_out(self):
        g = graph(["a", "b"], [("a", "b", "go")],
                  boxes=[{"id": "b1", "kind": "outside", "name": "Timer", "purpose": "sends tick", "in": [9], "out": []},
                         {"id": "b2", "kind": "sub", "name": "X", "purpose": "", "state": "ghost", "in": [], "out": []}])
        for lay in self.lay(g).values():
            self.assertEqual([s for s in lay["shapes"] if s["kind"] == "box"], [])

    RING = "a path back into the same stage with a wide wording that goes on and on here"

    def test_a_ring_label_beside_labelled_neighbours_overlaps_nothing(self):
        g = graph(["x", "y", "z", "w"],
                  [("x", "y", "first wording of a path"), ("x", "z", "second wording of a path"), ("y", "w", "third wording of a path"),
                   ("z", "w", "fourth wording of a path"), ("x", "w", "fifth wording of a path"),
                   ("y", "y", self.RING), ("z", "z", self.RING)])
        lays = self.check_clean(g)
        self.assertTrue(any(str(lab["n"]).startswith("ring") for lay in lays.values() for lab in lay["labels"]))

    def test_a_stage_with_several_self_paths_keeps_its_words_clear_both_ways(self):
        g = graph(["a", "b", "c", "d"],
                  [("a", "b", "go"), ("a", "d", "go another way"), ("b", "c", "then on"), ("d", "c", "then on from d")] +
                  [("b", "b", f"{self.RING} number {i}") for i in range(5)])
        for mode, lay in self.check_clean(g).items():
            rings = [ln for ln in lay["lines"] if ln["f"] == ln["t"]]
            # at most two small arcs: top to bottom, five long wordings would swell the box, so they share two as well
            self.assertEqual(len(rings), 2 if mode.endswith("full") else 1, mode)
            self.assertEqual(sorted(n for r in rings for n in r["ns"]), [5, 6, 7, 8, 9], mode)
            self.assertEqual(crossings(rings), 0, mode)

    def test_top_to_bottom_each_path_back_into_a_stage_has_an_arc_of_its_own(self):
        g = graph(["a", "b", "c"], [("a", "b", "go"), ("b", "c", "then on")] +
                  [("b", "b", f"try again, attempt {i}") for i in range(4)])
        for mode, lay in self.check_clean(g).items():  # every number level with its own arc, nothing overlapping
            rings = [ln for ln in lay["lines"] if ln["f"] == ln["t"]]
            want = 1 if mode.endswith("numbers") else 2 if mode.startswith("LR") else 4
            self.assertEqual(len(rings), want, mode)
        lay = self.lay(g)["TB/full"]
        stage = [s for s in lay["shapes"] if s["id"] == "b"][0]
        self.assertTrue(any(lab["x"] + lab["w"] < stage["x"] for lab in lay["labels"] if str(lab["n"]).startswith("ring")),
                        "past what the right side holds, arcs go on the left too, so the box need not swell")

    def test_a_lone_stage_with_a_long_self_path_fits_its_canvas(self):
        self.check_clean(graph(["only"], [("only", "only", self.RING)]))

    def test_stage_ids_that_are_names_on_every_object_still_draw(self):
        for bad in ("constructor", "__proto__", "toString", "hasOwnProperty", "valueOf"):
            g = graph(["idle", bad, "done"], [("idle", bad, "go"), (bad, "done", "finish"), ("done", "idle", "again"), (bad, bad, "stay")])
            for mode, lay in self.check_clean(g).items():
                self.assertEqual({b["id"] for b in lay["boxes"]}, {"idle", bad, "done"}, f"{bad} {mode}")
                self.assertEqual(lay["nboxes"], 4, f"{bad} {mode}")  # the three stages and the start dot

    def test_a_path_to_a_stage_that_is_not_declared_is_left_out_even_if_it_is_named_like_an_object_member(self):
        g = graph(["idle", "done"], [("idle", "constructor", "go"), ("idle", "done", "finish")])
        for lay in self.lay(g).values():
            self.assertEqual(len(lay["edges"]), 1)

    def test_a_stage_called_like_a_hidden_layout_item_does_not_clash_with_it(self):
        g = graph(["a", "d2_1", "d2_2", "d2_3", "b"],
                  [("a", "d2_1", "x"), ("d2_1", "d2_2", "y"), ("d2_2", "d2_3", "z"), ("d2_3", "b", "w"), ("a", "b", "long way round")])
        for mode, lay in self.lay(g).items():
            self.assertEqual(lay["nboxes"], 6, mode)
            self.assertEqual(len(lay["edges"]), 5, mode)
            for i, a in enumerate(lay["boxes"]):
                for b in lay["boxes"][i + 1:]:
                    self.assertFalse(overlap(a, b), f"{mode}: stages {a['id']} and {b['id']} overlap")

    def test_paths_from_any_stage_and_failures_draw_clear_both_ways(self):
        g = graph(["idle", "busy", "done", "lost", "stopped"],
                  [("idle", "busy", "a request comes in"), ("busy", "done", "the work is saved"),
                   ("*", "lost", "the connection drops"), ("*", "lost", "the process is killed"), ("*", "stopped", "an operator stops it")])
        g["fails"] = [{"n": 2, "f": "busy", "t": "lost"}]
        for mode, lay in self.check_clean(g).items():
            marks = [s for s in lay["shapes"] if s["id"].startswith("\u0000any:")]
            self.assertEqual(len(marks), 2, mode)
            self.assertTrue(any(ln["f"] == "busy" and ln["t"] == "lost" for ln in lay["lines"]), mode)

    def test_a_path_from_any_stage_fails_from_its_own_marker_and_makes_no_marker_of_its_own(self):
        g = graph(["idle", "a", "err"], [("idle", "a", "it starts"), ("*", "a", "anything can send it here")])
        g["fails"] = [{"n": 2, "f": "*", "t": "err"}]
        for mode, lay in self.check_clean(g).items():
            marks = [s["id"] for s in lay["shapes"] if s["id"].startswith("\u0000any:")]
            self.assertEqual(marks, ["\u0000any:a"], f"{mode}: no marker beside err, where no path from any stage leads")
            self.assertTrue(any(ln["f"] == "\u0000any:a" and ln["t"] == "err" for ln in lay["lines"]), mode)

    def test_an_empty_drawing_has_a_finite_size(self):
        for mode, lay in self.lay(graph([], [], start=[])).items():
            self.assertTrue(0 < lay["w"] < 1000 and 0 < lay["h"] < 1000, f"{mode}: {lay['w']} x {lay['h']}")
            self.assertEqual(lay["boxes"], [])

    def test_a_graph_with_an_edge_but_no_stages_is_empty_too(self):
        g = graph(["x"], [("x", "y", "go")])
        g["states"] = []
        for lay in self.lay(g).values():
            self.assertTrue(0 < lay["w"] < 1000 and 0 < lay["h"] < 1000)


@unittest.skipUnless(NODE, "needs node to run the drawing component's layout")
class RealDrawings(unittest.TestCase):
    """Drawings taken from a real report (trimmed: no full sentences), laid out both ways, with words and with numbers
    only, and held to every drawing rule by a geometric check of what would be drawn."""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "tests/fixtures/viewer_drawings.json").read_text())
        cls.lays = vg.lay_out(cls.data)

    def test_the_fixture_is_real_sized_and_has_nothing_personal(self):
        self.assertIn("tests.test_delta:Workspace", self.data)
        self.assertGreaterEqual(max(len(g["edges"]) for g in self.data.values()), 40)
        self.assertGreaterEqual(max(len(g["boxes"]) for g in self.data.values()), 15)
        text = json.dumps(self.data)
        self.assertNotRegex(text, r"/(?:Users|home|private|tmp)/")

    def test_every_real_drawing_keeps_every_rule_in_every_mode(self):
        for name, modes in self.lays.items():
            for mode, geo in modes.items():
                with self.subTest(drawing=name, mode=mode):
                    self.assertEqual(vg.problems(geo), [])

    def test_no_text_is_turned_top_to_bottom_or_anywhere(self):
        for src in (VIEWER, VIEWER.with_name("viewer.css")):  # neither the drawing nor its styles turn anything
            self.assertNotRegex(src.read_text(), r"rotate|writing-mode|matrix\(|skew", f"{src.name} turns something")
        for name, modes in self.lays.items():
            for mode, geo in modes.items():  # and nothing in the drawn picture is turned
                self.assertEqual(geo["turned"], [], f"{name} {mode}")
                for w in geo["words"]:  # each block is as wide as its words run and as tall as its lines stack
                    if w["ink"]:
                        self.assertLessEqual(w["ink"]["h"], w["h"] + 0.5, f"{name} {mode}: {w['id']}")
                        self.assertLessEqual(w["ink"]["w"], w["w"] + 0.5, f"{name} {mode}: {w['id']}")

    def test_top_to_bottom_every_word_block_is_level_and_beside_its_own_upright_line(self):
        for name, modes in self.lays.items():
            for mode in ("TB/full", "TB/numbers"):
                geo = modes[mode]
                lines = {ln["id"]: ln for ln in geo["lines"]}
                for w in geo["words"]:
                    ln = lines.get(w["owner"])
                    if not ln:  # the words of a marker for paths from any stage: checked beside their ring
                        continue
                    rows = {}  # each row of numbers: one per path, or several side by side when only numbers show
                    for b in w["badges"]:
                        rows.setdefault(round(b["y"]), []).append(b)
                    if ln["f"] == ln["t"]:  # an arc back into the stage: every row's number just past its tip
                        if ln.get("shared"):  # several paths' words stacked beside one shared arc: the nearest row
                            rows = {0: w["badges"]}
                        for row in rows.values():
                            near = min(vg.seg_rect(p, q, b) for b in row for p, q in vg.drawn_pieces(ln))
                            self.assertLessEqual(near, vg.OWN_REACH, f"{name} {mode}: {w['id']}")
                        continue
                    if ln["gap"]:  # a sub-process's level line, with its words in a gap
                        continue
                    # beside an upright stretch of its own line that runs the whole height of the block, on its left or
                    # its right, with the number at the end next to the line and the words running away from it
                    pieces = [(p, q) for p, q in vg.drawn_pieces(ln) if vg.upright(p, q)
                              and min(p[1], q[1]) <= w["y"] + 0.5 and max(p[1], q[1]) >= w["y"] + w["h"] - 0.5]
                    left = [p for p, q in pieces if 0 <= w["x"] - p[0] <= 6]
                    right = [p for p, q in pieces if 0 <= p[0] - (w["x"] + w["w"]) <= 6]
                    self.assertTrue(left or right, f"{name} {mode}: {w['id']} have no stretch of their own line beside them")
                    for row in rows.values():
                        gap = min(b["x"] - left[0][0] if left else right[0][0] - (b["x"] + b["w"]) for b in row)
                        self.assertLessEqual(gap, vg.OWN_REACH, f"{name} {mode}: {w['id']}")

    def test_top_to_bottom_nothing_overlaps_in_any_real_drawing(self):
        clash = ("apart", " from ", "runs into", "side by side", "run outside", "leave the canvas", "leaves the canvas")
        for name, modes in self.lays.items():
            for mode in ("TB/full", "TB/numbers"):
                found = [p for p in vg.problems(modes[mode]) if any(c in p for c in clash)]
                self.assertEqual(found, [], f"{name} {mode}")  # " from " also catches words over 12px from their own line

    def test_the_reported_crossings_are_the_drawn_ones(self):
        for name, modes in self.lays.items():
            for mode, geo in modes.items():
                self.assertEqual(geo["crossings"], vg.crossings(geo["lines"]), f"{name} {mode}")

    def shapes(self, name, mode):
        return {s["id"]: s for s in self.lays[name][mode]["shapes"]}

    def test_workspace_reads_in_the_order_of_its_flow(self):
        for mode in self.lays["tests.test_delta:Workspace"]:
            geo, sh = self.lays["tests.test_delta:Workspace"][mode], self.shapes("tests.test_delta:Workspace", mode)
            along = (lambda s: s["cx"]) if mode.startswith("LR") else (lambda s: s["cy"])
            # the start dot sits just before the first stage; a stage no path reaches is not put in the first column
            self.assertLess(along(sh["\u0000start"]), along(sh["idle"]), mode)
            self.assertGreater(along(sh["setup_failed"]), along(sh["ready"]), mode)
            self.assertEqual(geo["crossings"], 0, mode)

    def test_one_box_per_outside_part_unless_a_copy_saves_a_crossing(self):
        for name, modes in self.lays.items():
            for mode, geo in modes.items():
                ids = [s["id"] for s in geo["shapes"] if s["kind"] == "box"]
                self.assertGreaterEqual(len(ids), len(self.data[name]["boxes"]), f"{name} {mode}")
                if name == "tests.test_delta:Workspace":  # one source, three paths: one box with a port per path
                    self.assertEqual(len(ids), 1, mode)

    def test_paths_back_into_a_stage_are_small_arcs_with_their_words_beside_them(self):
        for name, modes in self.lays.items():
            for mode, geo in modes.items():
                sh = self.shapes(name, mode)
                arcs = {}
                for ln in geo["lines"]:
                    if ln["f"] == ln["t"]:
                        arcs.setdefault(ln["f"], []).append(ln)
                for sid, lns in arcs.items():
                    if mode.startswith("LR"):  # top to bottom, every path has an arc of its own
                        self.assertLessEqual(len(lns), 2, f"{name} {mode}: more than two arcs on {sid}")
                    if mode.endswith("numbers"):  # numbers only: one small arc, its badges in a row beside it
                        self.assertEqual(len(lns), 1, f"{name} {mode}")
                    for ln in lns:
                        xs, ys = [p[0] for p in ln["pts"]], [p[1] for p in ln["pts"]]
                        across = (max(xs) - min(xs)) if mode.startswith("LR") else (max(ys) - min(ys))
                        self.assertLessEqual(across, 16, f"{name} {mode}: an arc is small across")
                        rise = max(vg.point_round(p[0], p[1], sh[sid]) for p in ln["pts"])
                        self.assertLessEqual(rise, vg.RING_RISE, f"{name} {mode}: an arc is about one word-row high")
                        box = {"x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys)}
                        for w in geo["words"]:  # no words inside any arc; its own words just beside it
                            self.assertGreaterEqual(vg.rect_gap(w, box), 2, f"{name} {mode}: {w['id']} inside {ln['id']}")
                            if w["owner"] == ln["id"]:
                                self.assertLessEqual(vg.rect_gap(w, box), vg.OWN_REACH, f"{name} {mode}: {w['id']}")

    def test_paths_from_any_stage_start_at_a_marker_beside_the_stage_they_lead_to(self):
        name = "example.jobs:Job (paths from any stage)"
        g = self.data[name]
        targets = {e["t"] for e in g["edges"] if e["f"] == "*"}
        for mode, geo in self.lays[name].items():
            sh = self.shapes(name, mode)
            marks = {sid[len("\u0000any:"):]: s for sid, s in sh.items() if sid.startswith("\u0000any:")}
            self.assertEqual(set(marks), targets, f"{mode}: one marker per stage such paths lead to")
            for t, mk in marks.items():
                lines = [ln for ln in geo["lines"] if ln["f"] == "\u0000any:" + t and not ln["id"].startswith('line "if path')]
                self.assertTrue(lines and all(ln["t"] == t for ln in lines), f"{mode}: the marker for {t} leads to it")
                self.assertTrue(any(w["owner"] == "\u0000any:" + t for w in geo["words"]), f"{mode}: its words are drawn")
                self.assertLess(mk["R"], 20, f"{mode}: a small ring, not a stage")
            if mode.endswith("full"):  # every path its own line, words and all
                paths = [ln for ln in geo["lines"] if ln["f"].startswith("\u0000any:") and not ln["id"].startswith('line "if path')]
                ns = sorted(int(n) for ln in paths for n in ln["id"].split()[1].split("#")[0].split("+"))
                self.assertEqual(ns, sorted(e["n"] for e in g["edges"] if e["f"] == "*"), mode)
            along = (lambda s: s["cx"]) if mode.startswith("LR") else (lambda s: s["cy"])
            # a stage reached only from any stage goes beside the middle of the flow, not in the first column
            self.assertGreater(along(sh["cancelled"]), along(sh["queued"]), mode)

    def test_a_path_from_any_stage_that_can_fail_fails_from_its_own_marker(self):
        name = "example.jobs:Job (paths from any stage)"
        for mode, geo in self.lays[name].items():
            fails = [ln for ln in geo["lines"] if ln["t"] == "crashed" and ln["id"].startswith('line "if path')]
            self.assertIn("\u0000any:cancelled", [ln["f"] for ln in fails], mode)

    def test_where_a_path_can_fail_is_drawn_so_no_stage_floats_unconnected(self):
        for mode, geo in self.lays["tests.test_delta:Workspace"].items():
            into = [ln for ln in geo["lines"] if ln["t"] == "setup_failed"]
            self.assertEqual(sorted(ln["f"] for ln in into), ["idle", "ready"], mode)
            self.assertTrue(all(ln["id"].startswith('line "if path') for ln in into), mode)

    def test_no_two_boxes_in_a_drawing_share_a_kind_and_a_name(self):
        for name, g in self.data.items():
            self.assertEqual(vg.data_problems(g), [], name)

    def test_small_drawings_have_no_crossings(self):
        for name, modes in self.lays.items():
            if len(self.data[name]["states"]) > 5:
                continue
            for mode, geo in modes.items():
                self.assertEqual(geo["crossings"], 0, f"{name} {mode}")

    def test_a_sub_process_hangs_beside_its_stage_on_a_short_straight_line(self):
        for mode, geo in self.lays["smlib.opportunities:Opportunity"].items():
            hung = [ln for ln in geo["lines"] if "expanded by" in ln["id"] and len(ln["pts"]) == 2]
            self.assertTrue(hung, mode)
            for ln in hung:
                (a, b) = ln["pts"]
                self.assertLess(abs(a[0] - b[0]) + abs(a[1] - b[1]), 200, f"{mode}: {ln['id']} is long")

    def test_a_box_that_both_starts_and_receives_paths_sits_among_the_stages_it_touches(self):
        for mode, geo in self.lays["evals.run_gold:run"].items():
            boxes = [s for s in geo["shapes"] if s["kind"] == "box"]
            self.assertGreaterEqual(len(boxes), 1, mode)  # one, or a copy beside each stage it touches where that saves long dotted lines
            def near(b, c):  # the gap between a copy and a stage, along the axis where they are further apart
                return max(abs(b["x"] + b["w"] / 2 - c["cx"]) - b["w"] / 2 - c["hw"],
                           abs(b["y"] + b["h"] / 2 - c["cy"]) - b["h"] / 2 - c["hh"])
            stages = [s for s in geo["shapes"] if s["kind"] == "stage"]
            along = (lambda s: s["x"] + s["w"] / 2) if mode.startswith("LR") else (lambda s: s["y"] + s["h"] / 2)
            first, last = min(c["cx"] if mode.startswith("LR") else c["cy"] for c in stages), \
                max(c["cx"] if mode.startswith("LR") else c["cy"] for c in stages)
            if len(boxes) == 1:  # drawn once, among the stages it touches
                self.assertTrue(first < along(boxes[0]) < last, mode)
            else:  # copies: each sits in the rank beside a stage it touches (the first one just before the first stage), never adrift
                for b in boxes:
                    self.assertLess(min(near(b, c) for c in stages), 260, f"{mode}: a copy of the box is far from every stage")


class Checker(unittest.TestCase):
    """The geometric check itself sees the rules it claims to."""

    def geo(self, **extra):
        stage = {"id": "a", "kind": "stage", "cx": 100, "cy": 100, "hw": 52, "hh": 20, "rad": 14, "bw": 104, "bh": 40, "brad": 14, "lines": []}
        g = {"w": 600, "h": 400, "shapes": [stage], "lines": [], "words": []}
        g.update(extra)
        return g

    def test_words_far_from_their_own_line_are_reported(self):
        ln = {"id": "path 1", "f": "a", "t": "a", "pts": [[95, 75], [95, 60], [105, 60], [105, 75]], "gap": None, "start": False}
        w = {"id": "words of path 1", "owner": "path 1", "x": 300, "y": 300, "w": 50, "h": 20, "lu": 50, "lv": 20, "right": 40, "bottom": 18}
        self.assertTrue(any("from their own line" in p for p in vg.problems(self.geo(lines=[ln], words=[w]))))

    def test_a_paths_number_far_from_its_arc_is_reported_even_when_its_words_are_near(self):
        ln = {"id": "path 1", "f": "a", "t": "a", "pts": [[95, 75], [95, 60], [105, 60], [105, 75]], "gap": None, "start": False}
        w = {"id": "words of path 1", "owner": "path 1", "x": 110, "y": 40, "w": 200, "h": 22, "lu": 200, "lv": 22, "left": 6,
             "right": 194, "bottom": 20, "ink": {"x": 116, "y": 42, "w": 188, "h": 18}, "badges": [{"x": 286, "y": 42, "w": 18, "h": 18}]}
        found = vg.problems(self.geo(lines=[ln], words=[w]))
        self.assertTrue(any("the numbers in" in p for p in found), found)
        self.assertFalse(any(p.startswith("words of path 1 are") for p in found), found)

    def test_a_tall_arc_back_into_a_stage_is_reported(self):
        ln = {"id": "path 1", "f": "a", "t": "a", "pts": [[95, 75], [95, 10], [105, 10], [105, 75]], "gap": None, "start": False}
        self.assertTrue(any("rises" in p for p in vg.problems(self.geo(lines=[ln]))))

    def test_two_boxes_with_one_name_are_reported(self):
        g = {"boxes": [{"kind": "outside", "name": "Message queue"}, {"kind": "outside", "name": "Message queue"}]}
        self.assertEqual(len(vg.data_problems(g)), 1)


class Component(unittest.TestCase):
    """The browser-side rules, checked in the script's own text (no browser is available to run them)."""

    @classmethod
    def setUpClass(cls):
        cls.js = VIEWER.read_text()
        cls.css = (VIEWER.parent / "viewer.css").read_text()

    def test_find_matches_a_stages_name_not_the_notes_in_its_title(self):
        self.assertIn("'data-name': it.name", self.js)
        self.assertIn("n.getAttribute('data-name')", self.js)
        self.assertNotIn("n.textContent.toLowerCase()", self.js)

    def test_a_sub_process_link_leaves_full_screen_before_it_goes(self):
        self.assertIn("closest('a.smv-go')", self.js)
        i = self.js.index("closest('a.smv-go')")
        self.assertLess(self.js.index("leaveFull();", i), self.js.index("location.hash = href", i))

    def test_copy_puts_the_whole_drawing_on_the_clipboard_as_a_picture_and_never_offers_a_download(self):
        self.assertIn("XMLSerializer", self.js)
        self.assertNotIn("outerHTML", self.js)
        self.assertIn("revokeObjectURL", self.js)
        self.assertIn("copy.setAttribute('viewBox', ext.x0 + ' ' + ext.y0 + ' ' + ext.w + ' ' + ext.h)", self.js,
                      "the picture is of the drawing with the finding's words round it")
        copy = self.js[self.js.index("function copyDrawing"):self.js.index("function say(s)")]
        for needle in ("ClipboardItem", "'image/png'", "drawImage", "Math.min(2,", "clip.write([item])", "clip.writeText(xml)"):
            self.assertIn(needle, copy)
        self.assertIn("say(why + ' The drawing was copied as SVG text instead.')", copy, "a refused picture is said in the status line")
        self.assertNotRegex(self.js.lower(), r"download|\.download\b|a\[download")
        self.assertNotIn("download", self.css.lower())

    def test_every_control_is_an_icon_with_a_name_and_a_tooltip(self):
        ctl = self.js[self.js.index("function control("):self.js.index("function settle(")]
        for needle in ("b.setAttribute('data-tip', words)", "b.setAttribute('aria-label', words)", "b.appendChild(icon(name))", "'smv-lbl'"):
            self.assertIn(needle, ctl)
        self.assertIn("'aria-hidden': 'true', focusable: 'false'", self.js, "an icon is decoration: the button carries the name")
        self.assertIn("drawn for this file", self.js, "the icons' origin and licence are noted")
        icons = re.search(r"var ICONS = \{(.*?)\n  \};", self.js, re.S).group(1)
        for name in ("fit", "zoomIn", "zoomOut", "actual", "toTB", "toLR", "numbers", "words", "find", "focus", "play", "pause",
                     "full", "unfull", "copy", "map", "more", "labels", "close", "prev", "next", "tools", "minimise", "maximise"):
            self.assertRegex(icons, rf"\b{name}: \[", name)
        calls = re.findall(r"control\('([^']*)', '([^']*)', '(\w+)'", self.js)
        self.assertGreaterEqual(len(calls), 20)
        for label, _words, name in calls:
            self.assertIn(name, icons, f"control {label!r} names an icon that is not drawn")
        renamed = re.findall(r"setControl\([\w.]+, '([^']*)', '([^']*)'", self.js)
        self.assertGreaterEqual(len(renamed), 10)
        for label, words, *_ in calls + renamed:
            if words:
                self.assertTrue(words.startswith(label), f"what is seen ({label!r}) is also what is heard ({words!r})")
        for name in ("fit", "zout", "zin", "actual", "dir", "words", "find", "focus", "play", "full", "copy", "map"):
            self.assertIn(f"add('{name}', ", self.js, f"the toolbar has its {name} control")
        self.assertNotIn("b.textContent = label", self.js, "no control is words only")

    def test_labels_show_beside_icons_for_more_contrast_forced_colours_or_when_asked_and_the_choice_is_kept(self):
        self.assertRegex(self.css, r"@media \(prefers-contrast:more\),\(forced-colors:active\)\{\.smv \.smv-lbl,\.smv-flow-float \.smv-lbl\{display:inline\}")
        self.assertIn(".smv-lbl{display:none}", self.css)
        self.assertIn(".smv.smv-labels .smv-lbl", self.css)
        self.assertIn("mq('(prefers-contrast: more), (forced-colors: active)')", self.js)
        self.assertIn("labelsSw.setAttribute('role', 'switch')", self.js)
        self.assertIn("labelsSw.setAttribute('aria-checked'", self.js)
        prefs = self.js[self.js.index("function getPrefs"):self.js.index("function hook(")]
        self.assertIn("try {", prefs)
        self.assertIn("window.localStorage.getItem(PREF_KEY)", prefs)
        self.assertIn("window.localStorage.setItem(PREF_KEY", prefs)
        self.assertGreaterEqual(prefs.count("catch (err)"), 2, "storage that is off or full never breaks the drawing")
        self.assertIn("typeof s.labels === 'boolean'", prefs, "only a well-formed choice is taken back")

    def test_the_toolbar_stays_on_one_row_and_what_does_not_fit_goes_into_more(self):
        self.assertIn(".smv-bar{display:flex;flex-wrap:nowrap", self.css)
        flow = self.js[self.js.index("function reflow()"):self.js.index("function placeMenu")]
        self.assertIn("bar.scrollWidth > bar.clientWidth + 1", flow)
        self.assertIn("menu.insertBefore(ctl[k], labelsSw)", flow)
        self.assertIn("moreBtn.setAttribute('aria-expanded'", self.js)
        self.assertIn("ro.observe(bar)", self.js, "the toolbar fits itself again when its width changes")

    def test_the_map_is_docked_resizable_foldable_enlargeable_remembered_and_follows_a_drag_as_it_moves(self):
        self.assertIn("stage.appendChild(mini)", self.js, "docked beside the drawing, not over it")
        self.assertIn(".smv-stage{position:relative;display:flex", self.css)
        mini_css = re.search(r"\.smv-mini\{[^}]*\}", self.css).group(0)
        self.assertNotIn("position:absolute", mini_css, "a sibling of the view, never an overlay on the drawing")
        self.assertIn("flex:none;align-self:stretch", mini_css, "a side rail the full height of the view, so the drawing ends at a visible edge")
        self.assertIn("border-left:1px solid", mini_css, "the drawing's edge is drawn, never an invisible cut")
        self.assertRegex(self.css, r"\.smv-mini-body\{background:#FFFFFF", "the map itself sits in a white box at the top of the rail")
        upd = self.js[self.js.index("function updateMini()"):self.js.index("var miniDrag")]
        self.assertIn("p.h * (large ? 1 : 0.6)", upd, "as tall as the map at its width, capped")
        self.assertRegex(self.js, r"miniBody\.addEventListener\('pointermove', function \(e\) \{ if \(miniDrag === e\.pointerId\) \{ miniMove\(e\); \} \}\)")
        self.assertIn("miniBody.setPointerCapture(e.pointerId)", self.js)
        move = self.js[self.js.index("function miniMove(e)"):self.js.index("miniBody.addEventListener('pointerdown'")]
        self.assertIn("apply();", move, "the view moves on every pointer move, not only when it is let go")
        self.assertIn("grip.addEventListener('pointermove'", self.js)
        self.assertIn("setAttribute('role', 'separator')", self.js)
        for state in ("'min'", "'max'", "'open'"):
            self.assertIn(state, self.js)
        self.assertIn("miniTab", self.js)
        self.assertIn("setPrefs({ miniW: getPrefs().miniW, mini: 'open' })", self.js)

    def test_the_flow_opens_on_the_whole_flow_moving_inside_the_drawing_and_plays_step_by_step(self):
        start = self.js[self.js.index("function startFlow(cfg)"):self.js.index("function stopFlow()")]
        self.assertIn("mode: 'whole', playing: false", start, "it opens on the whole flow, with nothing playing yet")
        self.assertIn("flowWhole();", start)
        self.assertIn("mq('(prefers-reduced-motion: reduce)')", self.js)
        self.assertNotRegex(self.js, r"setInterval")
        self.assertEqual(self.js.count("iterations"), 1, "only the moving dashes repeat, and only while the flow shows")
        tick = self.js[self.js.index("function flowTick()"):self.js.index("function flowPause()")]
        self.assertIn("flow.playing = false; }  // the flow ends on its last step", tick)
        keys = self.js[self.js.index("function flowKeys(e)"):self.js.index("// One handler each")]
        for k in ("' '", "'ArrowRight'", "'ArrowLeft'", "'Escape'"):
            self.assertIn(k, keys)
        self.assertIn("inst.takeFlowBar(flowBar)", self.js, "the step bar sits inside the drawing")
        self.assertIn("wrapEl.insertBefore(b, status)", self.js, "along its bottom edge")
        self.assertIn("flow.cfg.explain(flow.i, fb.cap, flow.inst ? flow.inst.wrap : null)", self.js)
        self.assertIn("behavior: reduced() ? 'auto' : 'smooth'", self.js)
        glide = self.js[self.js.index("function glide(box, instant, also)"):self.js.index("this.toStep")]
        self.assertIn("requestAnimationFrame(frame)", glide)
        self.assertIn("if (instant) {", glide)
        self.assertIn("markMini(box ? { x: box.x + box.w / 2, y: box.y + box.h / 2 } : null, step.problem)", self.js, "the map marks the current step")
        self.assertIn("'smv-mini-step'", self.js)

    def test_the_flows_movement_lives_in_the_drawing_and_follows_a_rebuild(self):
        layer = self.js[self.js.index("this.motionLayer = function"):self.js.index("this.takeFlowBar")]
        self.assertIn("svg.querySelector('.smv-view')", layer, "in the drawing's own units, so it pans and zooms with it")
        self.assertIn("v.insertBefore(belts, v.firstChild ? v.firstChild.nextSibling : null)", layer, "over the lines, under the words")
        build = self.js[self.js.index("function build()"):self.js.index("function portSize()")]
        self.assertLess(build.index("buildMini()"), build.index("flowRedrawn(self)"), "made again in a rebuilt drawing, never copied into its map")
        self.assertIn("querySelectorAll('.smv-belts,.smv-toks')", self.js, "a copied picture carries no movement")
        self.assertIn(".smv-flow,.smv-belts,.smv-toks{display:none!important}", self.css, "nor does paper")
        self.assertIn(".smv-printing .smv-belts,.smv-printing .smv-toks{display:none}", self.css)
        self.assertIn(".smv-tok-dot{fill:#1A56DB;stroke:#FFFFFF", self.css, "the token is focus blue with a white halo")
        self.assertIn("@media (prefers-reduced-motion:reduce){.smv-tok-rest .smv-tok-ring{animation:none", self.css)
        self.assertIn(".smv-held .smv-tok-ring{animation-play-state:paused}", self.css, "a pause holds the pulse too")

    def test_a_phone_keeps_the_same_toolbar_along_the_foot_with_bigger_buttons_and_the_drawing_most_of_the_screen(self):
        phone = "@media (max-width:639.98px),(pointer:coarse){"
        self.assertIn(phone, self.css)
        rules = self.css[self.css.index(phone):]
        rules = rules[:rules.index("\n}") + 2]
        self.assertIn(".smv-btn{min-width:40px;min-height:40px}", rules)
        self.assertNotIn("smv-fab", self.css, "no round button folds the toolbar away: it is always shown")
        self.assertNotIn("smv-bar-open", self.css + self.js)
        self.assertNotIn(".smv-bar{display:none", rules)
        self.assertIn(".smv-flow.playing .smv-flow-text", rules, "the step bar shrinks to a thin strip while playing")
        self.assertIn("mq('(max-width: 639.98px), (pointer: coarse)')", self.js)
        self.assertIn("onPhone ? Math.min(ih * 0.55, avail)", self.js)
        page = (VIEWER.parent / "render.py").read_text()
        self.assertIn("@media (max-width:639.98px),(pointer:coarse){", page, "the explanation is a bottom sheet on a phone")
        for needle in ("data-sheet=min", "data-sheet=full", "id=\"ctx-grip\"", "id=\"ctx-min\"", "grip.addEventListener('pointermove'"):
            self.assertIn(needle, page)

    def test_an_explanation_in_the_view_stops_above_the_step_bar_however_tall_it_is(self):
        self.assertIn(".smv.smv-flowing .ctx.ctx-in-view{bottom:calc(var(--smv-flow-h,76px) + 8px)}", self.css)
        self.assertNotIn("bottom:84px", self.css)
        sized = self.js[self.js.index("this.flowSized = function"):self.js.index("this.dropFlowBar")]
        self.assertIn("flowBar.offsetHeight + status.offsetHeight", sized)
        into = self.js[self.js.index("function flowInView("):self.js.index("function flowCaption(")]
        self.assertLess(into.index("inst.flowSized()"), into.index("inst.toStep("), "measured with the caption before the view moves")
        self.assertIn("flowInView(inst, st, false)", self.js[self.js.index("function flowGo(i)"):self.js.index("function beltsClear()")])
        self.assertIn("new ResizeObserver(function () { if (flow && flow.inst) { flow.inst.flowSized(); } }).observe(flowBar)", self.js)

    def test_on_a_phone_the_step_bar_and_the_drawing_fit_the_screen_together(self):
        size = self.js[self.js.index("function portHeight(l, w, extra)"):self.js.index("function opening()")]
        self.assertIn("flowBar.offsetHeight + status.offsetHeight", size)
        self.assertIn("phone(), under, extra, readableFloor())", size)
        self.assertIn("onPhone ? Math.max(200, ih * 0.82 - under)", self.js[self.js.index("function openHeight("):])
        phone = "@media (max-width:639.98px),(pointer:coarse){"
        rules = self.css[self.css.index(phone):]
        rules = rules[:rules.index("\n}") + 2]
        self.assertIn(".smv-flow-cap{flex:1 1 100%;order:1;max-height:", rules, "the buttons first, the caption held to about three lines")
        self.assertNotIn("order:-1", rules)
        self.assertNotIn("line-clamp", self.css, "words are never cut with an ellipsis")

    def test_the_toolbar_is_always_shown_and_its_menu_opens_upward_from_the_row(self):
        place = self.js[self.js.index("function placeMenu()"):self.js.index("function toggleMenu(")]
        self.assertIn("menu.style.bottom", place)
        self.assertNotIn("placeBar", self.js)
        self.assertNotIn("fab", self.js.replace("fabric", ""), "no folded-away toolbar")

    def test_a_problem_steps_explanation_says_its_path_once(self):
        page = (VIEWER.parent / "render.py").read_text()
        step = page[page.index("function explainStep("):page.index("function startWalk(")]
        self.assertIn("cap.indexOf('The problem:')", step)
        self.assertIn("cap=cap.slice(k)", step)

    def test_the_floating_step_bar_shows_labels_too(self):
        self.assertIn(".smv-flow-float.smv-labels .smv-lbl", self.css)
        self.assertIn(".smv-flow-float .smv-lbl{display:inline}", self.css.replace(".smv .smv-lbl,", ""))
        self.assertIn("flowBar.classList.toggle('smv-labels', p.labels)", self.js)
        self.assertIn("flowBar.classList.toggle('smv-labels', getPrefs().labels)", self.js)

    def test_the_maps_grip_says_its_size(self):
        self.assertIn("grip.setAttribute('aria-valuemin', String(MINI_MIN)); grip.setAttribute('aria-valuemax', String(MINI_MAX));", self.js)
        upd = self.js[self.js.index("function updateMini()"):self.js.index("var miniDrag")]
        self.assertIn("grip.setAttribute('aria-valuenow'", upd)

    def test_there_is_one_shared_resize_handler_and_no_listener_per_drawing(self):
        self.assertIn("ResizeObserver", self.js)
        self.assertEqual(self.js.count("addEventListener('fullscreenchange'"), 1)
        self.assertNotRegex(self.js, r"window\.addEventListener\('resize', function \(\) \{ if \(svg\)")

    def test_a_drawing_is_built_before_the_fallback_goes_and_a_failure_keeps_it(self):
        self.assertLess(self.js.index("    build();\n    var fallback"), self.js.index("host.textContent = '';"))
        self.assertIn("smv-failed", self.js)
        self.assertNotIn("host.innerHTML = ''", self.js)

    def test_print_shows_the_whole_drawing(self):
        self.assertIn("beforeprint", self.js)
        self.assertIn("afterprint", self.js)
        self.assertIn("@media print", self.css)
        self.assertIn(".smv-svg{width:auto!important;max-width:100%!important;height:auto!important", self.css)

    def test_the_minimap_never_reaches_the_pages_click_handlers(self):
        self.assertRegex(self.js, r"mini\.addEventListener\('click', function \(e\) \{\s+e\.stopPropagation\(\)")
        self.assertIn("g.node,g.edge,g.edge-row", self.js)

    def test_a_drawing_with_no_size_is_not_fitted(self):
        self.assertRegex(self.js, r"function fit\(most, whole\) \{[^\n]*\n\s+if \(!shown\(\)\) \{ return; \}")
        self.assertRegex(self.js, r"function opening\(\) \{[^\n]*\n\s+if \(!shown\(\)\) \{ return; \}")

    def test_a_refused_full_screen_falls_back_and_an_explanation_opens_inside_it(self):
        self.assertIn("fullByClass", self.js)
        self.assertIn("fullHost", self.js)
        self.assertIn("guestsHome", self.js)
        page = (VIEWER.parent / "render.py").read_text()
        self.assertIn("SMV.fullHost()", page)
        self.assertNotIn("SMV.exitFull()", page, "opening an explanation must not leave full screen")

    def test_wording_is_never_cut_off(self):
        self.assertNotIn("\\u2026", self.js)
        self.assertNotIn("\u2026", self.js)

    def test_a_rebuild_carries_the_highlights_across(self):
        self.assertIn("saveHL", self.js)
        self.assertIn("restoreHL", self.js)

    def test_the_three_kinds_of_box_are_named_in_words(self):
        for word in ("'outside system'", "'sub-process'", "'not read'"):
            self.assertIn(word, self.js)

    def test_the_walk_can_light_up_stages_and_words(self):
        page = (VIEWER.parent / "render.py").read_text()
        self.assertIn("svg.sm .node.hl-now rect", page)  # a stage's body and halo are rects: this one rule lights them
        self.assertIn("svg.sm .edge-row.hl-now text.w", page)
        self.assertIn("box('hl-ring'", self.js)
        self.assertIn("'class': 'w'", self.js)

    def test_the_minimap_carries_no_marks_a_walk_lights_up(self):
        mini = self.js[self.js.index("function buildMini"):self.js.index("function updateMini")]
        for attr in ("data-ns", "data-n", "data-state", "class"):
            self.assertIn(f"'{attr}'", mini)
        self.assertIn(".smv-label", mini)

    def test_the_word_loop_is_not_in_the_viewer(self):
        for text in (self.js, self.css):
            self.assertNotRegex(text.lower(), r"loop")

    def test_no_id_keyed_table_in_the_layout_inherits_from_object(self):
        layout = self.js[self.js.index("function layout"):self.js.index("/* ---------- drawing")]
        self.assertNotRegex(layout, r"\b(?:var|,)\s*(?:items|groups|outs|state|layer|indeg|fwd|up|down)\s*=\s*\{\}")


# Plays a flow outside a browser: a small stand-in for the page (elements, classes, events) and a clock the test moves.
STANDIN = r"""
var REDUCED = process.argv[process.argv.length - 1] === 'reduced';
var timers = [], now = 0;
global.setTimeout = function (fn, ms) { timers.push({ fn: fn, at: now + (ms || 0) }); return timers.length; };
global.clearTimeout = function (id) { if (id && timers[id - 1]) { timers[id - 1].fn = null; } };
// Frames come every 16ms as the clock moves; animations are recorded, never run.
var frames = [], framesAsked = 0, anims = [], onFrame = null;
global.requestAnimationFrame = function (fn) { frames.push(fn); framesAsked++; return frames.length; };
global.cancelAnimationFrame = function (id) { if (frames[id - 1]) { frames[id - 1] = null; } };
function pendingFrames() { return frames.filter(Boolean).length; }
function pendingTimers() { return timers.filter(function (t) { return t.fn; }).length; }
function runTimers(end) {
  for (;;) {
    var due = null;
    timers.forEach(function (t) { if (t.fn && t.at <= end && (!due || t.at < due.at)) { due = t; } });
    if (!due) { break; }
    now = due.at; var f = due.fn; due.fn = null; f();
  }
}
function advance(ms) {
  var end = now + ms;
  while (now < end) {
    var next = Math.min(end, now + 16);
    runTimers(next); now = next;
    var run = frames; frames = [];
    run.forEach(function (fn) { if (fn) { fn(now); } });
    if (onFrame) { onFrame(); }
  }
}
function El(tag) {
  var self = this;
  this.tagName = String(tag).toUpperCase(); this.attrs = {}; this.children = []; this.parentNode = null;
  this.style = {}; this.listeners = {}; this.hidden = false; this.own = ''; this.cls = [];
  this.classList = {
    add: function (c) { if (self.cls.indexOf(c) < 0) { self.cls.push(c); } },
    remove: function (c) { self.cls = self.cls.filter(function (x) { return x !== c; }); },
    contains: function (c) { return self.cls.indexOf(c) >= 0; },
    toggle: function (c, on) { if (on === undefined) { on = !this.contains(c); } if (on) { this.add(c); } else { this.remove(c); } return on; }
  };
}
Object.defineProperty(El.prototype, 'className', {
  get: function () { return this.cls.join(' '); },
  set: function (v) { this.cls = String(v).split(/\s+/).filter(Boolean); }
});
Object.defineProperty(El.prototype, 'textContent', {
  get: function () { return this.own + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this.own = String(v); this.children = []; }
});
El.prototype.setAttribute = function (k, v) { if (k === 'class') { this.className = v; } else { this.attrs[k] = String(v); } };
El.prototype.getAttribute = function (k) { return k === 'class' ? this.className : (k in this.attrs ? this.attrs[k] : null); };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.appendChild = function (c) { if (c.parentNode) { c.parentNode.removeChild(c); } this.children.push(c); c.parentNode = this; return c; };
El.prototype.insertBefore = function (c, ref) {
  if (!ref) { return this.appendChild(c); }
  if (c.parentNode) { c.parentNode.removeChild(c); }
  this.children.splice(this.children.indexOf(ref), 0, c); c.parentNode = this; return c;
};
El.prototype.removeChild = function (c) { this.children.splice(this.children.indexOf(c), 1); c.parentNode = null; return c; };
El.prototype.replaceChild = function (n, o) { this.insertBefore(n, o); return this.removeChild(o); };
El.prototype.contains = function (x) { for (; x; x = x.parentNode) { if (x === this) { return true; } } return false; };
El.prototype.walk = function (fn) { this.children.forEach(function (c) { fn(c); c.walk(fn); }); };
El.prototype.querySelector = function (sel) {
  var want = /^\.([\w-]+)$/.exec(sel), hit = null;
  if (!want) { return null; }
  this.walk(function (c) { if (!hit && c.classList.contains(want[1])) { hit = c; } });
  return hit;
};
El.prototype.addEventListener = function (t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); };
El.prototype.scrollIntoView = function () {};
El.prototype.animate = function (kf, opts) {
  var a = { el: this, kf: kf, opts: opts, state: 'running' };
  a.pause = function () { a.state = 'paused'; }; a.play = function () { a.state = 'running'; }; a.cancel = function () { a.state = 'idle'; };
  anims.push(a); return a;
};
El.prototype.focus = function () { document.activeElement = this; };
El.prototype.click = function () {
  var self = this;
  (this.listeners.click || []).forEach(function (fn) { fn({ target: self, preventDefault: function () {}, stopPropagation: function () {} }); });
};
global.document = new El('#document');
document.readyState = 'complete';
document.body = new El('body'); document.appendChild(document.body);
document.activeElement = document.body;
document.createElement = function (t) { return new El(t); };
document.createElementNS = function (ns, t) { return new El(t); };
document.querySelectorAll = function () { return []; };
global.window = {
  matchMedia: function (q) { return { matches: REDUCED && q.indexOf('reduced-motion') >= 0, addEventListener: function () {} }; },
  addEventListener: function () {}, performance: { now: function () { return now; } }
};
require(process.argv[process.argv.length - 2]);
function key(k, target) {
  var e = { key: k, target: target || document.body, defaultPrevented: false, preventDefault: function () { this.defaultPrevented = true; } };
  (document.listeners.keydown || []).forEach(function (fn) { fn(e); });
}
"""

FLOW_HARNESS = STANDIN + r"""
var bar = null, shown = [], explained = [], cleared = 0, out = {};
function fbNamed(fb) { var hit = null; bar.walk(function (c) { if (c.getAttribute && c.getAttribute('data-fb') === fb) { hit = c; } }); return hit; }
function state() {
  bar = bar || document.querySelector('.smv-flow');
  var buttons = [], tr = window.SMV.transport.state();
  bar.walk(function (c) {
    if (c.tagName !== 'BUTTON') { return; }
    var ico = c.children.filter(function (x) { return x.tagName === 'SVG'; })[0];
    buttons.push({ label: c.getAttribute('aria-label'), title: c.title || c.getAttribute('title'), tip: c.getAttribute('data-tip'),
                   icon: !!ico && ico.getAttribute('aria-hidden') === 'true', fb: c.getAttribute('data-fb'), hidden: !!c.hidden,
                   disabled: c.getAttribute('aria-disabled') });
  });
  return { shown: shown.slice(), playing: bar.classList.contains('playing'), play: tr.play.words, playHidden: tr.play.hidden, backOff: tr.back, fwdOff: tr.fwd,
           inPage: document.body.contains(bar), buttons: buttons, count: document.querySelector('.smv-flow-count').textContent,
           live: document.querySelector('.smv-sr').textContent, active: window.SMV.flowActive(),
           held: fbNamed('hold').getAttribute('aria-pressed') };
}
var trigger = new El('button'); document.body.appendChild(trigger);
window.SMV.flow({ title: 't', trigger: trigger,
  steps: [{ n: 1, caption: 'Step 1. one' }, { n: 2, caption: 'two' }, { n: 3, caption: 'three', problem: true }],
  hostFor: function () { return null; }, show: function (i, whole) { shown.push(whole ? 'whole' : i); },
  explain: function (i) { explained.push(i); }, clear: function () { cleared++; } });
out.start = state();
advance(2600 * 6);
out.waitedWhole = state();
key(' ');
out.spaceWhole = state();
key(' ');
function pressFb(fb) {  // Back, Play and Forward are the drawing's own toolbar's; the rest are on the flow's bar
  var T = window.SMV.transport;
  if (fb === 'play') { T.play(null); } else if (fb === 'back') { T.step(null, null, -1); } else if (fb === 'next') { T.step(null, null, 1); }
  else { var hit = fbNamed(fb); hit.focus(); hit.click(); }
}
pressFb('play');
out.played0 = state();
advance(2600 * 6);
out.played = state();
key(' ');
out.space = state();
advance(2600);
key('ArrowRight');
out.right = state();
advance(2600 * 3);
out.waited = state();
document.querySelector('.smv-flow-cap').click();
out.explained = explained.slice();
key('Escape');
out.stopped = { active: window.SMV.flowActive(), cleared: cleared, inPage: document.body.contains(bar), focus: document.activeElement === trigger,
                timers: pendingTimers(), frames: pendingFrames() };
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to play a flow")
class FlowInNode(unittest.TestCase):
    """The flow's player, run for real against a small stand-in for the page, with and without less motion."""

    def play(self, mode):
        done = subprocess.run([NODE, "-e", FLOW_HARNESS, str(VIEWER), mode], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_flow_opens_on_the_whole_flow_and_nothing_plays_until_play(self):
        r = self.play("normal")
        self.assertEqual(r["start"]["shown"], ["whole"], "every step marked at once")
        self.assertFalse(r["start"]["playing"])
        self.assertEqual(r["start"]["play"], "Play: go through the flow step by step")
        self.assertEqual(r["start"]["count"], "The whole flow: ")
        self.assertEqual(r["start"]["live"], "Whole flow shown, 3 steps. Press Play to go step by step.")
        self.assertTrue(r["start"]["inPage"], "with no drawing to play in, the bar floats on the page")
        self.assertEqual(r["waitedWhole"]["shown"], ["whole"], "no autoplay: the whole flow stays until the reader acts")

    def test_play_goes_step_by_step_by_itself_to_the_last_step_and_stops_there(self):
        r = self.play("normal")
        self.assertEqual(r["played0"]["shown"], ["whole", 0])
        self.assertTrue(r["played0"]["playing"])
        self.assertEqual(r["played0"]["play"], "Pause the flow")
        self.assertEqual(r["played0"]["count"], "Step 1 of 3: ")
        self.assertEqual(r["played0"]["live"], "Step 1 of 3. one")
        self.assertEqual(r["played"]["shown"], ["whole", 0, 1, 2], "one step at a time, and never round again")
        self.assertFalse(r["played"]["playing"])
        self.assertEqual(r["played"]["play"], "Play again from the first step")
        self.assertEqual(r["played"]["count"], "Step 3 of 3, the problem: ")

    def test_space_plays_and_pauses_arrows_step_the_caption_explains_and_escape_stops(self):
        r = self.play("normal")
        self.assertEqual(r["space"]["shown"][-1], 0, "space at the end plays it again from the first step")
        self.assertTrue(r["space"]["playing"])
        self.assertFalse(r["right"]["playing"], "stepping pauses")
        self.assertEqual(r["right"]["shown"][-1], 2)
        self.assertEqual(r["waited"]["shown"], r["right"]["shown"], "nothing moves while paused")
        self.assertEqual(r["explained"], [2])
        self.assertEqual(r["stopped"], {"active": False, "cleared": 1, "inPage": False, "focus": True, "timers": 0, "frames": 0})

    def test_space_on_the_whole_flow_pauses_the_conveyor_and_play_goes_step_by_step(self):
        r = self.play("normal")
        self.assertEqual(r["spaceWhole"]["shown"], ["whole"], "space keeps the whole flow")
        self.assertEqual(r["spaceWhole"]["held"], "true", "and holds it still")
        self.assertEqual(r["played0"]["shown"], ["whole", 0], "the Play button goes step by step")

    def test_with_less_motion_step_by_step_leaves_forward_to_press_again(self):
        r = self.play("reduced")
        self.assertTrue(r["played0"]["playHidden"], "nothing plays: Forward goes on a step")
        self.assertEqual(r["played0"]["fwdOff"], False, "and Forward has a step to go to")

    def test_with_less_motion_the_whole_path_shows_at_once_and_nothing_plays(self):
        r = self.play("reduced")
        self.assertEqual(r["start"]["shown"], ["whole"], "every step marked at once")
        self.assertFalse(r["start"]["playing"])
        self.assertEqual(r["start"]["play"], "Step by step: go through the flow one step at a time")
        self.assertEqual(r["played0"]["shown"], ["whole", 0], "step by step from the first step")
        self.assertFalse(r["played0"]["playing"])
        self.assertEqual(r["played"]["shown"], ["whole", 0], "nothing plays by itself")
        self.assertTrue(r["played0"]["playHidden"], "with less motion, Back and Forward step; there is nothing to play")

    def test_every_button_on_the_step_bar_is_an_icon_with_a_name_and_a_tooltip(self):
        r = self.play("normal")
        for st in ("start", "played0"):
            buttons = [b for b in r[st]["buttons"] if b["icon"]]
            # pause the whole flow, whole flow, stop; and why, overview and step by step (Back, Play, Forward are the toolbar's)
            self.assertEqual(len(buttons), 6)
            self.assertFalse({b["fb"] for b in buttons} & {"back", "play", "next"}, "the step bar no longer carries them")
            for b in buttons:
                self.assertTrue(b["label"] and b["tip"], b)
                self.assertIsNone(b["title"], "no native title: the quick tooltip alone, or two would show")
                self.assertEqual(b["tip"], b["label"], "the tooltip says what is heard")
            caption = [b for b in r[st]["buttons"] if not b["icon"] and b["fb"] != "mline"]
            self.assertEqual(len(caption), 1)
            self.assertTrue(all(b["hidden"] for b in r[st]["buttons"] if b["fb"] in ("why", "overview", "stepwise", "mline")),
                            "a flow with no account of how it happens shows none of its controls")
        def shown(st):
            return {b["fb"] for b in r[st]["buttons"] if b["icon"] and not b["hidden"]}
        self.assertEqual(shown("start"), {"hold", "stop"}, "the whole flow has its own pause")
        self.assertEqual(shown("played0"), {"whole", "stop"}, "step by step, a way back to the whole flow")
        self.assertIn("Press for an explanation of this step", [b for b in r["played0"]["buttons"] if not b["icon"]][0]["label"])
        self.assertIn("Press to go through it step by step", [b for b in r["start"]["buttons"] if not b["icon"]][0]["label"])
        self.assertTrue(r["start"]["backOff"], "nothing before the whole flow")
        whole = next(b for b in r["played0"]["buttons"] if b["fb"] == "whole")
        self.assertEqual(whole["label"], "Whole flow: show every step moving at once")


# A flow in a stand-in drawing: three lines of different lengths, apart from one another (the stage between), and
# a closing step. It records the moving dashes, the token, the frames asked for and the animations made.
DRAW_HARNESS = STANDIN + r"""
var shown = [], out = {}, cleared = 0;
function Line(n, x0, len) {
  var p = new El('path'); p.n = n;
  p.setAttribute('d', 'M' + x0 + ' 0H' + (x0 + len));
  p.getTotalLength = function () { return len; };
  p.getPointAtLength = function (l) { return { x: x0 + Math.max(0, Math.min(len, l)), y: 0 }; };
  return p;
}
var lines = { 1: Line(1, 0, 100), 2: Line(2, 130, 400), 3: Line(3, 560, 50) };
var host = new El('div'); host.classList.add('smv-host'); host.classList.add('smv-ready');
var wrap = new El('div'); document.body.appendChild(wrap);
var view = new El('g'), belts = new El('g'), top = new El('g'); view.appendChild(belts); view.appendChild(top);
var moved = [];
var inst = { host: host, wrap: wrap, isFull: function () { return false; }, exitFull: function () {},
  takeFlowBar: function (b) { wrap.appendChild(b); }, dropFlowBar: function () {}, flowSized: function () {},
  toStep: function (st, instant, gentle) { moved.push({ n: st.n || null, instant: !!instant, gentle: !!gentle }); },
  lineOf: function (st) { return st && st.n ? lines[st.n] : null; },
  stageAt: function (id) { return { b: { x: 115, y: 0 }, c: { x: 545, y: 0 }, d: { x: 625, y: 0 } }[id] || null; },
  stageName: function (id) { return { a: 'Open', d: 'Closed' }[id] || null; },
  pathFrom: function (n) { return n === 1 ? 'a' : null; },
  motionLayer: function () { return { belts: belts, top: top }; } };
window.SMV.adopt(inst);
function tokAt() {
  var t = top.children[0];
  if (!t) { return null; }
  var m = /translate\(([-\d.]+) ([-\d.]+)\)/.exec(t.getAttribute('transform') || '');
  return m ? { x: +m[1], y: +m[2], cls: t.className, hidden: t.getAttribute('display') === 'none' } : { x: null, cls: t.className };
}
var barEl = null;
function look() {
  barEl = barEl || document.querySelector('.smv-flow');
  var running = anims.filter(function (a) { return a.state === 'running'; }).length;
  var live = anims.filter(function (a) { return a.state !== 'idle'; });
  return { shown: shown.slice(),
           belts: belts.children.map(function (b) {
             return { d: b.getAttribute('d'), cls: b.className, dash: b.getAttribute('stroke-dasharray') };
           }),
           anims: live.map(function (a) {
             return { d: a.el.getAttribute('d'), kf: a.kf, dur: a.opts.duration,
                      it: a.opts.iterations === Infinity ? 'always' : a.opts.iterations, state: a.state };
           }),
           running: running, tok: tokAt(), toks: top.children.length, frames: pendingFrames(), timers: pendingTimers(),
           playing: barEl.classList.contains('playing'),
           live: barEl.querySelector('.smv-sr').textContent, text: barEl.querySelector('.smv-flow-text').textContent };
}
function press(fb) {
  var T = window.SMV.transport;
  if (fb === 'play') { return T.play(host); } if (fb === 'back') { return T.step(host, null, -1); } if (fb === 'next') { return T.step(host, null, 1); }
  var hit = null; barEl.walk(function (c) { if (c.getAttribute && c.getAttribute('data-fb') === fb) { hit = c; } }); hit.click(); }
window.SMV.flow({ title: 't',
  steps: [{ n: 1, state: 'b', caption: 'one' }, { n: 2, state: 'c', caption: 'two' }, { n: 3, state: 'd', caption: 'three', problem: true },
          { n: 3, state: 'd', end: true, caption: 'It finishes in Closed.' }],
  hostFor: function () { return host; }, show: function (i, whole) { shown.push(whole ? 'whole' : i); },
  explain: function () {}, clear: function () { cleared++; } });
out.start = look(); out.startMoved = moved.slice();
// Back in the whole flow while it is held: it stays held
press('hold'); key('ArrowLeft');
out.heldBack = look();
press('hold');
advance(2600 * 3);
out.waited = look();
// Play: step by step, the token travelling. Every frame, note where it is and whether it is there.
var track = [], gone = 0;
onFrame = function () { var t = tokAt(); if (!t || t.hidden) { gone++; } else { track.push(t.x); } };
press('play');
out.play = look();
advance(900);
out.mid = look();
advance(1700);
out.step2 = look();
advance(2600 * 3 + 200);
onFrame = null;
out.end = look(); out.track = track; out.gone = gone;
// Play again, then pause: everything still, however long
press('play'); advance(500);
key(' ');
out.paused = look();
advance(3000);
out.stillPaused = look();
key(' ');
out.resumed = look();
advance(300);
out.resumedLater = look();
press('whole');
out.whole = look();
advance(2600 * 2);
out.wholeWaited = look();
press('hold');
out.held = look();
press('hold');
out.unheld = look();
key('ArrowRight');
out.arrow = look();
// Next, a long wait on that step, then Play: the step gets its time, and the token travels on without a jump
var madeBefore = anims.length;
key('ArrowRight'); advance(10000);
var track2 = [], steps2 = [];
onFrame = function () { var t = tokAt(); if (t && !t.hidden) { track2.push(t.x); } steps2.push(shown[shown.length - 1]); };
press('play'); advance(2600);
onFrame = null;
out.chosenTrack = track2; out.chosenSteps = steps2; out.madeOnSteps = anims.length - madeBefore;
key('Escape');
out.stopped = look(); out.stopped.active = window.SMV.flowActive(); out.stopped.cleared = cleared;
out.framesAsked = framesAsked; out.made = anims.length;
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to play a flow")
class FlowMovement(unittest.TestCase):
    """The whole flow moving like a conveyor, then step by step with a token, in a stand-in drawing."""

    @classmethod
    def setUpClass(cls):
        cls.r = {}
        for mode in ("normal", "reduced"):
            done = subprocess.run([NODE, "-e", DRAW_HARNESS, str(VIEWER), mode], capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, done.stderr
            cls.r[mode] = json.loads(done.stdout)

    def test_the_whole_flow_moves_on_every_step_line_with_no_autoplay(self):
        r = self.r["normal"]
        s = r["start"]
        self.assertEqual(s["shown"], ["whole"])
        self.assertEqual(sorted(b["d"] for b in s["belts"]), sorted(["M0 0H100", "M130 0H530", "M560 0H610"]),
                         "one belt on every step's line, a line walked twice once")
        self.assertEqual(len(s["anims"]), 3)
        self.assertEqual(s["running"], 3)
        self.assertEqual(s["timers"], 0, "no autoplay timer")
        self.assertIsNone(s["tok"], "no token in the whole flow")
        self.assertIn("smv-belt-problem", next(b["cls"] for b in s["belts"] if b["d"] == "M560 0H610"), "the problem's line moves in red")
        self.assertEqual(s["text"], "4 steps, from “Open” to “Closed”.")
        self.assertEqual(s["live"], "Whole flow shown, 4 steps. Press Play to go step by step.")
        self.assertEqual(r["startMoved"], [{"n": 1, "instant": False, "gentle": True}], "the view moves only if the start is nowhere in it")
        w = r["waited"]
        self.assertEqual(w["shown"], ["whole"])
        self.assertEqual(w["running"], 3, "it keeps moving until the reader acts")

    def test_the_dashes_move_start_to_end_at_one_speed_whatever_the_length(self):
        anims = self.r["normal"]["start"]["anims"]
        speeds = set()
        for a in anims:
            first, last = a["kf"][0]["strokeDashoffset"], a["kf"][-1]["strokeDashoffset"]
            self.assertGreater(first, last, "a falling offset moves the dashes from the start of the line to its end")
            self.assertEqual(a["it"], "always")
            speeds.add(round((first - last) / a["dur"] * 1000, 6))
        self.assertEqual(len(speeds), 1, "the same speed on a line of 50, 100 and 400")
        self.assertTrue(80 <= speeds.pop() <= 120, "about 100 drawing units a second")
        dashes = {b["dash"] for b in self.r["normal"]["start"]["belts"]}
        self.assertEqual(len(dashes), 1)

    def test_play_goes_step_by_step_with_the_dashes_only_on_lines_reached(self):
        r = self.r["normal"]
        p = r["play"]
        self.assertEqual(p["shown"][-1], 0)
        self.assertTrue(p["playing"])
        self.assertEqual([b["d"] for b in p["belts"]], ["M0 0H100"], "only the lines reached so far move")
        self.assertEqual(p["timers"], 1, "autoplay")
        s2 = r["step2"]
        self.assertEqual(s2["shown"][-1], 1)
        self.assertEqual([(b["d"], b["cls"]) for b in s2["belts"]], [("M0 0H100", "smv-belt smv-belt-quiet"), ("M130 0H530", "smv-belt smv-belt-now")],
                         "the step done quieter, the current one strongly")
        e = r["end"]
        self.assertEqual(e["shown"][-1], 3)
        self.assertFalse(e["playing"], "it stops on its last step")
        self.assertEqual(e["tok"]["x"], 625, "the token rests on the end stage")
        self.assertIn("smv-tok-rest", e["tok"]["cls"], "with a gentle pulse")

    def test_the_token_travels_without_a_break_from_line_to_line_through_the_stage(self):
        r = self.r["normal"]
        self.assertEqual(r["gone"], 0, "the token is never taken away while the flow plays")
        tr = r["track"]
        self.assertTrue(tr)
        self.assertLess(max(abs(b - a) for a, b in zip(tr, tr[1:])), 12, "no jumps: it travels, never vanishes and reappears")
        self.assertTrue(0 < r["mid"]["tok"]["x"] < 100, "half way along the first line")
        self.assertTrue(120 <= r["step2"]["tok"]["x"] <= 140, "through the stage, at the start of the next line as its step begins")
        self.assertEqual(sorted(tr), tr, "always forwards, start to end")

    def test_pause_holds_every_movement_and_play_resumes(self):
        r = self.r["normal"]
        p, still = r["paused"], r["stillPaused"]
        self.assertFalse(p["playing"])
        self.assertEqual(p["running"], 0, "every dash animation paused")
        self.assertEqual(p["frames"], 0, "no frames asked for")
        self.assertEqual(p["timers"], 0)
        self.assertEqual(still["tok"], p["tok"], "the token stays where it was")
        self.assertEqual(still["shown"], p["shown"])
        q = r["resumed"]
        self.assertTrue(q["playing"])
        self.assertEqual(q["running"], len(q["anims"]))
        self.assertGreater(r["resumedLater"]["tok"]["x"], q["tok"]["x"], "and it travels on from where it stopped")

    def test_whole_flow_returns_to_the_conveyor_and_its_own_pause_holds_it(self):
        r = self.r["normal"]
        w = r["whole"]
        self.assertEqual(w["shown"][-1], "whole")
        self.assertEqual(len(w["belts"]), 3)
        self.assertEqual(w["toks"], 0, "no token in the whole flow")
        self.assertEqual(w["timers"], 0)
        self.assertEqual(r["wholeWaited"]["shown"], w["shown"], "no autoplay")
        self.assertEqual(r["held"]["running"], 0)
        self.assertEqual(r["unheld"]["running"], 3)
        self.assertEqual(r["arrow"]["shown"][-1], 0, "an arrow key goes step by step from the first step")
        self.assertFalse(r["arrow"]["playing"])

    def test_back_on_the_held_whole_flow_leaves_it_held(self):
        h = self.r["normal"]["heldBack"]
        self.assertEqual(h["running"], 0)
        self.assertEqual(h["shown"], ["whole"])

    def test_play_after_next_gives_the_step_its_time_and_the_token_no_jump(self):
        r = self.r["normal"]
        tr, steps = r["chosenTrack"], r["chosenSteps"]
        self.assertTrue(tr)
        self.assertLess(max(abs(b - a) for a, b in zip(tr, tr[1:])), 12, "it travels through the stage, never jumps")
        frames = round(2600 * (1 - 0.7) / 16) - 1
        self.assertEqual(set(steps[:frames]), {1}, "the chosen step stays for the rest of its time")
        self.assertIn(2, steps, "then the next step comes")

    def test_belts_on_lines_already_reached_keep_moving_unbroken(self):
        # three step lines, one made each as it is first reached: a step change never remakes a belt
        self.assertEqual(self.r["normal"]["madeOnSteps"], 2)

    def test_escape_takes_away_every_dash_and_the_token_and_leaves_nothing_running(self):
        st = self.r["normal"]["stopped"]
        self.assertFalse(st["active"])
        self.assertEqual(st["belts"], [])
        self.assertEqual(st["toks"], 0)
        self.assertEqual(st["anims"], [], "every animation cancelled")
        self.assertEqual(st["frames"], 0)
        self.assertEqual(st["timers"], 0)
        self.assertEqual(st["cleared"], 1)

    def test_with_less_motion_nothing_moves_and_the_steps_go_only_on_back_and_next(self):
        r = self.r["reduced"]
        self.assertEqual(r["made"], 0, "no animation is ever made")
        self.assertEqual(r["framesAsked"], 0, "no frame is ever asked for")
        self.assertEqual(r["start"]["belts"], [], "the marked path and its arrowheads show the way")
        self.assertEqual(r["start"]["shown"], ["whole"])
        self.assertEqual(r["play"]["shown"], ["whole", 0])
        self.assertFalse(r["play"]["playing"])
        self.assertEqual(r["play"]["tok"]["x"], 100, "the token sits still at the end of the step's line")
        self.assertEqual(r["end"]["shown"], ["whole", 0], "nothing plays by itself")
        self.assertNotIn("smv-tok-rest", r["play"]["tok"]["cls"])
        self.assertEqual(r["start"]["live"], "Whole flow shown, 4 steps. Press Next to go one step at a time.")
        self.assertEqual(r["stopped"]["toks"], 0)


class OnThePage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        assert run(cls.out, "render") == 0
        cls.raw = next(cls.out.glob("*.report.html")).read_text()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def hosts(self):
        return re.findall(r'<div class="smv-host" id="([^"]+)"[^>]*? data-g="([^"]*)">', self.raw)

    def test_every_drawn_machine_has_the_component_with_its_data_and_a_fallback(self):
        hosts = self.hosts()
        self.assertTrue(hosts)
        for hid, blob in hosts:
            g = json.loads(html.unescape(blob))
            ids = {s["id"] for s in g["states"]}
            self.assertEqual(len(ids), len(g["states"]), hid)
            for e in g["edges"]:
                self.assertIn(e["f"], ids, hid)
                self.assertIn(e["t"], ids, hid)
            if g["path"]:
                self.assertTrue(set(g["path"]) <= {e["n"] for e in g["edges"]}, hid)
        machines = re.findall(r'<section class="machine[^"]*" id="([^"]+)"', self.raw)
        self.assertTrue({"v-" + m for m in machines} & {h for h, _ in hosts})

    def test_every_drawing_on_the_page_has_its_own_id(self):
        ids = [h for h, _ in self.hosts()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_the_walk_reveals_a_section_before_it_builds_the_drawing_in_it_and_leaves_the_movement_to_the_drawing(self):
        mark = self.raw[self.raw.index("function mark(step,cls,at)"):]
        mark = mark[:mark.index("function draw(i,whole)")]
        self.assertNotIn("reveal(", mark)  # explainEdge shares mark(); it must not change the altitude
        draw = self.raw[self.raw.index("function draw(i,whole)"):]
        draw = draw[:draw.index("function explainStep")]
        self.assertLess(draw.index("reveal(sq)"), draw.index("mark(st,"))
        self.assertIn("SMV.flow({", self.raw, "the walk is the drawing's own flow")
        self.assertIn("show:function(i,whole){draw(i,whole);}", self.raw, "the whole flow marks every step at once")
        self.assertNotIn('id="w-play"', self.raw, "no second set of walk controls in the side panel")
        for gone in ("animateEdge", "class','tok'", ".tok{"):
            self.assertNotIn(gone, self.raw, "the page only marks; the drawing moves along the path")

    def test_boxes_on_the_page_hang_on_paths_the_drawing_has(self):
        seen = 0
        for hid, blob in self.hosts():
            g = json.loads(html.unescape(blob))
            ns = {e["n"] for e in g["edges"]}
            ids = {s["id"] for s in g["states"]}
            for b in g["boxes"]:
                seen += 1
                self.assertIn(b["kind"], ("outside", "sub", "unread"), hid)
                self.assertTrue(b["name"], hid)
                self.assertTrue(set(b["in"]) <= ns and set(b["out"]) <= ns, hid)
                if b["kind"] == "sub":
                    self.assertIn(b["state"], ids, hid)
        self.assertTrue(seen, "the shop fixture has entry points, so some drawing has an outside box")

    def test_the_component_ships_inside_the_page_with_no_outside_code(self):
        self.assertIn("window.SMV", self.raw)
        self.assertNotRegex(self.raw, r'<script[^>]+src=')

    @unittest.skipUnless(NODE, "needs node to check the script parses")
    def test_the_component_script_parses(self):
        done = subprocess.run([NODE, "--check", str(VIEWER)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class Hosts(unittest.TestCase):
    """The ids and fallbacks the report gives its drawings."""

    def ctx(self, *machines, findings=(), inventory=None, **extra):
        from smlib import render
        style = render._with_defaults(render.read_json(render.STYLE_FILE))
        mdl = model(*machines, findings=list(findings), repo="/tmp/none", bundle="t", **extra)
        return render, render.Ctx(mdl, style, "{path}", inventory)

    def boxed(self):
        """A payment machine started over HTTP, calling code the review skipped and code not in the repo, with one stage
        worked out in a machine of its own."""
        pay = machine("shop.pay:Payment", ["waiting", "charging", "paid"],
                      [{"from": "waiting", "to": "charging", "event": "POST /pay", "channel": "http", "entry": True},
                       {"from": "charging", "to": "paid", "event": "done", "emits": [{"event": "fees.table.lookup", "channel": "call"},
                                                                                    {"event": "courier.book", "channel": "call"}]}],
                      layer="workflow", initial=["waiting"])
        job = machine("shop.pay:charge_job", ["start", "end"], [{"from": "start", "to": "end", "event": "go"}], initial=["start"])
        links = [{"type": "refines", "from": "shop.pay:Payment@charging", "to": "shop.pay:charge_job", "resolved": True}]
        inventory = [{"path": "shop/pay.py", "status": "unchanged"},
                     {"path": "fees/table.py", "status": "ignored", "reason": "skipped as test data"}]
        return pay, job, self.ctx(pay, job, links=links, inventory=inventory)

    def test_black_boxes_of_all_three_kinds_come_from_the_model(self):
        pay, job, (render, ctx) = self.boxed()
        boxes = render.viewer_data(pay, ctx)["boxes"]
        by_kind = {}
        for b in boxes:
            by_kind.setdefault(b["kind"], []).append(b)
        self.assertEqual(set(by_kind), {"outside", "sub", "unread"})
        outside = by_kind["outside"][0]
        self.assertEqual((outside["name"], outside["in"], outside["out"]), ("Web clients (HTTP)", [1], []))
        self.assertIn("POST /pay", outside["purpose"])
        unread = {b["name"]: b for b in by_kind["unread"]}
        self.assertEqual(unread["fees/table.py"]["purpose"], "skipped as test data")
        self.assertEqual(unread["fees/table.py"]["out"], [2])
        self.assertEqual(unread["courier"]["purpose"], "its code is not in the repo")
        self.assertEqual(len({b["id"] for b in boxes}), len(boxes))

    def test_a_sub_process_box_links_to_its_machines_section(self):
        pay, job, (render, ctx) = self.boxed()
        sub = next(b for b in render.viewer_data(pay, ctx)["boxes"] if b["kind"] == "sub")
        self.assertEqual(sub["state"], "charging")
        self.assertEqual(sub["name"], render.plain.machine_title(job))
        section = render.machine_section(job, ctx)
        self.assertIn(f'id="{sub["href"][1:]}"', section)
        self.assertEqual(sub["href"], "#" + render.slug(job["id"]))

    def test_no_box_without_an_inventory_for_code_that_may_not_have_been_read(self):
        pay, job, _ = self.boxed()
        render, ctx = self.ctx(pay, job)
        self.assertNotIn("unread", {b["kind"] for b in render.viewer_data(pay, ctx)["boxes"]})

    def test_the_system_view_has_no_outside_box_and_a_focus_drawing_keeps_only_its_own(self):
        pay, job, (render, ctx) = self.boxed()
        system = dict(pay, id="architecture:system", generated=True)
        self.assertEqual(render.viewer_data(system, ctx)["boxes"], [])
        sub = dict(pay, states=[s for s in pay["states"] if s["id"] != "waiting"],
                   transitions=[t for t in pay["transitions"] if t["from"] != "waiting"])
        kinds = {b["kind"] for b in render.viewer_data(sub, ctx, {t["id"]: n for n, t in enumerate(pay["transitions"], 1)})["boxes"]}
        self.assertEqual(kinds, {"sub", "unread"})

    def test_an_in_repo_call_or_signal_with_no_sender_is_not_drawn_as_an_outside_system(self):
        m = machine("shop.orders:Order", ["new", "paid", "shipped", "held"],
                    [{"from": "new", "to": "paid", "event": "service.pay", "channel": "call"},
                     {"from": "paid", "to": "shipped", "event": "review", "channel": "signal"},
                     {"from": "paid", "to": "held", "event": "stock.short", "channel": "queue"}], initial=["new"])
        render, ctx = self.ctx(m)
        boxes = render.viewer_data(m, ctx)["boxes"]
        self.assertEqual([(b["kind"], b["in"]) for b in boxes], [("outside", [3])])  # only the queue message crosses the edge
        self.assertIn("stock.short", boxes[0]["purpose"])

    def test_paths_from_any_stage_and_where_paths_fail_reach_the_drawing(self):
        m = machine("t:Job", ["queued", "running", {"id": "crashed", "kind": "error"}, "done"],
                    [{"from": "queued", "to": "running", "event": "pick", "can_fail": True, "failure_to": "crashed"},
                     {"from": "running", "to": "done", "event": "finish"},
                     {"from": "*", "to": "crashed", "event": "worker lost"}], initial=["queued"])
        render, ctx = self.ctx(m)
        data = render.viewer_data(m, ctx)
        self.assertIn(("*", "crashed"), [(e["f"], e["t"]) for e in data["edges"]])
        self.assertEqual(data["fails"], [{"n": 1, "f": "queued", "t": "crashed"}])
        js = VIEWER.read_text()
        self.assertIn("(keep.has(e.f) || e.f === '*') && keep.has(e.t)", js, "focus keeps a stage's paths from any stage")
        self.assertIn("'class': 'smv-any'", js)
        self.assertNotIn("'class': 'node', 'data-any'", js)  # a marker is not a stage: find and focus never pick it

    def test_an_outside_box_does_not_repeat_its_kind_word_as_its_name(self):
        m = machine("t:Sync", ["idle", "done"], [{"from": "idle", "to": "done", "event": "push", "channel": "external", "entry": True}],
                    initial=["idle"])
        render, ctx = self.ctx(m)
        (box,) = render.viewer_data(m, ctx)["boxes"]
        self.assertNotEqual(box["name"].lower(), "outside system")

    def test_machine_ids_that_slug_alike_get_different_host_ids(self):
        a = machine("Auth.Login", ["idle", "done"], [{"from": "idle", "to": "done", "event": "go"}], initial=["idle"])
        b = machine("auth-login", ["idle", "done"], [{"from": "idle", "to": "done", "event": "go"}], initial=["idle"])
        render, ctx = self.ctx(a, b)
        ids = re.findall(r'class="smv-host" id="([^"]+)"', render.machine_section(a, ctx) + render.machine_section(b, ctx))
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2, ids)

    def test_machine_sections_that_slug_alike_get_their_own_anchor_and_links_reach_the_right_one(self):
        a = machine("Auth.Login", ["idle", "done"], [{"from": "idle", "to": "done", "event": "go"}], initial=["idle"], layer="workflow")
        b = machine("auth-login", ["idle", "done"], [{"from": "idle", "to": "done", "event": "go"}], initial=["idle"], layer="workflow")
        p = machine("shop.pay:Payment", ["waiting", "charging"], [{"from": "waiting", "to": "charging", "event": "go"}],
                    initial=["waiting"], layer="workflow")
        links = [{"type": "refines", "from": "shop.pay:Payment@charging", "to": "auth-login", "resolved": True}]
        render, ctx = self.ctx(a, b, p, links=links)
        ids = [re.search(r'<section class="machine[^"]*" id="([^"]+)"', render.machine_section(m, ctx)).group(1) for m in (a, b)]
        self.assertEqual(len(set(ids)), 2, ids)
        sub = next(x for x in render.viewer_data(p, ctx)["boxes"] if x["kind"] == "sub")
        self.assertEqual(sub["href"], "#" + ids[1])  # the second machine's own section, not the first's

    def test_a_sub_process_expanding_several_stages_is_one_box(self):
        pay = machine("shop.pay:Payment", ["waiting", "charging", "paid"],
                      [{"from": "waiting", "to": "charging", "event": "go"}, {"from": "charging", "to": "paid", "event": "done"}],
                      initial=["waiting"])
        job = machine("shop.pay:charge_job", ["start", "end"], [{"from": "start", "to": "end", "event": "go"}], initial=["start"])
        links = [{"type": "refines", "from": "shop.pay:Payment@" + st, "to": "shop.pay:charge_job", "resolved": True}
                 for st in ("waiting", "charging")]
        render, ctx = self.ctx(pay, job, links=links)
        subs = [x for x in render.viewer_data(pay, ctx)["boxes"] if x["kind"] == "sub"]
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["states"], ["waiting", "charging"])

    def test_an_outside_box_with_no_known_sender_says_what_it_is_and_says_unknown_once(self):
        m = machine("shop.orders:Order", ["new", "held"], [{"from": "new", "to": "held", "event": "stock.short", "channel": "queue"},
                                                           {"from": "held", "to": "new", "event": "stock.back", "channel": "queue"}],
                    initial=["new"])
        render, ctx = self.ctx(m)
        (box,) = render.viewer_data(m, ctx)["boxes"]
        self.assertEqual(box["name"], "Message queue")
        self.assertEqual((box["name"] + " " + box["purpose"]).lower().count("not found"), 1)
        self.assertNotIn("unknown sender", (box["name"] + box["purpose"]).lower())

    def test_an_outside_part_that_starts_and_receives_paths_is_one_box_saying_both(self):
        m = machine("shop.pay:on_reserved", ["waiting", "done"],
                    [{"from": "waiting", "to": "done", "event": "stock.reserved", "channel": "queue",
                      "emits": [{"event": "payment.charged", "channel": "queue"}]}], initial=["waiting"])
        render, ctx = self.ctx(m)
        (box,) = render.viewer_data(m, ctx)["boxes"]
        self.assertEqual((box["name"], box["in"], box["out"]), ("Message queue", [1], [1]))
        self.assertIn("stock.reserved", box["purpose"])
        self.assertIn("receives payment.charged", box["purpose"])

    def test_sub_processes_with_the_same_title_are_told_apart_by_their_module(self):
        pas = machine("smlib.shard:Component", ["missing", "done"], [{"from": "missing", "to": "done", "event": "go"}], initial=["missing"])
        subs = [machine(f"smlib.{mod}:pass_state", ["a", "b"], [{"from": "a", "to": "b", "event": "go"}], initial=["a"])
                for mod in ("simplify", "opportunities")]
        links = [{"type": "refines", "from": "smlib.shard:Component@missing", "to": x["id"], "resolved": True} for x in subs]
        render, ctx = self.ctx(pas, *subs, links=links)
        names = [b["name"] for b in render.viewer_data(pas, ctx)["boxes"] if b["kind"] == "sub"]
        self.assertEqual(len(set(names)), 2, names)
        self.assertTrue(names[0].startswith("simplify: "), names)

    def test_a_walk_naming_a_stage_the_machine_does_not_have_keeps_the_fallback(self):
        a = machine("m", ["idle", "done"], [{"from": "idle", "to": "done", "event": "go"}], initial=["idle"])
        render, ctx = self.ctx(a)
        ctx.walks["F1"] = [{"m": "m", "state": "ghost", "caption": "x"}]
        f = {"id": "F1", "machine": "m", "subject": "ghost", "severity": "high", "status": "real"}
        self.assertEqual(render.focus_parts(f, ctx), [])
        self.assertEqual(render.focus_drawing(f, ctx), "")

    def test_a_drawing_never_carries_characters_an_svg_file_cannot_hold(self):
        a = machine("m", ["idle\x01", "done"], [{"from": "idle\x01", "to": "done", "event": "go"}], initial=["idle\x01"])
        render, ctx = self.ctx(a)
        blob = json.dumps(render.viewer_data(a, ctx))
        self.assertNotIn("\\u0001", blob)



def contrast(a, b):
    def lum(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class StageColours(unittest.TestCase):
    """Stages are pale rounded boxes with a dark outline and dark names; the stage being followed or focused stands out."""

    @classmethod
    def setUpClass(cls):
        cls.js = VIEWER.read_text()
        cls.css = (VIEWER.parent / "viewer.css").read_text()
        cls.page = (VIEWER.parent / "render.py").read_text()

    def test_a_stage_is_pale_with_a_dark_outline_and_dark_words(self):
        self.assertIn("state: '#E6ECF7', stateLine: '#2B3A67', stateText: '#1B2547'", self.js)
        self.assertNotIn("state: '#5F6368'", self.js, "no flat grey stages")
        self.assertIn("stroke: edge, 'stroke-width': quiet ? 1 : 2", self.js, "a 2px outline")
        self.assertIn("box('end-ring', END_INSET, END_RADIUS, { fill: 'none', stroke: edge", self.js,
                      "an end's second outline is drawn in the outline's colour, not the pale fill")

    def test_the_stage_colours_pass_aa_on_the_drawings_ground(self):
        ground = "#FAFAF9"
        self.assertGreaterEqual(contrast("#1B2547", "#E6ECF7"), 4.5, "a stage's name on its fill")
        self.assertGreaterEqual(contrast("#2B3A67", ground), 3, "a stage's outline on the ground")
        self.assertGreaterEqual(contrast("#5F6368", "#E8EAED"), 4.5, "a stage off the path, its name on its fill")
        for sev in ("#B3261E", "#C2410C", "#9A5B00", "#5F6368", "#6E7378"):
            self.assertGreaterEqual(contrast("#FFFFFF", sev), 4.5, f"white words on a problem stage {sev}")
        self.assertGreaterEqual(contrast("#1A56DB", ground), 3, "the focus outline on the ground")

    def test_a_found_focused_or_followed_stage_has_a_blue_thicker_outline(self):
        self.assertIn(".smv-svg .node.smv-hit rect.body,.smv-svg .node:focus-visible rect.body{stroke:#1A56DB;stroke-width:3.5}", self.css)
        self.assertIn("svg.sm .node.hl-done rect,svg.sm .node.hl-now rect{stroke:HLCOL!important", self.page)
        self.assertIn("svg.sm .node.hl-problem rect{stroke:PROBLEMCOL!important", self.page)
        # the followed stage's body keeps the 3.5px outline it had as a circle (the page's general rule gives a rect 3)
        self.assertIn("svg.sm .node.hl-done rect.body,svg.sm .node.hl-now rect.body{stroke-width:3.5px!important}", self.css)
        # the page's rule colours every rect of a lit stage: its second outlines keep their own colour and weight
        self.assertIn("svg.sm g.node rect.end-ring{stroke:var(--smv-edge)!important", self.css)
        self.assertIn("svg.sm g.node rect.sev-ring{stroke:var(--smv-sev)!important", self.css)

    def test_the_plain_fallback_draws_its_stages_the_same_way(self):
        style = json.loads((ROOT / "skill/statemap/style/statemap.style.json").read_text())
        for kind in ("initial", "normal"):
            k = style["state_kinds"][kind]
            self.assertEqual((k["fill"], k["stroke"], k["text"]), ("#E6ECF7", "#2B3A67", "#1B2547"), kind)
        for kind in ("wait", "terminal"):
            self.assertEqual(style["state_kinds"][kind]["stroke"], "#2B3A67", kind)
        self.assertIn('stroke-dasharray="6 4"', self.page)

    def test_a_rebuilt_map_never_starts_at_the_drawings_full_size(self):
        # A full-size map copy squeezed the view to nothing after a direction switch, and the view needs a size
        # before the map can be sized again.
        mk = self.js[self.js.index("function buildMini()"):self.js.index("function miniNeeded()")]
        self.assertIn("miniSvg.setAttribute('width', was[0])", mk)
        self.assertLess(mk.index("miniSvg.setAttribute('width', was[0])"), mk.index("miniBody.appendChild(miniSvg)"))
        self.assertIn("updateMini();", mk[mk.index("miniBody.appendChild(miniSvg)"):])
        mini_css = re.search(r"\.smv-mini\{[^}]*\}", self.css).group(0)
        self.assertIn("max-width:60%", mini_css, "the map can never take the whole width")

    def test_the_closing_flow_step_shows_the_stage_it_finishes_in(self):
        parts = self.js[self.js.index("function stepParts(step)"):self.js.index("function stepBox(step)")]
        self.assertIn("step.end && step.state ? nodeFor(step.state)", parts)
        self.assertLess(parts.index("if (end) { return [end]; }"), parts.index("if (n && !step.problem)"),
                        "the end stage wins over the path into it")

    def test_no_two_stage_kinds_look_the_same(self):
        """Each kind of stage has its own look, and not by colour alone: the outline differs as well."""
        style = json.loads((ROOT / "skill/statemap/style/statemap.style.json").read_text())
        kinds = style["state_kinds"]
        looks = [(k["fill"], k["stroke"], k.get("outline", "solid"), k.get("stroke_width", 2)) for k in kinds.values()]
        self.assertEqual(len(set(looks)), len(looks), looks)
        same_colour = {}
        for k in kinds.values():
            same_colour.setdefault((k["fill"], k["stroke"]), []).append(k.get("outline", "solid"))
        for colours, outlines in same_colour.items():
            self.assertEqual(len(set(outlines)), len(outlines), f"kinds sharing {colours} must differ by outline")
        self.assertIn('"dashed": " (a dashed outline)"', self.page, "the legend says the outline in words too")
        self.assertIn("out[k] = merge(out[k], v)", self.page, "an older sidecar still gets each kind's outline")


PAN_HARNESS = r"""
global.window = { matchMedia: function () { return { matches: false, addEventListener: function () {} }; }, addEventListener: function () {} };
global.document = { readyState: 'complete', addEventListener: function () {}, querySelectorAll: function () { return []; } };
require(process.argv[process.argv.length - 1]);
var S = window.SMV, room = { l: 0, t: 0, r: 800, b: 500 }, out = {};
// in view, well clear of the edges: nothing moves
out.inView = S.panInto({ x: 100, y: 100, w: 200, h: 80 }, null, room, 1.5, -20, -30);
// off to the right: brought in by the least move, KEEP px clear of the edge
out.right = S.panInto({ x: 900, y: 100, w: 100, h: 50 }, null, room, 1, 0, 0);
// above the view: moved down only
out.above = S.panInto({ x: 100, y: -300, w: 100, h: 50 }, null, room, 1, 0, 0);
// near the edge but inside the margin: a small move
out.edge = S.panInto({ x: 770, y: 100, w: 20, h: 20 }, null, room, 1, 0, 0);
// wider than the view, its start already in view: kept; its start off view: its starting side brought in
out.wideIn = S.panInto({ x: 0, y: 100, w: 2000, h: 20 }, { x: 300, y: 110 }, room, 1, 0, 0);
out.wideOut = S.panInto({ x: 1000, y: 100, w: 2000, h: 20 }, { x: 1000, y: 110 }, room, 1, 0, 0);
// a covered part of the view (an explanation on the right) counts as out of view
out.covered = S.panInto({ x: 600, y: 100, w: 100, h: 50 }, null, { l: 0, t: 0, r: 420, b: 500 }, 1, 0, 0);
out.fit = [S.fitScale({ w: 100, h: 100 }, { w: 800, h: 600 }), S.fitScale({ w: 1600, h: 300 }, { w: 800, h: 600 })];
out.dir = [S.openingDir(0.9, 0.95, false), S.openingDir(0.9, 0.8, true), S.openingDir(1, 1, false), S.openingDir(1, 1, true),
           S.openingDir(0.5, 0.56, false)];
// opening whole: the view's height from openHeight, then the fit; for tall, wide and small drawings, laptop to big screen, and a phone
out.opens = [];
[[314, 897], [1249, 1858], [2571, 595], [100, 80], [751, 1433], [233, 4000]].forEach(function (d) {
  [[930, 720, false, 0], [930, 768, false, 0], [1500, 1200, false, 0], [281, 812, true, 0], [281, 812, true, 150]].forEach(function (v) {
    var l = { w: d[0], h: d[1] }, h = S.openHeight(l, v[0], v[1], v[2], v[3]), s = S.fitScale(l, { w: v[0], h: h });
    out.opens.push({ l: l, w: v[0], ih: v[1], phone: v[2], under: v[3], h: h, s: s });
  });
});
out.CHROME_ROOM = S.CHROME_ROOM;
// the toolbar's place: the column in a landscape viewport, the row in a portrait one, and on a phone always the row
out.modes = [[true, false], [false, false], [true, true], [false, true]].map(function (v) { return S.toolbarMode(v[0], v[1]); });
// modeScales: the two fitted scales, then the mode they choose, for tall, wide and small drawings
out.ms = {};
[['tall', 233, 4000], ['wide', 2571, 595], ['small', 100, 80], ['big', 1249, 1858]].forEach(function (d) {
  var l = { w: d[1], h: d[2] }, dm = { bw: 46, th: 43 };
  out.ms[d[0]] = { sc: S.modeScales(l, 930, 768, dm, false, null), wide: S.modeScales(l, 930, 768, { bw: 200, th: 43 }, false, null) };
});
out.msFull = [S.modeScales({ w: 233, h: 4000 }, 930, 768, { bw: 46, th: 43 }, false, { h: 600, mode: 'bottom' }),
              S.modeScales({ w: 233, h: 4000 }, 930, 768, { bw: 46, th: 43 }, false, { h: 600, mode: 'side' })];
out.aria = [S.toolbarAria('side'), S.toolbarAria('bottom')];
out.extra = [S.openHeight({ w: 233, h: 4000 }, 884, 768, false, 0, 43) - S.openHeight({ w: 233, h: 4000 }, 884, 768, false, 0, 0),
             S.openHeight({ w: 100, h: 80 }, 884, 768, false, 0, 43), S.openHeight({ w: 100, h: 80 }, 884, 768, false, 0, 0),
             S.openHeight({ w: 233, h: 4000 }, 884, 768, true, 0, 43) - S.openHeight({ w: 233, h: 4000 }, 884, 768, true, 0, 0)];
// a panel's floor: a wide drawing in a narrow frame is as tall as it is at the floor scale, not as it is squeezed to the width
out.floor = [S.openHeight({ w: 1400, h: 600 }, 360, 1300, false, 0, 0), S.openHeight({ w: 1400, h: 600 }, 360, 1300, false, 0, 0, 0.9),
             S.openHeight({ w: 300, h: 600 }, 360, 1300, false, 0, 0, 0.9), S.PANEL_FLOOR];
// the column's overflow into More: each control 36px, a 4px gap, More 36px; the first to go are the ones the row spills first
var order = ['fit', 'zout', 'zin', 'actual', 'dir', 'words', 'find', 'focus', 'play', 'full', 'copy', 'map'];
var spillOrder = ['copy', 'map', 'actual', 'dir', 'words', 'focus', 'find', 'play', 'zout', 'zin', 'full', 'fit'];
var sizes = {}; order.forEach(function (k) { sizes[k] = 36; }); sizes.play = 0;  // Show the flow is hidden where the page has none
function spill(room) { return S.spillFor(order, spillOrder, sizes, 36, room, 4); }
out.spill = { roomy: spill(496), exact: spill(476), one: spill(475), still_one: spill(436), two: spill(435), tiny: spill(0), small: spill(300) };
// a hidden control takes no room, and the order given is the order they go
var hidden = {}; order.forEach(function (k) { hidden[k] = 36; }); hidden.copy = 0; hidden.map = 0;
out.spillHidden = S.spillFor(order, spillOrder, hidden, 36, 400, 4);
// Back, Play and Forward go into More together, or stay together on the bar: never one or two of the three
var order3 = ['fit', 'back', 'play', 'fwd', 'find', 'copy'], spill3 = ['copy', 'find', 'back', 'fwd', 'play', 'fit'];
var sizes3 = {}; order3.forEach(function (k) { sizes3[k] = 36; });
out.together = [100, 140, 180, 220].map(function (room) { return S.spillFor(order3, spill3, sizes3, 36, room, 4, ['back', 'play', 'fwd']); });
out.apart = S.spillFor(order3, spill3, sizes3, 36, 140, 4);
// a phone: the step is in view but the note on its line sits just above the view; then a step too tall to share it
var phone = { l: 0, t: 0, r: 375, b: 300 };
out.noteBox = { x: 40, y: 10, w: 170, h: 14 };
out.notePan = S.panWith({ x: 60, y: 150, w: 120, h: 60, start: { x: 60, y: 150 } }, out.noteBox, phone, 1, 0, -30);
out.tallPan = S.panWith({ x: 60, y: 40, w: 120, h: 900, start: { x: 60, y: 40 } }, out.noteBox, phone, 1, 0, -500);
out.noNote = S.panWith({ x: 100, y: 100, w: 200, h: 80 }, null, room, 1.5, -20, -30);
out.phone = phone;
out.KEEP = S.KEEP; out.TIP_MS = S.TIP_MS;
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to run the viewer's view rules")
class ViewRules(unittest.TestCase):
    """A flow keeps the reader's zoom and moves only as far as it must; a drawing opens the way round it shows larger."""

    @classmethod
    def setUpClass(cls):
        done = subprocess.run([NODE, "-e", PAN_HARNESS, str(VIEWER)], capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.r = json.loads(done.stdout)
        cls.js = VIEWER.read_text()

    def test_a_step_already_in_view_leaves_the_view_where_it_is(self):
        self.assertEqual(self.r["inView"], {"tx": -20, "ty": -30})

    def test_a_step_out_of_view_moves_the_view_by_the_least_that_brings_it_in(self):
        self.assertEqual(self.r["KEEP"], 40)
        self.assertEqual(self.r["right"], {"tx": -(1000 - 760), "ty": 0}, "its right edge 40px inside the view")
        self.assertEqual(self.r["above"], {"tx": 0, "ty": 340}, "down only, its top 40px inside")
        self.assertEqual(self.r["edge"], {"tx": -30, "ty": 0})
        self.assertEqual(self.r["covered"]["ty"], 0)
        self.assertEqual(self.r["covered"]["tx"], -(700 - 380), "clear of what covers the view")

    def test_the_note_on_a_steps_line_is_brought_into_a_small_view_with_the_step(self):
        r, ph = self.r["noteBox"], self.r["phone"]
        for key in ("notePan", "tallPan"):
            to = self.r[key]
            y0, x0 = r["y"] + to["ty"], r["x"] + to["tx"]
            self.assertTrue(ph["t"] <= y0 and y0 + r["h"] <= ph["b"] and ph["l"] <= x0 and x0 + r["w"] <= ph["r"],
                            f"{key}: the note is inside the visible view, not clipped by its edge")
        self.assertGreaterEqual(150 + self.r["notePan"]["ty"], 0, "and the step stays in view as well")
        self.assertEqual(self.r["noNote"], self.r["inView"], "without a note it is panInto as before")
        into = self.js[self.js.index("function flowInView("):self.js.index("function flowCaption(")]
        self.assertIn("inst.notePlace(st, m.mark)", into)
        self.assertIn("inst.toStep(st, reduced(), gentle, note)", into)

    def test_a_step_larger_than_the_view_brings_in_where_it_starts(self):
        self.assertEqual(self.r["wideIn"]["tx"], 0, "its start is in view: nothing moves")
        self.assertEqual(self.r["wideOut"]["tx"], 40 - 1000, "its starting side, 40px inside")

    def test_a_flow_never_changes_the_zoom(self):
        flow = self.js[self.js.index("function glide(box, instant, also)"):self.js.index("this.takeFlowBar")]
        for bad in ("scale =", "setScale(", "fit(", "opening(", "build(", "sizePort("):
            self.assertNotIn(bad, flow, f"a flow's step must not call {bad}")
        self.assertIn("panWith(box, also, freeRoom(), scale, tx, ty)", flow)
        self.assertIn("if (instant) { tx = x1; ty = y1; apply(); return; }", flow, "at once when motion is kept down")
        resized = self.js[self.js.index("function resized()"):self.js.index("/* the map:")]
        self.assertIn("!wrapEl.classList.contains('smv-flowing')", resized, "a size change while a flow plays keeps the zoom")
        self.assertIn("if (laidOut) { touched = true; }", self.js[self.js.index("this.takeFlowBar"):self.js.index("this.flowSized")])
        page = (VIEWER.parent / "render.py").read_text()
        draw = page[page.index("function draw(i,whole){"):page.index("function explainStep(")]
        for bad in ("fit", "setScale", "scale", "SMV.start"):
            self.assertNotIn(bad, draw, "marking a step never refits its drawing")
        room = self.js[self.js.index("function freeRoom()"):self.js.index("function markMini(")]
        for part in ("flowBar", ".ctx.ctx-in-view"):
            self.assertIn(part, room, "the step bar and an explanation in the view are not room to show a step")

    def test_a_drawing_opens_the_way_round_it_shows_larger_never_past_actual_size(self):
        self.assertEqual(self.r["fit"], [1, 0.5], "a small drawing opens at actual size, never enlarged")
        self.assertEqual(self.r["dir"], ["TB", "LR", "LR", "TB", "TB"])
        self.assertNotIn("1.15", self.js, "no bias towards left to right")
        self.assertIn("opts.dir = openingDir(bestScale(flr.ext), bestScale(ftb.ext), phone());", self.js,
                      "the way round is judged on the drawing with its frame, where the toolbar will stand")
        port = self.js[self.js.index("function modeScales("):self.js.index("function toolbarAria(")]
        self.assertNotIn("miniState()", port, "it opens whole, so no map takes room beside it")
        self.assertIn("openHeight(l, W, ih, onPhone, 0, 0)", port, "the height the view will really have, with the toolbar above it")
        self.assertIn("openHeight(l, W - dims.bw, ih, onPhone, 0, dims.th)", port, "and with the toolbar beside it, the row's height given back")
        self.assertIn("desiredMode() === 'side' ? sc.side : sc.bottom", self.js, "judged with the toolbar where it will stand")

    def test_every_drawing_opens_whole_fitted_to_the_screen(self):
        opening = self.js[self.js.index("function opening()"):self.js.index("function fit(most, whole)")]
        self.assertIn("fit(1);", opening, "the whole drawing, never past actual size")
        for bad in ("scale =", "tx =", "READABLE"):
            self.assertNotIn(bad, opening, "no zoomed-in opening for a large drawing")
        self.assertNotIn("READABLE", self.js, "no smallest size: the drawing always opens whole")
        self.assertIn("return openHeight(l, w || host.clientWidth || 600, screenH(), phone(), under, extra, readableFloor());", self.js)
        self.assertIn("function screenH() { return fixedHeight && !isFull() ? EMBED_IH : window.innerHeight; }", self.js,
                      "the real screen's height, except in a chat panel, which sizes from its content")

    def test_turning_labels_and_focus_refit_like_the_opening_never_past_actual_size(self):
        for call in ("setDirBtn(); build(); opening();", "setLabBtn(); build(); opening();",
                     "focusOn = null; picking = false; build(); opening();", "setFocusBtn(); build(); opening();"):
            self.assertIn(call, self.js)
        self.assertNotIn("build(); fit();", self.js, "a rebuilt drawing opens whole at most actual size, like the first time")
        self.assertIn("add('fit', control('Fit', 'Fit the whole drawing in view', 'fit', function () { fit(undefined, true); }));", self.js,
                      "only the Fit control may enlarge a small drawing a little")

    def test_an_open_menu_moves_with_the_column_when_labels_change_its_width(self):
        prefs = self.js[self.js.index("this.prefsChanged = function"):self.js.index("var labelsSeen = null;")]
        self.assertIn("if (!menu.hidden) { placeMenu(); }", prefs)

    def test_a_toolbar_that_does_not_fit_its_column_overflows_into_more_never_changes_place(self):
        self.assertNotIn("BAR_CH", self.js, "the column no longer has to hold every control to be chosen: More takes the rest")
        reflow = self.js[self.js.index("function reflow()"):self.js.index("function placeMenu()")]
        self.assertIn("spillFor(", reflow)

    def test_inside_a_viewer_the_scales_are_worked_out_with_this_screens_sizes(self):
        # the pure modeScales needs the stage width, the screen and the toolbar's sizes; called with a layout alone it
        # threw on every drawing's first build, so every call inside a viewer goes through modeScalesNow
        import re
        calls = re.findall(r"(?<![\w.])modeScales\(([^)]*)\)", self.js)
        self.assertEqual([c for c in calls if not c.startswith("l, W, ih, dims") and not c.startswith("l, W, screenH(")], [],
                         "modeScales is called only with all its arguments")

    def test_the_opening_view_shows_the_drawing_whole_and_leaves_room_for_its_controls(self):
        for o in self.r["opens"]:
            lay, w, h, s = o["l"], o["w"], o["h"], o["s"]
            with self.subTest(o=o):
                self.assertLessEqual(s, 1, "never past actual size")
                self.assertLessEqual(lay["w"] * s, w + 1e-6, "whole across")
                self.assertLessEqual(lay["h"] * s, h + 1e-6, "whole down")
                if not o["phone"]:
                    self.assertLessEqual(h + self.r["CHROME_ROOM"], o["ih"], "the toolbar and a flow's step bar fit the screen with it")
                    if lay["w"] <= w and lay["h"] + 16 <= h:
                        self.assertEqual(s, 1, "a drawing that fits at actual size opens at actual size")
                else:
                    self.assertLessEqual(h + o["under"], o["ih"] * 0.82 + 1e-6, "on a phone the step bar fits under it")
        big = [o for o in self.r["opens"] if o["ih"] == 1200 and o["l"]["h"] == 4000][0]
        self.assertGreater(big["h"], 800, "a tall screen is used, with no fixed cap")

    def test_the_toolbar_stands_where_the_viewport_runs_not_where_the_drawing_suits(self):
        # [landscape, not phone], [portrait, not phone], [landscape, phone], [portrait, phone]
        self.assertEqual(self.r["modes"], ["side", "bottom", "bottom", "bottom"],
                         "a left column in landscape, a bottom row in portrait; a phone always the row")
        self.assertIn("function desiredMode() { return toolbarMode(landscape(), phone()); }", self.js)
        self.assertIn("window.innerWidth > screenH()", self.js, "landscape means wider than tall")

    def test_a_panel_never_squeezes_a_wide_drawing_below_a_readable_size(self):
        """M3b review: at 360 px the stages' names were 4.6 px. In a panel the drawing keeps a floor scale; the rest is a drag away."""
        squeezed, floored, narrow, floor = self.r["floor"]
        self.assertAlmostEqual(squeezed, 600 * 360 / 1400 + 16, delta=0.5, msg="without a floor, the drawing is squeezed to the width")
        self.assertAlmostEqual(floored, 600 * floor + 16, delta=0.5, msg="with it, the view is as tall as the drawing is at the floor")
        self.assertAlmostEqual(narrow, 600 + 16, delta=0.5, msg="a drawing that already fits is not enlarged by the floor")
        self.assertGreaterEqual(floor * 12.5, 11, "the stages' names (12.5px) are 11px or more at the floor")
        self.assertIn("floor = whole ? 0 : readableFloor()", self.js, "the Fit control still shows all of it")
        self.assertIn("function readableFloor() { return fixedHeight ? PANEL_FLOOR : 0; }", self.js,
                      "only a panel has a floor; a page's own drawing is unchanged")

    def test_the_freed_row_height_is_given_to_the_view_only_in_side_mode(self):
        grow, small_with, small_without, phone = self.r["extra"]
        self.assertEqual(grow, 43, "a tall drawing's view is taller by the row's height")
        self.assertEqual(small_with, small_without, "a small drawing's view is no taller than it needs")
        self.assertEqual(phone, 0, "a phone ignores it: its toolbar is never at the side")
        self.assertIn("(extra || 0)", self.js[self.js.index("function openHeight("):self.js.index("function toolbarMode(")])
        self.assertIn("openHeight(l, W - dims.bw, ih, onPhone, 0, dims.th)", self.js)
        self.assertIn("portHeight(ext, stage.clientWidth - sideW(), barMode === 'side' ? dims.th : 0)", self.js)

    def test_a_zoomed_drawing_keeps_its_toolbar_until_the_viewport_turns(self):
        resized = self.js[self.js.index("function resized()"):self.js.index("/* the frame's own controls")]
        self.assertNotIn("chooseMode", resized, "a drawing the reader moved is not refitted, so its toolbar stays")
        settle = self.js[self.js.index("function settleMode()"):self.js.index("this.resized = function")]
        self.assertIn("barMode === desiredMode()", settle, "nothing happens unless the viewport has turned")
        self.assertIn("chooseMode();", settle)
        self.assertIn("chooseMode();\n      fit(1);", self.js[self.js.index("function opening()"):self.js.index("function fit(most, whole)")])
        self.assertEqual(self.js.count("setTimeout(function () { chooseMode(); fit();"), 4, "full screen in and out, whichever way it is reached")
        self.assertIn("var changed = p.labels !== labelsSeen", self.js, "Show labels widens the column: an untouched drawing is fitted again")

    def test_the_column_overflows_into_more_in_the_order_the_row_does(self):
        sp = self.r["spill"]
        for key in ("roomy", "exact"):
            self.assertEqual(sp[key], [], "everything fits: nothing goes into More")
        self.assertEqual(sp["one"], ["copy"], "Copy goes first")
        self.assertEqual(sp["still_one"], ["copy"])
        self.assertEqual(sp["two"], ["copy", "map"])
        self.assertEqual(sp["small"], ["copy", "map", "actual", "dir", "words"], "in the order the row spills")
        self.assertEqual(sp["tiny"], ["copy", "map", "actual", "dir", "words", "focus", "find", "zout", "zin", "full", "fit"],
                         "even every control goes if the column is tiny; More stays, and a hidden control is never listed")
        self.assertEqual(self.r["spillHidden"], ["actual"], "a hidden control takes no room and is not spilled")
        spill_row = re.search(r"var SPILL = \[([^\]]*)\]", self.js).group(1).replace("'", "").replace(" ", "").split(",")
        self.assertEqual(spill_row[:5], ["copy", "map", "actual", "dir", "words"])
        reflow = self.js[self.js.index("function reflow()"):self.js.index("function placeMenu()")]
        self.assertIn("spillFor(ORDER, SPILL, sizes, moreBtn.offsetHeight, bar.clientHeight - pad, gap, TRANSPORT)", reflow)
        self.assertIn("spillUnit(SPILL[i], TRANSPORT)", reflow, "the row spills them as one too")
        self.assertIn("var TRANSPORT = ['back', 'play', 'fwd'];", self.js)
        # 36px a control, 4px gaps, More 36px, room for 140px: spilled one at a time, Back and Forward go and Play stays, which splits the trio
        self.assertEqual(self.r["apart"], ["copy", "find", "back", "fwd"], "without the rule the trio is split")
        for room, spilled in zip((100, 140, 180, 220), self.r["together"]):
            on = {"back", "play", "fwd"} - set(spilled)
            self.assertIn(len(on), (0, 3), f"room {room}: the three stay or go together, not {sorted(on)}")
        self.assertEqual(spill_row[5:8], ["focus", "find", "back"], "Back, Forward and Play go into More before the zoom controls")
        self.assertIn("bar.scrollWidth > bar.clientWidth + 1", reflow, "the row spills as before")
        self.assertIn("bar.style.height = view.offsetHeight + 'px'", reflow, "the column is as tall as the view, never taller")

    def test_the_scales_for_each_toolbar_place(self):
        ms = self.r["ms"]
        self.assertGreaterEqual(ms["tall"]["sc"]["side"], ms["tall"]["sc"]["bottom"], "a tall drawing loses nothing to the column: the row's height comes back")
        self.assertLess(ms["wide"]["sc"]["side"], ms["wide"]["sc"]["bottom"], "a wide drawing fitted by width is narrower beside a column")
        self.assertEqual(ms["small"]["sc"], {"bottom": 1, "side": 1})
        self.assertLessEqual(ms["tall"]["wide"]["side"], ms["tall"]["sc"]["side"], "a wider column never makes the drawing larger")
        full_bottom, full_side = self.r["msFull"]
        self.assertGreaterEqual(full_bottom["side"], full_bottom["bottom"], "in full screen from the row, the freed row height is added")
        self.assertLessEqual(full_side["bottom"], full_side["side"], "the view already stands with the column: the row would take its height")
        self.assertIn("modeScales(l, W, screenH(), dims, phone(), isFull() ? snap : null)", self.js)
        self.assertIn("modeScales: modeScales", self.js)

    def test_labels_turned_on_widen_a_column_that_is_not_refitted(self):
        pc = self.js[self.js.index("this.prefsChanged = function"):self.js.index("var labelsSeen = null;")]
        self.assertIn("measureBar(); bar.style.width = dims.bw + 'px';", pc, "the column is measured again and takes its new width")
        self.assertIn("barMode === 'side'", pc)
        self.assertIn("apply()", pc, "a zoomed or panned drawing takes the new view size")

    def test_the_toolbar_says_which_way_it_runs(self):
        self.assertEqual(self.r["aria"], ["vertical", "horizontal"])
        self.assertIn("wrapEl.insertBefore(bar, stage.nextSibling); wrapEl.insertBefore(menu, bar.nextSibling)", self.js,
                      "the row stands under the drawing, the menu after it")
        self.assertIn("bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-orientation', 'horizontal');", self.js)
        mode = self.js[self.js.index("function setBarMode("):self.js.index("function measureBar(")]
        self.assertIn("bar.setAttribute('aria-orientation', toolbarAria(m));", mode)
        self.assertIn("stage.insertBefore(bar, stage.firstChild)", mode, "beside the view, first in focus order as before")
        self.assertIn("stage.insertBefore(menu, bar.nextSibling)", mode, "the menu follows the column in focus order")

    def test_the_column_looks_like_the_row_turned_and_the_menu_and_find_open_beside_it(self):
        css = (VIEWER.parent / "viewer.css").read_text()
        col = re.search(r"\.smv\.smv-side \.smv-bar\{[^}]*\}", css).group(0)
        for part in ("flex-direction:column", "border-right:1px solid #E3E5E8", "border-bottom:0", "border-top:0", "overflow:visible"):
            self.assertIn(part, col)
        self.assertIn(".smv.smv-side .smv-bar .smv-more{margin:auto 0 0}", css, "More at the foot")
        find = re.search(r"\.smv\.smv-side \.smv-bar \.smv-find\{[^}]*\}", css).group(0)
        for part in ("position:absolute", "left:calc(100% + 8px)"):
            self.assertIn(part, find, "Find floats to the right of its button, so the column keeps its width")
        place = self.js[self.js.index("function placeMenu()"):self.js.index("function toggleMenu(")]
        self.assertIn("menu.style.left = left + 'px'", place, "the menu opens to the right of the column")
        self.assertIn("menu.style.bottom = Math.max(4, Math.round(wr.bottom - br.bottom))", place, "level with More")
        self.assertIn("br.bottom - wr.top", place, "and never above the viewer")
        self.assertNotIn("line-clamp", css)
        self.assertNotIn("text-overflow", css, "no text cut with an ellipsis")
        self.assertIn(".smv.smv-side .ctx.ctx-in-view{top:8px}", css, "no row above the view to clear")


TIP_HARNESS = FLOW_HARNESS[:FLOW_HARNESS.index("require(process.argv")] + r"""
El.prototype.closest = function (sel) {
  var a = /^\[([\w-]+)\]$/.exec(sel);
  for (var x = this; x && x.getAttribute; x = x.parentNode) { if (a && x.getAttribute(a[1]) !== null) { return x; } }
  return null;
};
El.prototype.getBoundingClientRect = function () { return this.rect || { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; };
El.prototype.matches = function () { return !!this.keyed; };
El.prototype.offsetWidth = 60; El.prototype.offsetHeight = 22;  // the tooltip's own size
document.documentElement = { clientWidth: 400, clientHeight: 300 };
document.fullscreenElement = null;
var winListeners = {};
window.addEventListener = function (t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); };
require(process.argv[process.argv.length - 2]);
function fire(t, e) { (document.listeners[t] || []).forEach(function (fn) { fn(e); }); }
// the page-wide handlers go in with the first drawing or flow
window.SMV.flow({ steps: [{ n: 1, caption: 'x' }], hostFor: function () { return null; }, show: function () {}, clear: function () {} });
window.SMV.stopFlow();
var b = new El('button'); b.setAttribute('data-tip', 'Zoom in'); b.setAttribute('aria-label', 'Zoom in');
b.rect = { left: 380, top: 270, right: 396, bottom: 290, width: 16, height: 20 };
var icon = new El('svg'); b.appendChild(icon); document.body.appendChild(b);
function tip() { return document.querySelector('.smv-tip'); }
var out = {};
fire('pointerover', { target: icon, pointerType: 'mouse' });
advance(window.SMV.TIP_MS - 1); out.early = !!tip() && !tip().hidden;
advance(1); var t = tip(); out.shown = !!t && !t.hidden; out.text = t && t.textContent;
out.role = t && t.getAttribute('role'); out.hiddenFromReaders = t && t.getAttribute('aria-hidden');
out.describedby = b.getAttribute('aria-describedby');
out.top = parseFloat(t.style.top); out.left = parseFloat(t.style.left);
fire('keydown', { key: 'Escape', target: b }); out.escape = t.hidden;
fire('pointerover', { target: b, pointerType: 'touch' }); advance(1000); out.touch = t.hidden;
var full = new El('div'); document.body.appendChild(full); document.fullscreenElement = full;
b.keyed = true; fire('focusin', { target: b }); out.focusAtOnce = !t.hidden; out.inFull = t.parentNode === full;
document.activeElement = b;
fire('click', { target: icon, detail: 0 }); out.keyPressHides = t.hidden; advance(1); out.keyPressBack = !t.hidden;
fire('click', { target: icon, detail: 1 }); advance(1); out.mousePressGone = t.hidden;
fire('focusout', { target: b }); out.blur = t.hidden;
// a button in the column at the side: the tooltip opens to its right, level with it, never over it
document.fullscreenElement = null;
var col = new El('div'); col.setAttribute('role', 'toolbar'); col.setAttribute('aria-orientation', 'vertical'); document.body.appendChild(col);
var cb = new El('button'); cb.setAttribute('data-tip', 'Fit the whole drawing in view'); col.appendChild(cb);
cb.rect = { left: 10, top: 100, right: 44, bottom: 134, width: 34, height: 34 };
var cicon = new El('svg'); cb.appendChild(cicon);
fire('pointerover', { target: cicon, pointerType: 'mouse' }); advance(window.SMV.TIP_MS);
out.side = { left: parseFloat(t.style.left), top: parseFloat(t.style.top), shown: !t.hidden };
fire('pointerout', { target: cicon, relatedTarget: null });
cb.rect = { left: 10, top: -10, right: 44, bottom: 24, width: 34, height: 34 };  // at the very top: kept inside the screen
fire('pointerover', { target: cicon, pointerType: 'mouse' }); advance(window.SMV.TIP_MS);
out.sideTop = parseFloat(t.style.top);
fire('pointerout', { target: cicon, relatedTarget: null });
col.setAttribute('aria-orientation', 'horizontal'); cb.rect = { left: 10, top: 100, right: 44, bottom: 134, width: 34, height: 34 };
fire('pointerover', { target: cicon, pointerType: 'mouse' }); advance(window.SMV.TIP_MS);
out.rowTop = parseFloat(t.style.top); out.rowLeft = parseFloat(t.style.left);
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to run the tooltip")
class QuickTooltip(unittest.TestCase):
    """One quick tooltip for the page, in place of the browser's slow title."""

    @classmethod
    def setUpClass(cls):
        done = subprocess.run([NODE, "-e", TIP_HARNESS, str(VIEWER), "normal"], capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.r = json.loads(done.stdout)
        cls.js = VIEWER.read_text()
        cls.css = (VIEWER.parent / "viewer.css").read_text()

    def test_no_control_has_a_native_title(self):
        self.assertNotRegex(self.js, r"\.title = |setAttribute\('title'", "a title would show a second, slow tooltip")
        self.assertIn("fb.cap.setAttribute('data-tip', 'Explain this step')", self.js)

    def test_it_shows_after_a_short_rest_and_names_the_control_once(self):
        self.assertIn("var TIP_MS = 250", self.js)
        self.assertFalse(self.r["early"])
        self.assertTrue(self.r["shown"])
        self.assertEqual(self.r["text"], "Zoom in")
        self.assertEqual(self.r["role"], "tooltip")
        self.assertEqual(self.r["hiddenFromReaders"], "true", "the aria-label is the name: it is not heard twice")
        self.assertIsNone(self.r["describedby"])

    def test_it_sits_clear_of_the_control_and_inside_the_screen(self):
        self.assertLess(self.r["top"], 270, "near the foot of the screen it goes above the control")
        self.assertGreaterEqual(self.r["left"], 4)

    def test_a_column_buttons_tooltip_opens_to_its_right_never_over_it(self):
        s = self.r["side"]
        self.assertTrue(s["shown"])
        self.assertEqual(s["left"], 44 + 6, "just past the button's right edge")
        self.assertEqual(s["top"], 100 + 17 - 11, "level with the button's middle")
        self.assertEqual(self.r["sideTop"], 4, "kept inside the top of the screen")
        self.assertLess(self.r["rowTop"], 134, "a button in the row along the foot keeps its tooltip above it, off the drawing")
        self.assertEqual(self.r["rowLeft"], 4, "centred on the button, kept inside the screen, as before")

    def test_escape_touch_focus_and_full_screen(self):
        self.assertTrue(self.r["escape"], "Escape hides it")
        self.assertTrue(self.r["touch"], "never for a finger")
        self.assertTrue(self.r["focusAtOnce"], "at once for the keyboard")
        self.assertTrue(self.r["inFull"], "inside the full-screen element, or it would not show")
        self.assertTrue(self.r["blur"])

    def test_a_keyboard_press_keeps_the_tooltip_and_its_name_up_to_date(self):
        self.assertTrue(self.r["keyPressHides"], "hidden while the press is handled")
        self.assertTrue(self.r["keyPressBack"], "back once it is handled, the keyboard still on the control")
        self.assertTrue(self.r["mousePressGone"], "a pointer press leaves it hidden")
        rename = self.js[self.js.index("function setControl("):self.js.index("/* ---------- the quick tooltip")]
        self.assertIn("if (tipOn === b) { tipShow(b); }", rename, "renamed while showing: the tooltip follows")
        self.assertIn("document.fullscreenElement || document.body", self.js)

    def test_it_looks_like_the_viewer_and_keeps_still_for_less_motion(self):
        tip = re.search(r"\.smv-tip\{[^}]*\}", self.css).group(0)
        for part in ("background:#202124", "color:#FFFFFF", "font:12px", "border-radius:4px", "pointer-events:none", "position:fixed"):
            self.assertIn(part, tip)
        self.assertIn("@media (prefers-reduced-motion:reduce){.smv-tip{animation:none}", self.css)
        self.assertGreaterEqual(contrast("#FFFFFF", "#202124"), 4.5)



SEV_HARNESS = r"""
global.window = {};
function Node(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.textContent = ''; }
Node.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node.prototype.appendChild = function (n) { this.kids.push(n); return n; };
global.document = { readyState: 'complete', querySelectorAll: function () { return []; },
  createElementNS: function (ns, tag) { return new Node(tag); },
  createElement: function () { return { getContext: function () { return { font: '', measureText: function (t) { return { width: t.length * 7 }; } }; } }; } };
require(process.argv[process.argv.length - 1]);
var g = JSON.parse(require('fs').readFileSync(0, 'utf8'));
var svg = window.SMV.draw(g, window.SMV.layout(g, { dir: 'LR', labels: 'full' }), { uid: 'x', labels: 'full' });
var out = {};
(function walk(n) {
  if (n.tag === 'g' && /\bnode\b/.test(n.attrs['class'] || '')) {
    var o = { rings: [], text: [] };
    n.kids.forEach(function (k) {
      if (k.tag === 'rect' && k.attrs['class'] === 'body') { o.fill = k.attrs.fill; o.stroke = k.attrs.stroke; }
      if (k.tag === 'rect' && k.attrs['class'] === 'sev-ring') { o.rings.push(k.attrs.stroke); }
      if (k.tag === 'text') { o.text.push(k.attrs.fill); }
    });
    o.label = n.attrs['aria-label'];
    out[n.attrs['data-state']] = o;
  }
  n.kids.forEach(walk);
})(svg);
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to draw the picture")
class QuietSeverities(unittest.TestCase):
    """A low or info problem on a stage stays quiet beside the pale stages; medium and worse keep the strong fill."""

    def test_low_and_info_keep_the_soft_tint_and_show_the_severity_in_the_outline_and_ring(self):
        sevs = ["low", "info", "medium", "high", "critical", None]
        names = [f"s_{x or 'none'}" for x in sevs]
        g = graph(names, [(a, b, "next") for a, b in zip(names, names[1:])])
        for st, sev in zip(g["states"], sevs):
            st["sev"] = sev
        done = subprocess.run([NODE, "-e", SEV_HARNESS, str(VIEWER)], input=json.dumps(g), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = json.loads(done.stdout)
        grey = {"low": "#5F6368", "info": "#6E7378"}
        for sev in ("low", "info"):
            o = got[f"s_{sev}"]
            self.assertEqual(o["fill"], "#E6ECF7", f"a {sev} stage keeps the soft-tint fill")
            self.assertEqual(set(o["text"]), {"#1B2547"}, f"a {sev} stage keeps its dark words")
            self.assertEqual(o["stroke"], grey[sev], f"a {sev} stage's outline is in the severity grey")
            self.assertEqual(o["rings"], [grey[sev]], "and the ring says it without colour alone")
            self.assertIn("open problem: " + sev, o["label"])
        for sev, colour in (("medium", "#9A5B00"), ("high", "#C2410C"), ("critical", "#B3261E")):
            o = got[f"s_{sev}"]
            self.assertEqual(o["fill"], colour, f"a {sev} stage keeps its strong fill")
            self.assertEqual(set(o["text"]), {"#FFFFFF"})
            self.assertEqual(o["rings"], [colour])
        plain_stage = got["s_none"]
        self.assertEqual((plain_stage["fill"], plain_stage["stroke"], plain_stage["rings"]), ("#E6ECF7", "#2B3A67", []))
        self.assertGreaterEqual(contrast("#5F6368", "#E6ECF7"), 3.0, "the low outline stands out from the soft tint")
        self.assertGreaterEqual(contrast("#6E7378", "#E6ECF7"), 3.0, "the info outline stands out from the soft tint")


if __name__ == "__main__":
    unittest.main()
