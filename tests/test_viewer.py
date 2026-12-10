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
        shapes.push({ id: it.id, kind: 'dot', cx: b.cx, cy: b.cy, r: it.R, R: it.R, x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R });
      } else if (it.kind === 'state') {
        shapes.push({ id: it.id, kind: 'circle', cx: b.cx, cy: b.cy, r: it.r, R: it.R, end: it.end,
                      lines: it.lines.map(function (l) { return l.length * 7; }), x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R });
        (it.rings || []).forEach(function (rg, k) {  // a path back into the same stage: its hook and its words
          var id = 'ring' + k + ' of ' + it.id;
          lines.push({ id: id, f: it.id, t: it.id, pts: rg.pts, gap: rg.gap, link: false, ns: rg.e.ns, finite: finite(rg.pts) });
          lab(rg.at, rg.lab, id, id);
        });
      } else if (it.kind === 'any') {  // where paths from any stage start: a small ring and its words
        shapes.push({ id: it.id, kind: 'dot', cx: b.cx, cy: b.cy, r: it.R, R: it.R, x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R });
        labelsAt.push({ x: it.capAt.x - it.capW / 2, y: it.capAt.y - it.capH / 2, w: it.capW, h: it.capH, n: 'from any stage', owner: it.id });
      } else if (it.kind === 'bbox') {
        var x = b.cx - it.rw / 2, y = b.cy - it.rh / 2;
        shapes.push({ id: it.id, kind: 'box', boxKind: it.box.kind, kindWord: it.kindWord, x: x, y: y, w: it.rw, h: it.rh,
                      tab: { x: x, y: y - 16, w: it.kindW, h: 14 }, href: it.box.href || null });
      }
    });
    out[dir + '/' + labels] = { w: L.w, h: L.h, nboxes: L.boxes.length, crossings: L.crossings,
      boxes: shapes.filter(function (s) { return s.kind === 'circle'; }).map(function (s) { return { id: s.id, x: s.x, y: s.y, w: s.w, h: s.h }; }),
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


def seg_meets_circle(p, q, cx, cy, r):
    """Does the segment come closer than r to the centre?"""
    dx, dy = q[0] - p[0], q[1] - p[1]
    k = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((cx - p[0]) * dx + (cy - p[1]) * dy) / (dx * dx + dy * dy)))
    x, y = p[0] + k * dx, p[1] + k * dy
    return (x - cx) ** 2 + (y - cy) ** 2 < r * r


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
            for i, a in enumerate(solid):  # circles, boxes and their kind words never overlap one another
                for b in solid[i + 1:]:
                    self.assertFalse(overlap(a, b), f"{mode}: {a['id']} and {b['id']} overlap")
                for lab in labels:  # a circle is a circle: words may sit beside it, inside its square corner
                    hit = vg.circle_rect(a, lab) < 0.5 if a.get("kind") in ("circle", "dot") else overlap(a, lab)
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
                    if s["kind"] in ("circle", "dot"):
                        dist = ((end[0] - s["cx"]) ** 2 + (end[1] - s["cy"]) ** 2) ** 0.5
                        self.assertAlmostEqual(dist, s["R"], delta=1, msg=f"{mode}: {ln['id']} ends off the circle {sid}: {end}")
                    else:
                        on_side = (abs(end[0] - s["x"]) < 1 or abs(end[0] - s["x"] - s["w"]) < 1) and s["y"] - 1 <= end[1] <= s["y"] + s["h"] + 1
                        on_top = (abs(end[1] - s["y"]) < 1 or abs(end[1] - s["y"] - s["h"]) < 1) and s["x"] - 1 <= end[0] <= s["x"] + s["w"] + 1
                        self.assertTrue(on_side or on_top, f"{mode}: {ln['id']} ends off its box {sid}: {end}")
                for p, q in zip(ln["pts"], ln["pts"][1:]):
                    self.assertTrue(abs(p[0] - q[0]) < 0.6 or abs(p[1] - q[1]) < 0.6, f"{mode}: slanted line segment {p} {q}")
                    for s in shapes:  # a line never runs over a shape it does not belong to
                        if s["id"] in (ln["f"], ln["t"]):
                            continue
                        hit = seg_meets_circle(p, q, s["cx"], s["cy"], s["R"] - 0.5) if s["kind"] in ("circle", "dot") else overlap(seg_box(p, q), s, 1)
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
            for s in shapes:  # the name fits inside its circle with 8px clear
                if s["kind"] != "circle":
                    continue
                self.assertLessEqual(len(s["lines"]), 3, f"{mode}: {s['id']}")
                self.assertGreaterEqual(s["r"] * 2, 56 - 0.01)
                top = -len(s["lines"]) * 16 / 2
                for k, w in enumerate(s["lines"]):
                    for dy in (top + k * 16, top + (k + 1) * 16):
                        self.assertLessEqual((w / 2) ** 2 + dy ** 2, (s["r"] - 8 + 0.01) ** 2, f"{mode}: the name of {s['id']} is not 8px inside its circle")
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

    def test_a_busy_machine_keeps_words_circles_and_lines_clear(self):
        self.check_clean(self.BUSY)

    def test_text_runs_along_its_line_level_or_turned(self):
        for mode, lay in self.lay(self.ADMIN).items():
            for lab in lay["labels"]:  # along the line: the long side of the words runs the way the flow runs
                if mode.startswith("LR"):
                    self.assertEqual((lab["w"], lab["h"]), (lab["lu"], lab["lv"]), mode)
                else:
                    self.assertEqual((lab["w"], lab["h"]), (lab["lv"], lab["lu"]), mode)
            if mode.endswith("full"):
                self.assertTrue(all(lab["lv"] <= 3 * 15 + 8 for lab in lay["labels"]), "words on more than three lines")
        g = graph(["a", "b", "c"], [("a", "b", "the customer pays for the whole order"), ("b", "c", "the bank says yes"),
                                    ("c", "a", "after the nightly job has read every order, matched each payment against the bank's "
                                               "statement and written a summary of the differences, it starts over")])
        for mode, lay in self.check_clean(g).items():  # never cut: long wording wraps and widens a little
            if mode.endswith("full"):
                self.assertTrue(all(lab["lu"] <= 406 for lab in lay["labels"]), "words far wider than their wrapping length")
                self.assertTrue(all(lab["lv"] <= 3 * 15 + 8 for lab in lay["labels"]), "words on more than three lines")

    def test_long_names_wrap_inside_a_circle_instead_of_stretching_it(self):
        g = graph(["a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b"],
                  [("a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b", "x " * 60)])
        for lay in self.check_clean(g).values():
            self.assertTrue(all(len(s["lines"]) <= 3 for s in lay["shapes"] if s["kind"] == "circle"))
            self.assertTrue(all(s["w"] <= 200 for s in lay["shapes"] if s["kind"] == "circle"), "a circle far wider than its name needs")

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
            ends = {s["id"]: s["end"] for s in lay["shapes"] if s["kind"] == "circle"}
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
            self.assertEqual(len(rings), 2 if mode.endswith("full") else 1, mode)  # at most two small arcs
            self.assertEqual(sorted(n for r in rings for n in r["ns"]), [5, 6, 7, 8, 9], mode)
            self.assertEqual(crossings(rings), 0, mode)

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
                    self.assertFalse(overlap(a, b), f"{mode}: circles {a['id']} and {b['id']} overlap")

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
                    self.assertLessEqual(len(lns), 2, f"{name} {mode}: more than two arcs on {sid}")
                    if mode.endswith("numbers"):  # numbers only: one small arc, its badges in a row beside it
                        self.assertEqual(len(lns), 1, f"{name} {mode}")
                    for ln in lns:
                        xs, ys = [p[0] for p in ln["pts"]], [p[1] for p in ln["pts"]]
                        across = (max(xs) - min(xs)) if mode.startswith("LR") else (max(ys) - min(ys))
                        self.assertLessEqual(across, 16, f"{name} {mode}: an arc is small across")
                        rise = max(((p[0] - sh[sid]["cx"]) ** 2 + (p[1] - sh[sid]["cy"]) ** 2) ** 0.5 for p in ln["pts"]) - sh[sid]["R"]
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
            self.assertEqual(len(boxes), 1, mode)
            circles = [s for s in geo["shapes"] if s["kind"] == "circle"]
            along = (lambda s: s["x"] + s["w"] / 2) if mode.startswith("LR") else (lambda s: s["y"] + s["h"] / 2)
            first, last = min(c["cx"] if mode.startswith("LR") else c["cy"] for c in circles), \
                max(c["cx"] if mode.startswith("LR") else c["cy"] for c in circles)
            self.assertTrue(first < along(boxes[0]) < last, mode)


