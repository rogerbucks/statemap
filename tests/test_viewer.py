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
    var labelsAt = [];
    L.edges.forEach(function (e) {
      if (e.labelAt) { labelsAt.push({ x: e.labelAt.x - e.lab.w / 2, y: e.labelAt.y - e.lab.h / 2, w: e.lab.w, h: e.lab.h, n: e.e.n }); }
    });
    L.boxes.forEach(function (b) {  // the label of a path back into the same stage counts too
      (b.it.rings || []).forEach(function (r) {
        labelsAt.push({ x: r.at.x - r.lab.w / 2, y: r.at.y - r.lab.h / 2, w: r.lab.w, h: r.lab.h, n: 'ring of ' + b.it.id });
      });
    });
    out[dir + '/' + labels] = { w: L.w, h: L.h, nboxes: L.boxes.length, crossings: L.crossings,
      boxes: L.boxes.filter(function (b) { return b.it.kind !== 'startdot'; })
        .map(function (b) { return { id: b.it.id, x: b.x, y: b.y, w: b.it.w, h: b.it.h }; }),
      labels: labelsAt,
      edges: L.edges.filter(function (e) { return !e.e.start; }).map(function (e) { return { f: e.f, t: e.t, pts: e.pts }; }) };
  });
});
process.stdout.write(JSON.stringify(out));
"""


def graph(states, edges, start=None):
    return {"title": "t", "start": states[:1] if start is None else start, "path": None,
            "states": [{"id": s, "name": s.replace("_", " "), "kind": "normal", "sev": None} for s in states],
            "edges": [{"n": i, "f": f, "t": t, "label": lab, "sentence": lab, "sev": None, "inferred": False}
                      for i, (f, t, lab) in enumerate(edges, 1)]}


def overlap(a, b, gap=0.5):
    return a["x"] < b["x"] + b["w"] - gap and b["x"] < a["x"] + a["w"] - gap and a["y"] < b["y"] + b["h"] - gap and b["y"] < a["y"] + a["h"] - gap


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

    def check_clean(self, g):
        for mode, lay in self.lay(g).items():
            boxes, labels = lay["boxes"], lay["labels"]
            for i, a in enumerate(boxes):
                for b in boxes[i + 1:]:
                    self.assertFalse(overlap(a, b), f"{mode}: boxes {a['id']} and {b['id']} overlap")
                for lab in labels:
                    self.assertFalse(overlap(a, lab), f"{mode}: the label of path {lab['n']} is over the box {a['id']}")
            for item in boxes + labels:  # everything stays on the canvas, so Fit never cuts a label off
                self.assertGreaterEqual(item["x"], -0.5, f"{mode}: {item} leaves the canvas")
                self.assertGreaterEqual(item["y"], -0.5, f"{mode}: {item} leaves the canvas")
                self.assertLessEqual(item["x"] + item["w"], lay["w"] + 0.5, f"{mode}: {item} leaves the canvas")
                self.assertLessEqual(item["y"] + item["h"], lay["h"] + 0.5, f"{mode}: {item} leaves the canvas")
            for i, a in enumerate(labels):
                for b in labels[i + 1:]:
                    self.assertFalse(overlap(a, b), f"{mode}: labels of paths {a['n']} and {b['n']} overlap")
            by_id = {b["id"]: b for b in boxes}
            for e in lay["edges"]:  # every line starts and ends on the edge of its own boxes
                for end, sid in ((e["pts"][0], e["f"]), (e["pts"][-1], e["t"])):
                    b = by_id[sid]
                    on_side = (abs(end[0] - b["x"]) < 1 or abs(end[0] - b["x"] - b["w"]) < 1) and b["y"] - 1 <= end[1] <= b["y"] + b["h"] + 1
                    on_top = (abs(end[1] - b["y"]) < 1 or abs(end[1] - b["y"] - b["h"]) < 1) and b["x"] - 1 <= end[0] <= b["x"] + b["w"] + 1
                    self.assertTrue(on_side or on_top, f"{mode}: a line of {e['f']}->{e['t']} ends off its box {sid}: {end}")
                for p, q in zip(e["pts"], e["pts"][1:]):  # square lines only: no slanted strokes
                    self.assertTrue(abs(p[0] - q[0]) < 0.6 or abs(p[1] - q[1]) < 0.6, f"{mode}: slanted line segment {p} {q}")
        return self.lay(g)

    def test_a_small_machine_draws_with_no_crossings_and_nothing_overlapping(self):
        lays = self.check_clean(self.ADMIN)
        for mode, lay in lays.items():
            self.assertEqual(lay["crossings"], 0, mode)

    def test_a_busy_machine_keeps_labels_and_boxes_clear(self):
        self.check_clean(self.BUSY)

    def test_long_names_wrap_instead_of_stretching_a_box(self):
        g = graph(["a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b"],
                  [("a_stage_with_a_really_quite_remarkably_long_name_that_goes_on_and_on", "b", "x " * 60)])
        for lay in self.lay(g).values():
            self.assertTrue(all(b["w"] <= 170 for b in lay["boxes"]), "a box wider than its wrapping width")
            self.assertTrue(all(lab["w"] <= 182 for lab in lay["labels"]), "a label wider than its wrapping width")

    def test_paths_between_the_same_two_stages_share_one_line(self):
        g = graph(["a", "b"], [("a", "b", "one"), ("a", "b", "two"), ("a", "b", "three")])
        for lay in self.lay(g).values():
            self.assertEqual(len(lay["edges"]), 1)


    RING = "a path back into the same stage with a wide wording that goes on and on here"

    def test_a_ring_label_beside_labelled_neighbours_overlaps_nothing(self):
        g = graph(["x", "y", "z", "w"],
                  [("x", "y", "first wording of a path"), ("x", "z", "second wording of a path"), ("y", "w", "third wording of a path"),
                   ("z", "w", "fourth wording of a path"), ("x", "w", "fifth wording of a path"),
                   ("y", "y", self.RING), ("z", "z", self.RING)])
        lays = self.check_clean(g)
        self.assertTrue(any(str(lab["n"]).startswith("ring") for lay in lays.values() for lab in lay["labels"]))

    def test_a_stage_with_several_self_paths_keeps_its_label_clear_both_ways(self):
        g = graph(["a", "b", "c", "d"],
                  [("a", "b", "go"), ("a", "d", "go another way"), ("b", "c", "then on"), ("d", "c", "then on from d")] +
                  [("b", "b", f"{self.RING} number {i}") for i in range(4)])
        self.check_clean(g)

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
                    self.assertFalse(overlap(a, b), f"{mode}: boxes {a['id']} and {b['id']} overlap")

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

    def test_a_rebuild_carries_the_highlights_across(self):
        self.assertIn("saveHL", self.js)
        self.assertIn("restoreHL", self.js)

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

    def test_the_component_ships_inside_the_page_with_no_outside_code(self):
        self.assertIn("window.SMV", self.raw)
        self.assertNotRegex(self.raw, r'<script[^>]+src=')

    @unittest.skipUnless(NODE, "needs node to check the script parses")
    def test_the_component_script_parses(self):
        done = subprocess.run([NODE, "--check", str(VIEWER)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class Hosts(unittest.TestCase):
    """The ids and fallbacks the report gives its drawings."""

    def ctx(self, *machines, findings=()):
        from smlib import render
        style = render._with_defaults(render.read_json(render.STYLE_FILE))
        mdl = model(*machines, findings=list(findings), repo="/tmp/none", bundle="t")
        return render, render.Ctx(mdl, style, "{path}")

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
