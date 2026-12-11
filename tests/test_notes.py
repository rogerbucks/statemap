"""Short notes beside a line: at most 24 characters, a whole phrase, never cut with an ellipsis; where one does not fit in
clear space, a small numbered marker stands for it and the whole note is reachable from it (live viewer and no-script page)."""

import copy
import html
import json
import re
import shutil
import subprocess
import unittest

import fallback_geometry
import viewer_geometry as vg
from test_mechanism import FILES, mech, verdict

from helpers import ROOT, gold_out, machine, model, run
from smlib import plain, render
from smlib.validate import check_verdict

NODE = shutil.which("node")
VIEWER = ROOT / "skill/statemap/scripts/smlib/viewer.js"
PROMPTS = ROOT / "skill/statemap/references/prompts"
SCHEMAS = ROOT / "skill/statemap/schema"
SAMPLES = json.loads((ROOT / "tests/frame_samples.json").read_text())


class TheLimit(unittest.TestCase):
    def test_a_note_is_at_most_24_characters_everywhere_it_is_said(self):
        self.assertEqual(plain.MARK_MAX, 24)
        for name in ("explain", "verdict"):
            text = (SCHEMAS / f"{name}.schema.json").read_text()
            self.assertIn('"maxLength": 24', text, name)
            self.assertNotIn('"maxLength": 34', text, name)
        for name in ("explain.md", "verify.md"):
            text = (PROMPTS / name).read_text()
            self.assertIn("`mark`: at most 24 characters", text, name)
            self.assertIn("never a cut-off sentence", " ".join(text.split()), name)
            self.assertIn("export, no sign-in", text, name)
            self.assertIn("impersonates any user", text, name)
            self.assertNotIn("34 characters", text, name)

    def test_a_longer_note_is_refused_with_a_clear_message(self):
        ok = mech()
        ok["steps"][0]["mark"] = "x" * 24
        self.assertEqual(check_verdict(verdict("F-0123456789", mechanism=ok), None, FILES), [])
        for n in (25, 30, 34):
            bad = copy.deepcopy(ok)
            bad["steps"][0]["mark"] = "x" * n
            errors = check_verdict(verdict("F-0123456789", mechanism=bad), None, FILES)
            self.assertTrue(any("mark" in e and "longer than 24 characters" in e for e in errors), errors)

    def test_every_note_the_script_writes_fits(self):
        vals = {"stage": "“a_stage”", "to": "“next”"}
        for check, spec in plain.MECH_SPEC.items():
            self.assertLessEqual(len(spec["mark"].format(**vals)), plain.MARK_MAX, check)
        for names in (["user"], ["signed_in_user", "csrf_token"], ["a_very_long_check_name_indeed"]):
            for need in ("admin", "administrator_of_everything"):
                self.assertLessEqual(len(plain.weak_mark(names, need)), plain.MARK_MAX)
                self.assertLessEqual(len(plain.missing_mark(need)), plain.MARK_MAX)
        self.assertEqual(plain.weak_mark(["user"], "admin"), "user only, not admin")
        self.assertEqual(plain.weak_mark(["a"], "b"), "checks a only, not b")
        self.assertEqual(plain.missing_mark("admin"), "no admin check here")


class WholeWordingKept(unittest.TestCase):
    """When the names are too long for a short phrase, the generic phrase is the mark and the who and what stay in the full note."""

    def test_long_names_keep_their_who_and_what_in_the_full_note(self):
        names, need = ["a_very_long_check_name_indeed"], "administrator_of_everything"
        self.assertEqual(plain.weak_mark(names, need), "no check for this")
        self.assertEqual(plain.mark_fields(plain.weak_mark(names, need), plain.weak_mark_full(names, need)),
                         {"mark": "no check for this", "mark_full": f"checks {names[0]} only, not {need}"})
        self.assertEqual(plain.mark_fields(plain.missing_mark(need), plain.missing_mark_full(need)),
                         {"mark": "no check for this", "mark_full": f"no {need} check here"})

    def test_a_short_wording_needs_no_full_note(self):
        self.assertEqual(plain.mark_fields(plain.weak_mark(["a"], "b"), plain.weak_mark_full(["a"], "b")), {"mark": "checks a only, not b"})
        self.assertEqual(plain.mark_fields(plain.missing_mark("admin"), plain.missing_mark_full("admin")), {"mark": "no admin check here"})


