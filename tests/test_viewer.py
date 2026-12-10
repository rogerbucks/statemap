"""The state machine drawing component: its data on the page, and the drawing rules its layout must keep."""

import html
import json
import re
import shutil
import subprocess
import unittest

from helpers import ROOT, gold_out, run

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
    out[dir + '/' + labels] = { w: L.w, h: L.h, crossings: L.crossings,
      boxes: L.boxes.filter(function (b) { return b.it.kind !== 'startdot'; })
        .map(function (b) { return { id: b.it.id, x: b.x, y: b.y, w: b.it.w, h: b.it.h }; }),
      labels: labelsAt,
      edges: L.edges.filter(function (e) { return !e.e.start; }).map(function (e) { return { f: e.f, t: e.t, pts: e.pts }; }) };
  });
});
process.stdout.write(JSON.stringify(out));
"""


def graph(states, edges, start=None):
    return {"title": "t", "start": start or [states[0]], "path": None,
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

    def test_the_component_ships_inside_the_page_with_no_outside_code(self):
        self.assertIn("window.SMV", self.raw)
        self.assertNotRegex(self.raw, r'<script[^>]+src=')

    @unittest.skipUnless(NODE, "needs node to check the script parses")
    def test_the_component_script_parses(self):
        done = subprocess.run([NODE, "--check", str(VIEWER)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
