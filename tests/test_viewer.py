"""The state machine drawing component: its data on the page, and the drawing rules its layout must keep."""

import html
import json
import re
import shutil
import subprocess
import unittest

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
                for lab in labels:
                    self.assertFalse(overlap(a, lab), f"{mode}: the words of {lab['n']} are over {a['id']}")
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
            self.assertEqual(len(rings), 3 if mode.endswith("full") else 1, mode)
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

    def test_an_empty_drawing_has_a_finite_size(self):
        for mode, lay in self.lay(graph([], [], start=[])).items():
            self.assertTrue(0 < lay["w"] < 1000 and 0 < lay["h"] < 1000, f"{mode}: {lay['w']} x {lay['h']}")
            self.assertEqual(lay["boxes"], [])

    def test_a_graph_with_an_edge_but_no_stages_is_empty_too(self):
        g = graph(["x"], [("x", "y", "go")])
        g["states"] = []
        for lay in self.lay(g).values():
            self.assertTrue(0 < lay["w"] < 1000 and 0 < lay["h"] < 1000)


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

    def test_a_download_is_well_formed_whole_and_released(self):
        self.assertIn("XMLSerializer", self.js)
        self.assertNotIn("outerHTML", self.js)
        self.assertIn("revokeObjectURL", self.js)
        self.assertRegex(self.js, r"copy\.setAttribute\('viewBox', '0 0 ' \+ lay\.w \+ ' ' \+ lay\.h\)")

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

    def test_no_id_keyed_table_in_the_layout_inherits_from_object(self):
        layout = self.js[self.js.index("function layout"):self.js.index("/* ---------- drawing")]
        self.assertNotRegex(layout, r"\b(?:var|,)\s*(?:items|groups|outs|state|layer|indeg|fwd|up|down)\s*=\s*\{\}")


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
        mark = self.raw[self.raw.index("function mark(step,cls)"):]
        mark = mark[:mark.index("function animateEdge")]
        self.assertNotIn("reveal(", mark)  # explainEdge shares mark(); it must not change the altitude
        draw = self.raw[self.raw.index("function draw(i,animate)"):]
        draw = draw[:draw.index("function startWalk")]
        self.assertLess(draw.index("reveal(sq)"), draw.index("mark(st,"))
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