class OldNotes(unittest.TestCase):
    """A note kept from before, longer than 24: never cut, never an ellipsis."""

    def test_only_closing_filler_is_dropped_otherwise_the_note_stays_whole(self):
        self.assertEqual(plain.short_mark("no sign-in check here"), "no sign-in check here")
        self.assertEqual(plain.short_mark("no admin or staff check here"), "no admin or staff check", "'here' goes: it still reads whole")
        self.assertEqual(plain.short_mark("no sign-in or admin check here"), "no sign-in or admin check here",
                         "dropping 'here' leaves 25: the note stays whole, for a marker")
        sentence = "the retry sends nothing to the courier at all"
        self.assertEqual(plain.short_mark(sentence), sentence, "no cut of a sentence at a word")
        for text in ("anything that is simply too long to be said", "no plan if the order is already paid", "x" * 40):
            self.assertNotIn("…", plain.short_mark(text))
            self.assertEqual(plain.short_mark(text), text)

    def test_the_whole_note_is_kept_when_the_short_one_differs(self):
        self.assertEqual(plain.mark_fields("checks signed-in only"), {"mark": "checks signed-in only"})
        self.assertEqual(plain.mark_fields("no admin or staff check here"),
                         {"mark": "no admin or staff check", "mark_full": "no admin or staff check here"})
        long = "no sign-in or admin check here"
        self.assertEqual(plain.mark_fields(long), {"mark": long}, "unshortened: the drawing sees it is over 24 and uses a marker")

    def test_a_stored_account_with_older_longer_notes_is_never_cut(self):
        out = gold_out()
        try:
            data = json.loads(next(out.glob("*.statemap.json")).read_text())
            f = next(x for x in data["findings"] if x["check"] == "privilege-escalation")
            old = "impersonates any user, no admin check here, no log"  # written when 34 was the limit and then some
            m = mech()
            m["steps"][0]["mark"] = old
            f["verdict_mechanism"] = dict(m, source="verified", by="t")
            got = plain.mechanism(f, data)
            for s in got["steps"]:
                self.assertNotIn("…", s.get("mark", ""))
            step = next(s for s in got["steps"] if s.get("mark"))
            self.assertEqual(step.get("mark_full", step["mark"]), old, "the whole note is in the step, for the card that opens")
        finally:
            shutil.rmtree(out, ignore_errors=True)


class NoScriptPage(unittest.TestCase):
    """The built-in drawing: a note in clear space, or a square numbered marker; the list under the drawing says all of them."""

    @classmethod
    def setUpClass(cls):
        cls.style = render._with_defaults(json.loads((ROOT / "skill/statemap/style/statemap.style.json").read_text()))

    def ctx(self, m):
        return render.Ctx(model(m, findings=[], repo="/r", bundle="b"), self.style, "file://{abs}:{line}")

    def plan(self):
        states = ["start", "refused", "a", "b", "accepted", "shown"]
        ts = [{"from": "start", "to": "refused", "event": "go", "channel": "call", "guard": f"act == {i}"} for i in range(3)]
        ts += [{"from": "start", "to": "a", "event": "go", "channel": "call", "guard": "x"},
               {"from": "accepted", "to": "shown", "event": "refresh"}, {"from": "shown", "to": "start", "event": "again"}]
        return machine("x:go", states, ts, initial=["start"])

    def notes(self, svg):
        return re.findall(r'<g class="note (text|marker)" data-n="(\d+)" data-label="N\d+">', svg)

    def test_a_short_note_is_words_and_a_long_one_is_a_numbered_square_marker(self):
        m = self.plan()
        notes = [{"n": 1, "text": "no admin check here", "full": "no admin check here", "gap": "missing", "label": "N1", "href": "#how-1"},
                 {"n": 4, "text": "no sign-in or admin check here", "full": "no sign-in or admin check here", "gap": "weak", "label": "N2", "href": "#how-2"}]
        svg = render.layout_svg(m, self.ctx(m), notes=notes)
        self.assertEqual(sorted(self.notes(svg)), [("marker", "4"), ("text", "1")])
        self.assertIn(">no admin check here</text>", svg)
        self.assertIn(">N2</text>", svg)
        self.assertNotIn(">no sign-in or admin check here</text>", svg, "too long for beside a line: the marker stands for it")
        self.assertIn('<a href="#how-2">', svg, "the marker leads to the step's account")
        self.assertIn("Note N2 on path 4: no sign-in or admin check here", html.unescape(svg), "and says the whole note on hover")
        self.assertNotIn("…", svg)
        self.assertEqual(fallback_geometry.problems(svg), [])

    def test_a_note_with_no_clear_space_is_listed_under_the_drawing(self):
        items = render.notes_list([{"label": "N1", "n": 3, "full": "no admin check here"}, {"label": "N2", "n": 4, "full": "whole note"}], {"N1"})
        self.assertIn("<strong>N1</strong> on path 3: no admin check here", items)
        self.assertIn("(not drawn: no clear space beside its line) on path 4: whole note", items)

    def test_two_notes_on_one_path_are_each_drawn_or_each_flagged(self):
        m = self.plan()
        notes = [{"n": 1, "text": "checks signed-in only", "full": "checks signed-in only", "gap": "weak", "label": "N1", "href": "#a"},
                 {"n": 1, "text": "admin never removed", "full": "admin never removed", "gap": "weak", "label": "N2", "href": "#b"}]
        svg = render.layout_svg(m, self.ctx(m), notes=notes)
        drawn = re.findall(r'<g class="note (?:text|marker)" data-n="1" data-label="(N\d)">', svg)
        self.assertEqual(sorted(drawn), ["N1", "N2"], "both notes on path 1 stand on the picture")
        self.assertIn(">checks signed-in only</text>", svg)
        self.assertIn(">admin never removed</text>", svg)
        self.assertEqual(fallback_geometry.problems(svg), [])
        # the list under the drawing only calls a note drawn when its own box is on the picture
        items = render.notes_list(notes, {"N1"})
        self.assertIn("<strong>N1</strong> on path 1: checks", items)
        self.assertIn("<strong>N2</strong> (not drawn: no clear space beside its line) on path 1: admin never removed", items)

    def test_the_legend_says_what_the_marker_is(self):
        out = gold_out()
        try:
            self.assertEqual(run(out, "render"), 0)
            raw = next(out.glob("*.report.html")).read_text()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        for needle in ("small square marker numbered N1, N2", "unlike the round path numbers it is square", "list under the picture gives every note in full"):
            self.assertIn(needle, raw)