class Checker(unittest.TestCase):
    """The geometric check itself sees the rules it claims to."""

    def geo(self, **extra):
        circle = {"id": "a", "kind": "circle", "cx": 100, "cy": 100, "r": 30, "R": 30, "lines": []}
        g = {"w": 600, "h": 400, "shapes": [circle], "lines": [], "words": []}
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
        self.assertRegex(self.js, r"copy\.setAttribute\('viewBox', '0 0 ' \+ lay\.w \+ ' ' \+ lay\.h\)")
        copy = self.js[self.js.index("function copyDrawing"):self.js.index("function say(s)")]
        for needle in ("ClipboardItem", "'image/png'", "drawImage", "Math.min(2,", "clip.write([item])", "clip.writeText(xml)"):
            self.assertIn(needle, copy)
        self.assertIn("say(why + ' The drawing was copied as SVG text instead.')", copy, "a refused picture is said in the status line")
        self.assertNotRegex(self.js.lower(), r"download|\.download\b|a\[download")
        self.assertNotIn("download", self.css.lower())

    def test_every_control_is_an_icon_with_a_name_and_a_tooltip(self):
        ctl = self.js[self.js.index("function control("):self.js.index("function settle(")]
        for needle in ("b.title = words", "b.setAttribute('aria-label', words)", "b.appendChild(icon(name))", "'smv-lbl'"):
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

    def test_the_flow_plays_by_itself_inside_the_drawing_and_shows_the_whole_path_at_once_for_less_motion(self):
        start = self.js[self.js.index("function startFlow(cfg)"):self.js.index("function stopFlow()")]
        self.assertIn("playing: !reduced()", start, "it plays by default")
        self.assertIn("flowGo(reduced() ? cfg.steps.length - 1 : 0)", start, "less motion: every step at once")
        self.assertIn("mq('(prefers-reduced-motion: reduce)')", self.js)
        self.assertNotRegex(self.js, r"setInterval|iterations")
        tick = self.js[self.js.index("function flowTick()"):self.js.index("function flowPause()")]
        self.assertIn("flow.playing = false; }  // the flow ends on its last step", tick)
        keys = self.js[self.js.index("function flowKeys(e)"):self.js.index("// One handler each")]
        for k in ("' '", "'ArrowRight'", "'ArrowLeft'", "'Escape'"):
            self.assertIn(k, keys)
        self.assertIn("inst.takeFlowBar(flowBar)", self.js, "the step bar sits inside the drawing")
        self.assertIn("wrapEl.insertBefore(b, status)", self.js, "along its bottom edge")
        self.assertIn("flow.cfg.explain(flow.i, fb.cap, flow.inst ? flow.inst.wrap : null)", self.js)
        self.assertIn("behavior: reduced() ? 'auto' : 'smooth'", self.js)
        glide = self.js[self.js.index("function glide(c, instant)"):self.js.index("this.toStep")]
        self.assertIn("requestAnimationFrame(frame)", glide)
        self.assertIn("if (instant) {", glide)
        self.assertIn("markMini(c, step.problem)", self.js, "the map marks the current step")
        self.assertIn("'smv-mini-step'", self.js)

    def test_a_phone_folds_the_controls_into_one_button_and_gives_the_drawing_most_of_the_screen(self):
        phone = "@media (max-width:639.98px),(pointer:coarse){"
        self.assertIn(phone, self.css)
        rules = self.css[self.css.index(phone):]
        rules = rules[:rules.index("\n}") + 2]
        self.assertIn(".smv-fab{display:inline-flex", rules)
        self.assertIn(".smv-bar{display:none", rules)
        self.assertIn(".smv.smv-bar-open .smv-bar{display:flex}", rules)
        self.assertIn(".smv-flow.playing .smv-flow-text", rules, "the step bar shrinks to a thin strip while playing")
        self.assertIn(".smv-fab{display:none}", self.css)
        self.assertIn("mq('(max-width: 639.98px), (pointer: coarse)')", self.js)
        self.assertIn("fab.setAttribute('aria-expanded'", self.js)
        self.assertIn("phone() ? Math.min(window.innerHeight * 0.55, avail)", self.js)
        page = (VIEWER.parent / "render.py").read_text()
        self.assertIn("@media (max-width:639.98px),(pointer:coarse){", page, "the explanation is a bottom sheet on a phone")
        for needle in ("data-sheet=min", "data-sheet=full", "id=\"ctx-grip\"", "id=\"ctx-min\"", "grip.addEventListener('pointermove'"):
            self.assertIn(needle, page)

    def test_an_explanation_in_the_view_stops_above_the_step_bar_however_tall_it_is(self):
        self.assertIn(".smv.smv-flowing .ctx.ctx-in-view{bottom:calc(var(--smv-flow-h,76px) + 8px)}", self.css)
        self.assertNotIn("bottom:84px", self.css)
        sized = self.js[self.js.index("this.flowSized = function"):self.js.index("this.dropFlowBar")]
        self.assertIn("flowBar.offsetHeight + status.offsetHeight", sized)
        self.assertIn("inst.flowSized()", self.js[self.js.index("function flowGo(i)"):self.js.index("function flowShowState()")])
        self.assertIn("new ResizeObserver(function () { if (flow && flow.inst) { flow.inst.flowSized(); } }).observe(flowBar)", self.js)

    def test_on_a_phone_the_step_bar_and_the_drawing_fit_the_screen_together(self):
        size = self.js[self.js.index("function sizePort()"):self.js.index("function opening()")]
        self.assertIn("window.innerHeight * 0.82 - under", size)
        self.assertIn("flowBar.offsetHeight + status.offsetHeight", size)
        phone = "@media (max-width:639.98px),(pointer:coarse){"
        rules = self.css[self.css.index(phone):]
        rules = rules[:rules.index("\n}") + 2]
        self.assertIn(".smv-flow-cap{flex:1 1 100%;order:1;max-height:", rules, "the buttons first, the caption held to about three lines")
        self.assertNotIn("order:-1", rules)
        self.assertNotIn("line-clamp", self.css, "words are never cut with an ellipsis")

    def test_on_a_phone_the_toolbar_opens_beside_its_button_and_the_button_is_44px(self):
        place = self.js[self.js.index("function placeBar()"):self.js.index("var ORDER")]
        self.assertIn("view.offsetTop + view.offsetHeight - bar.offsetHeight - 60", place)
        self.assertIn("scrollIntoView({ block: 'nearest' })", place)
        self.assertIn("reflow(); placeBar();", self.js)
        phone = "@media (max-width:639.98px),(pointer:coarse){"
        rules = self.css[self.css.index(phone):]
        self.assertIn(".smv .smv-fab{display:inline-flex", rules, "more specific than .smv-btn, so its 44px stands")
        self.assertIn("min-width:44px;min-height:44px", rules)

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
        self.assertRegex(self.js, r"function fit\(\) \{\s+if \(!shown\(\)\) \{ return; \}")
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

    def test_the_walk_can_light_up_circles_and_words(self):
        page = (VIEWER.parent / "render.py").read_text()
        self.assertIn("svg.sm .node.hl-now circle.hl-ring", page)
        self.assertIn("svg.sm .edge-row.hl-now text.w", page)
        self.assertIn("'class': 'hl-ring'", self.js)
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
FLOW_HARNESS = r"""
var REDUCED = process.argv[process.argv.length - 1] === 'reduced';
var timers = [], now = 0;
global.setTimeout = function (fn, ms) { timers.push({ fn: fn, at: now + (ms || 0) }); return timers.length; };
global.clearTimeout = function (id) { if (id && timers[id - 1]) { timers[id - 1].fn = null; } };
function advance(ms) {
  var end = now + ms;
  for (;;) {
    var due = null;
    timers.forEach(function (t) { if (t.fn && t.at <= end && (!due || t.at < due.at)) { due = t; } });
    if (!due) { break; }
    now = due.at; var f = due.fn; due.fn = null; f();
  }
  now = end;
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
  addEventListener: function () {}
};
require(process.argv[process.argv.length - 2]);
function key(k, target) {
  var e = { key: k, target: target || document.body, defaultPrevented: false, preventDefault: function () { this.defaultPrevented = true; } };
  (document.listeners.keydown || []).forEach(function (fn) { fn(e); });
}
var bar = null, shown = [], explained = [], cleared = 0, out = {};
function state() {
  bar = bar || document.querySelector('.smv-flow');
  var play = null, buttons = [];
  bar.walk(function (c) {
    if (c.tagName !== 'BUTTON') { return; }
    if (c.getAttribute('data-fb') === 'play') { play = c; }
    var ico = c.children.filter(function (x) { return x.tagName === 'SVG'; })[0];
    buttons.push({ label: c.getAttribute('aria-label'), title: c.title || null, icon: !!ico && ico.getAttribute('aria-hidden') === 'true',
                   disabled: c.getAttribute('aria-disabled') });
  });
  return { shown: shown.slice(), playing: bar.classList.contains('playing'), play: play.getAttribute('aria-label'),
           inPage: document.body.contains(bar), buttons: buttons, count: document.querySelector('.smv-flow-count').textContent,
           active: window.SMV.flowActive() };
}
var trigger = new El('button'); document.body.appendChild(trigger);
window.SMV.flow({ title: 't', trigger: trigger,
  steps: [{ n: 1, caption: 'Step 1. one' }, { n: 2, caption: 'two' }, { n: 3, caption: 'three', problem: true }],
  hostFor: function () { return null; }, show: function (i) { shown.push(i); },
  explain: function (i) { explained.push(i); }, clear: function () { cleared++; } });
out.start = state();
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
out.stopped = { active: window.SMV.flowActive(), cleared: cleared, inPage: document.body.contains(bar), focus: document.activeElement === trigger };
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to play a flow")
class FlowInNode(unittest.TestCase):
    """The flow's player, run for real against a small stand-in for the page, with and without less motion."""

    def play(self, mode):
        done = subprocess.run([NODE, "-e", FLOW_HARNESS, str(VIEWER), mode], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_flow_plays_by_itself_to_its_last_step_and_stops_there(self):
        r = self.play("normal")
        self.assertEqual(r["start"]["shown"], [0])
        self.assertTrue(r["start"]["playing"])
        self.assertEqual(r["start"]["play"], "Pause the flow")
        self.assertTrue(r["start"]["inPage"], "with no drawing to play in, the bar floats on the page")
        self.assertEqual(r["start"]["count"], "Step 1 of 3: ")
        self.assertEqual(r["played"]["shown"], [0, 1, 2], "one step at a time, and never round again")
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
        self.assertEqual(r["stopped"], {"active": False, "cleared": 1, "inPage": False, "focus": True})

    def test_with_less_motion_the_whole_path_shows_at_once_and_nothing_plays(self):
        r = self.play("reduced")
        self.assertEqual(r["start"]["shown"], [2], "every step marked at once")
        self.assertFalse(r["start"]["playing"])
        self.assertEqual(r["played"]["shown"], [2], "nothing plays by itself")
        self.assertEqual(r["start"]["play"], "Whole path: mark every step at once")

    def test_every_button_on_the_step_bar_is_an_icon_with_a_name_and_a_tooltip(self):
        r = self.play("normal")
        buttons = [b for b in r["start"]["buttons"] if b["icon"]]
        self.assertEqual(len(buttons), 4)  # back, play or pause, next, stop
        for b in buttons:
            self.assertTrue(b["label"] and b["title"], b)
        caption = [b for b in r["start"]["buttons"] if not b["icon"]]
        self.assertEqual(len(caption), 1)
        self.assertIn("Press for an explanation of this step", caption[0]["label"])
        self.assertEqual(next(b for b in buttons if b["label"] == "Back one step")["disabled"], "true")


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

    def test_the_walk_reveals_a_section_before_it_builds_the_drawing_in_it_and_keeps_its_token_in_the_drawing(self):
        mark = self.raw[self.raw.index("function mark(step,cls,at)"):]
        mark = mark[:mark.index("function animateEdge")]
        self.assertNotIn("reveal(", mark)  # explainEdge shares mark(); it must not change the altitude
        draw = self.raw[self.raw.index("function draw(i,animate)"):]
        draw = draw[:draw.index("function explainStep")]
        self.assertLess(draw.index("reveal(sq)"), draw.index("mark(st,"))
        self.assertIn("SMV.flow({", self.raw, "the walk is the drawing's own flow")
        self.assertNotIn('id="w-play"', self.raw, "no second set of walk controls in the side panel")
        self.assertIn(".smv-view", self.raw[self.raw.index("function animateEdge"):self.raw.index("function draw(i,animate)")])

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


if __name__ == "__main__":
    unittest.main()