class FixtureReport(unittest.TestCase):
    """The fixture report as built: every drawn label, in the built-in drawings and in the live viewer's data."""

    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        assert run(cls.out, "render") == 0
        cls.raw = next(cls.out.glob("*.report.html")).read_text()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_legend_has_no_ellipsis_character(self):
        legend = re.search(r"small square marker numbered.{0,200}", self.raw, re.S).group(0)
        self.assertNotIn("…", legend)
        self.assertIn("N1, N2 and so on", legend)

    def test_no_drawn_label_has_an_ellipsis(self):
        svgs = re.findall(r'<svg class="sm".*?</svg>', self.raw, re.S)
        self.assertGreater(len(svgs), 5)
        for svg in svgs:
            for t in re.findall(r"<text[^>]*>([^<]*)</text>", svg):
                self.assertNotIn("…", html.unescape(t))
                self.assertNotIn("...", html.unescape(t))
        for blob in re.findall(r'class="smv-host" id="[^"]*"[^>]*data-g="([^"]*)"', self.raw):
            data = json.loads(html.unescape(blob))
            for e in data["edges"]:
                for key in ("label", "sentence"):
                    self.assertNotIn("…", e.get(key, ""))
            for s in data["states"]:
                self.assertNotIn("…", s["name"])
        for m in re.finditer(r'"mark":"([^"]*)"', self.raw):
            self.assertNotIn("…", m.group(1))
            self.assertLessEqual(len(m.group(1)), plain.MARK_MAX, "this report's own notes are all short")

    def test_every_note_in_the_built_in_drawings_is_listed_and_the_marker_numbers_run_in_order(self):
        for svg in re.findall(r'<svg class="sm".*?</svg>', self.raw, re.S):
            for kind, _n in re.findall(r'<g class="note (text|marker)" data-n="(\d+)" data-label="N\d+">', svg):
                self.assertIn(kind, ("text", "marker"))
        lists = re.findall(r'<ul class="notes-list".*?</ul>', self.raw, re.S)
        self.assertTrue(lists, "the fixture report has notes on lines")
        for ul in lists:
            labels = re.findall(r"<strong>N(\d+)</strong>", ul)
            self.assertEqual(labels, [str(i) for i in range(int(labels[0]), int(labels[0]) + len(labels))])
            self.assertEqual(labels[0], "1", "numbered from N1 in each finding")

    def test_the_built_in_drawings_still_keep_the_owners_rules(self):
        self.assertEqual(fallback_geometry.report_problems(self.raw), {})


FRAME_HARNESS = r"""
global.window = {};
function Node(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.textContent = ''; }
Node.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node.prototype.appendChild = function (n) { this.kids.push(n); return n; };
global.document = { readyState: 'complete', querySelectorAll: function () { return []; },
  createElementNS: function (ns, tag) { return new Node(tag); },
  createElement: function () { return { getContext: function () { return { font: '', measureText: function (t) { return { width: t.length * 7 }; } }; } }; } };
require(process.argv[process.argv.length - 1]);
var S = window.SMV, samples = JSON.parse(require('fs').readFileSync(0, 'utf8')), out = {};
Object.keys(samples).forEach(function (name) {
  var g = samples[name], L = S.layout(g, { dir: 'LR', labels: 'full' }), info = S.frameRoute(g, L), res = [];
  var fr = S.frameSolve(g.card, L, function (e) { return Math.min(1, 930 / e.w, 720 / e.h); }, { route: info });
  var ns = {};
  g.edges.forEach(function (e) { if (e.n) { ns[e.n] = 1; } });
  Object.keys(ns).forEach(function (n) {
    [['text', 150], ['marker', S.NOTE.markerW]].forEach(function (k) {
      var r = S.notePlace(L, +n, k[1], S.NOTE.h, fr);
      res.push({ n: +n, kind: k[0], r: r });
    });
  });
  out[name] = { L: [L.w, L.h], res: res, prims: fr.prims.filter(function (p) { return p.k === 'leader' || p.k === 'ring' || p.k === 'border'; }) };
});
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to lay out the drawings")
class InsideAFramedDrawing(unittest.TestCase):
    """The frame of a finding's words is in the same drawing; its leader line and ring cross the machine's canvas, and a
    note or marker keeps clear of them as of any line."""

    @classmethod
    def setUpClass(cls):
        done = subprocess.run([NODE, "-e", FRAME_HARNESS, str(VIEWER)], input=json.dumps(SAMPLES), capture_output=True, text=True, timeout=300)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.res = json.loads(done.stdout)

    @staticmethod
    def edges(prim):
        if prim["k"] == "leader":
            return list(zip(prim["pts"], prim["pts"][1:]))
        x, y, x1, y1 = prim["x"], prim["y"], prim["x"] + prim["w"], prim["y"] + prim["h"]
        return [([x, y], [x1, y]), ([x1, y], [x1, y1]), ([x1, y1], [x, y1]), ([x, y1], [x, y])]

    def test_text_notes_and_markers_keep_clear_of_the_frames_leader_and_ring(self):
        placed = {"text": 0, "marker": 0}
        for name, d in self.res.items():
            for item in d["res"]:
                r = item["r"]
                if not r:
                    continue
                placed[item["kind"]] += 1
                where = f"{name} path {item['n']} {item['kind']}"
                self.assertTrue(r["x"] >= 0 and r["y"] >= 0 and r["x"] + r["w"] <= d["L"][0] and r["y"] + r["h"] <= d["L"][1], where)
                for prim in d["prims"]:
                    for p, q in self.edges(prim):
                        self.assertGreaterEqual(vg.seg_rect(p, q, r), vg.CLEAR, f"{where} against the frame's {prim['k']}")
        self.assertGreater(placed["text"], 0)
        self.assertGreater(placed["marker"], placed["text"], "a small marker fits where words do not")

    def test_a_marker_is_found_wherever_words_are(self):
        for name, d in self.res.items():
            by = {}
            for item in d["res"]:
                by.setdefault(item["n"], {})[item["kind"]] = item["r"]
            for n, k in by.items():
                if k["text"]:
                    self.assertTrue(k["marker"], f"{name} path {n}: words fit, so the smaller marker does")


class ViewerSource(unittest.TestCase):
    """What the live viewer does with a note, as the code says it (the real browser run is in test_browser)."""

    @classmethod
    def setUpClass(cls):
        cls.js = VIEWER.read_text()

    def test_a_note_over_24_characters_is_never_placed_as_words(self):
        self.assertIn("var NOTE_MAX = 24", self.js)
        self.assertIn("text.length > NOTE_MAX) { return null; }", self.js)

    def test_a_note_without_room_becomes_a_marker_that_opens_the_steps_account(self):
        draw = self.js[self.js.index("function markerDraw("):self.js.index("function noteDraw()")]
        for needle in ("role: 'button'", "tabindex: '0'", "'data-marker': label", "flowCard(true)",
                       "ev.key === 'Enter' || ev.key === ' '", "'N' + markerNumber()"):
            self.assertIn(needle, draw)
        self.assertNotIn("…", draw)
        card = self.js[self.js.index("function cardFill("):self.js.index("function flowCard(")]
        self.assertIn("'The note on its line', m.markFull || m.mark", card, "the whole note is in the account")
        self.assertIn("inst.markerPlace(st)", self.js[self.js.index("function flowInView("):self.js.index("function flowCaption(")],
                      "the marker is brought into view with its step as a note is")


if __name__ == "__main__":
    unittest.main()
