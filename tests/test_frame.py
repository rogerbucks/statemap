"""A finding's words live inside its drawing and zoom with it: the card's data, the frame's layout (run under node with
text measured at 7px a character), the geometry rules for the frame, and the toolbar's three flow controls."""

import json
import shutil
import subprocess
import unittest

from test_terms import finding, note
from viewer_geometry import frame_problems, lay_out, problems

from helpers import ROOT, model

NODE = shutil.which("node")
VIEWER = ROOT / "skill/statemap/scripts/smlib/viewer.js"
CSS = ROOT / "skill/statemap/scripts/smlib/viewer.css"
SAMPLES = json.loads((ROOT / "tests/frame_samples.json").read_text())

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
var S = window.SMV, samples = JSON.parse(require('fs').readFileSync(0, 'utf8')), out = {};
function texts(n, acc) { if (n.tag === 'text') { acc.push(n); } n.kids.forEach(function (k) { texts(k, acc); }); return acc; }
function find(n, cls, acc) {
  if ((n.attrs['class'] || '').split(' ').indexOf(cls) >= 0) { acc.push(n); }
  n.kids.forEach(function (k) { find(k, cls, acc); });
  return acc;
}
Object.keys(samples).forEach(function (name) {
  var g = samples[name], L = S.layout(g, { dir: 'LR', labels: 'full' }), card = g.card, r = {};
  var info = S.frameRoute(g, L);
  function at(w, h) { return function (e) { return Math.min(1, w / e.w, h / e.h); }; }
  var laptop = S.frameSolve(card, L, at(930, 720), { route: info });
  var phone = S.frameSolve(card, L, at(375, 640), { route: info });
  var huge = S.frameSolve(card, L, at(30, 30), { route: info });
  var small = { w: 10, h: 10 };
  r.fs = [laptop.fs, phone.fs, huge.fs];
  r.arr = [laptop.arr, phone.arr];
  r.pageSize = S.FR.body; r.cap = S.FR.cap;
  r.onScreen = laptop.fs * at(930, 720)(laptop);
  r.onScreenPhone = phone.fs * at(375, 640)(phone);
  r.onScreenHuge = huge.fs * at(30, 30)(huge);
  r.lod = S.FR.lod; r.minPx = S.FR.minPx; r.keep = S.FR.keep; r.hard = S.FR.hard; r.floorPx = S.FR.floorPx; r.minFs = S.FR.minFs;
  // the machine first: what it fits at with the frame, against what it fits at alone
  r.s = [at(930, 720)(laptop), at(375, 640)(phone)];
  r.ref = [at(930, 720)(L), at(375, 640)(L)];
  var C = S.frameCompare, sc = function (s, px, folded) { return { s: s, px: px, need: 0.9, folded: folded }; };
  r.cmp = [C(sc(1, 12, false), sc(1, 7, true)), C(sc(1, 7, true), sc(0.5, 14, false)), C(sc(1, 14, false), sc(1, 12, false)),
           C(sc(0.95, 12, false), sc(0.85, 14, false)), C(sc(1, 12, false), sc(1, 12, false))];
  r.target = info && info.target ? { kind: info.target.kind, id: info.target.id } : null;
  r.marks = S.frameMarks(card);
  r.lines = [S.frameLines('one two three four five six', 70, 10, 400), S.frameLines('', 70, 10, 400), S.frameLines('averyveryverylongword', 28, 10, 400)];
  // one link for each place, over as many lines as its path wraps to; with no way for a leader, the callout says where the ring is
  var longCard = Object.assign({}, card, { where: [{ t: 'a/very/long/path/'.repeat(12) + 'file.py:12', h: '#x' }, { t: 'b.py:3', h: '#y' }] });
  var lf = S.frameArrange(longCard, L, info, { fs: 14.5 }, 'tall');
  function joined(p) { return p.lines.map(function (q) { return q.text; }).join(''); }
  r.links = lf.prims.filter(function (p) { return p.k === 'link'; }).map(function (p) { return [p.lines.length, p.text.length, joined(p).length]; });
  function says(a, word) {
    return a.prims.some(function (p) { return p.k === 'text' && p.runs.some(function (q) { return q.t.indexOf(word) >= 0; }); });
  }
  var ringed = S.frameArrange(card, L, { route: null, target: info && info.target }, { fs: 14.5 }, 'tall');
  r.ringed = { ring: !!ringed.ring, leader: !!ringed.leader, note: says(ringed, 'ringed') };
  var led = S.frameArrange(card, L, { route: { pts: [[5, -20], [5, -40]], side: 'top', xe: 5 }, target: info && info.target }, { fs: 14.5 }, 'tall');
  r.ledNote = says(led, 'ringed');
  // the same layout, locked to a text size: opening a term never changes it
  var locked = S.frameSolve(card, L, at(930, 720), { route: info, lock: laptop.fs, open: { tech: true } });
  r.locked = locked.fs;
  r.techGrows = locked.h > laptop.h;
  // drawn: the frame is one group inside the one the view pans; every word is real text, never turned, none hit by the page's click handlers
  var svg = S.draw(g, L, { uid: 'x', labels: 'full', ext: { x0: laptop.x0, y0: laptop.y0, w: laptop.w, h: laptop.h }, frame: laptop });
  var fr = find(svg, 'smv-frame', []);
  r.frames = fr.length;
  r.frameText = fr.length ? texts(fr[0], []).length : 0;
  r.body = fr.length ? find(fr[0], 'smv-fr-body', []).length : 0;
  r.more = fr.length ? find(fr[0], 'smv-fr-more', []).length : 0;
  r.viewBox = svg.attrs.viewBox;
  r.hasNodeClass = fr.length ? find(fr[0], 'node', []).length + find(fr[0], 'edge', []).length + find(fr[0], 'edge-row', []).length : -1;
  // no frame, no card: the drawing is the machine alone
  var plain = S.draw(g, L, { uid: 'y', labels: 'full' });
  r.plainFrames = find(plain, 'smv-frame', []).length;
  r.plainBox = plain.attrs.viewBox;
  r.layoutBox = [L.w, L.h];
  out[name] = r;
});
process.stdout.write(JSON.stringify(out));
"""


def run_node():
    done = subprocess.run([NODE, "-e", HARNESS, str(VIEWER)], input=json.dumps(SAMPLES), capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@unittest.skipUnless(NODE, "needs node to lay out the frame")
class FrameLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = run_node()
        cls.js = VIEWER.read_text()

    def test_the_text_is_never_past_the_pages_size_nor_the_cap(self):
        for name, r in self.r.items():
            with self.subTest(name):
                self.assertEqual(r["pageSize"], 14.5, "the page's own text size")
                self.assertEqual(r["cap"], 62.5)
                for fs in r["fs"]:
                    self.assertGreaterEqual(fs, r["minFs"])
                    self.assertLessEqual(fs, 62.5, "a huge drawing does not get a giant frame")
                for px in (r["onScreen"], r["onScreenPhone"], r["onScreenHuge"]):
                    self.assertLessEqual(px, r["pageSize"] + 0.05, "never larger than the page's own text on screen")

    def test_the_words_are_readable_or_folded_never_in_between(self):
        """Where both cannot hold the machine wins and the words fold to their headings: on screen at least minPx (read as
        they open) or under FR_LOD (folded), never the 8 to 11px that is neither."""
        for name, r in self.r.items():
            with self.subTest(name):
                for px in (r["onScreen"], r["onScreenPhone"], r["onScreenHuge"]):
                    self.assertTrue(px >= r["minPx"] - 1e-6 or px < r["lod"], f"{px}px on screen is neither read nor folded")

    def test_the_machine_keeps_its_size_the_words_take_what_is_left(self):
        """The frame costs the machine at most (1 - keep) of the size it fits at alone, wherever the words can be made small
        enough to allow it (the text size has a floor, under which the frame's own padding is all that is left)."""
        for name, r in self.r.items():
            with self.subTest(name):
                for i in (0, 1):
                    if r["fs"][i] > r["minFs"] + 1e-6:
                        self.assertGreaterEqual(r["s"][i], r["hard"] * r["ref"][i] - 1e-6)
                    self.assertGreater(r["s"][i], 0)

    def test_better_words_with_the_machine_kept_win_then_folded_then_a_machine_given_up(self):
        for name, r in self.r.items():
            with self.subTest(name):
                words_over_folded, folded_over_lost, bigger_words, kept_over_lost, same = r["cmp"]
                self.assertGreater(words_over_folded, 0)
                self.assertGreater(folded_over_lost, 0, "a kept machine with folded words beats a lost one with words")
                self.assertGreater(bigger_words, 0)
                self.assertGreater(kept_over_lost, 0)
                self.assertEqual(same, 0)

    def test_a_long_path_is_one_link_however_many_lines_it_wraps_to(self):
        for name, r in self.r.items():
            with self.subTest(name):
                long_one, short_one = r["links"]
                self.assertEqual(len(r["links"]), 2, "one link a place")
                self.assertGreater(long_one[0], 1, "wrapped over several lines")
                self.assertEqual(long_one[1], long_one[2], "every character of the path is on one of its lines")
                self.assertEqual(short_one[0], 1)

    def test_with_no_leader_the_callout_says_where_the_ring_is(self):
        self.assertTrue(any(r["target"] for r in self.r.values()), "the samples include a drawing with a problem to point at")
        for name, r in self.r.items():
            with self.subTest(name):
                if r["target"]:
                    self.assertTrue(r["ringed"]["ring"])
                    self.assertFalse(r["ringed"]["leader"])
                    self.assertTrue(r["ringed"]["note"], "the words say what the ring is")
                    self.assertFalse(r["ledNote"], "with a leader there is nothing to explain")

    def test_a_text_size_that_is_locked_stays_when_technical_detail_opens(self):
        for name, r in self.r.items():
            with self.subTest(name):
                self.assertEqual(r["locked"], r["fs"][0])
                self.assertTrue(r["techGrows"], "the frame grows, the text keeps its size")

    def test_the_first_whole_word_of_each_term_is_the_one_marked(self):
        r = self.r["v-m-f-731f33420e-0"]
        card = SAMPLES["v-m-f-731f33420e-0"]["card"]
        seen = set()
        for field, spans in r["marks"].items():
            text = card[field] if field in card else (card.get("tech") or {}).get(field, "")
            for sp in spans:
                self.assertNotIn(sp["k"], seen, "one place for each term")
                seen.add(sp["k"])
                word = text[sp["s"]:sp["e"]]
                self.assertIn(word.lower(), [f.lower() for f in card["terms"][sp["k"]]["forms"]])
                before = text[sp["s"] - 1:sp["s"]]
                after = text[sp["e"]:sp["e"] + 1]
                self.assertFalse(before.isalnum() or after.isalnum(), "whole words only")

    def test_wrapping_never_cuts_a_word_unless_it_is_longer_than_the_line(self):
        a, b, c = self.r["v-m-f-731f33420e-0"]["lines"]
        self.assertTrue(all(e - s <= 70 / 7 + 1e-9 for s, e in a), "every line within the width")
        self.assertEqual(b, [])
        self.assertGreater(len(c), 1, "a word longer than the line is broken, never run past it")

    def test_the_frame_is_drawn_in_the_group_the_view_pans_so_it_zooms_with_the_drawing(self):
        for name, r in self.r.items():
            with self.subTest(name):
                self.assertEqual(r["frames"], 1)
                self.assertGreater(r["frameText"], 10, "real text, not a picture of it")
                self.assertGreater(r["body"], 0, "the words that fold to their headings at small sizes")
                self.assertGreater(r["more"], 0)
                self.assertEqual(r["hasNodeClass"], 0, "nothing in it looks like a stage or a path to the page's click handlers")
                self.assertEqual(r["plainFrames"], 0, "no card, no frame")
                self.assertEqual(r["plainBox"], f"0 0 {r['layoutBox'][0]} {r['layoutBox'][1]}")
                x0, y0, w, h = (float(v) for v in r["viewBox"].split())
                self.assertLess(x0, 0 + 1e-9)
                self.assertLess(y0, 0 + 1e-9)

    def test_every_frame_obeys_its_geometry_rules(self):
        geo = lay_out(SAMPLES)
        self.assertTrue(geo)
        for name, modes in geo.items():
            for mode, g in modes.items():
                self.assertTrue(g["frames"], "laid out for a laptop, a phone and a big screen, and with details opened")
                self.assertEqual(problems(g), [], f"{name} {mode}")
                for fr in g["frames"]:
                    self.assertEqual(frame_problems(g, fr), [], f"{name} {mode} {fr['vp']} {fr['open']}")
                    self.assertTrue(fr["leader"] or fr["ring"], "the problem is always pointed at: a leader, else a ring")


class SemanticZoom(unittest.TestCase):
    def test_small_text_folds_to_its_heading_by_one_class_never_a_new_layout(self):
        js = VIEWER.read_text()
        css = CSS.read_text()
        self.assertIn("FR_LOD = 8", js)
        zoomed = js[js.index("function frameZoomed()"):js.index("function frameZoomed()") + 500]
        self.assertIn("frEl.classList.toggle('smv-fr-small', small)", zoomed)
        self.assertIn("FR_LOD * 1.08", zoomed, "a little slack so it does not flicker")
        self.assertIn(".smv-fr-small .smv-fr-body{opacity:0;pointer-events:none}", css)
        self.assertNotIn("visibility:hidden", css[css.index("The frame: a finding"):], "folded words stay tabbable, and are zoomed to on focus")
        self.assertIn(".smv-fr-small .smv-fr-more{display:inline}", css)
        self.assertIn("@media (prefers-reduced-motion:reduce){.smv-fr-body{transition:none}}", css)
        self.assertIn("user-select:none", css, "a drag moves the drawing, it does not select words")

    def test_the_card_steps_aside_to_the_eye_only_once_the_drawing_is_built(self):
        css = CSS.read_text()
        rule = css[css.index("@media screen{.smv-carded"):]
        rule = rule[:rule.index("}}") + 2]
        self.assertIn(".smv-carded>h4.fwhat,.smv-carded>dl.plain,.smv-carded>details.tech{", rule)
        self.assertNotIn("display:none", rule, "display:none takes the words from a screen reader, the heading list and Find")
        for needle in ("position:absolute", "clip-path:inset(50%)", "overflow:hidden"):
            self.assertIn(needle, rule)
        js = VIEWER.read_text()
        self.assertIn("card.classList.add('smv-carded')", js)
        self.assertLess(js.index("opening();\n      var card = fr"), js.index("card.classList.add('smv-carded')"))
        self.assertIn("n.setAttribute('tabindex', '-1')", js, "the hidden copies are not a second set of tab stops")

    def test_the_words_of_the_frame_are_for_the_eye_and_its_controls_for_the_keyboard(self):
        js = VIEWER.read_text()
        drawn = js[js.index("function frDrawText"):js.index("function draw(g, lay, opts)")]
        self.assertEqual(drawn.count("'aria-hidden': 'true'"), 5, "the text, boxes, pill, more-mark, ring: said once, by the card's copy")
        self.assertIn("if (parent.insertBefore && parent.firstChild !== gr)", drawn, "first in reading and tab order")
        self.assertIn("smv-fr-focus", drawn, "a link's ring is a box round its lines, as the other controls draw theirs")
        css = CSS.read_text()
        self.assertIn("vector-effect:non-scaling-stroke", css, "a focus ring stays two pixels at any zoom")
        self.assertNotIn(".smv-fr-link:focus-visible text{outline", css)

    def test_pressing_a_control_of_a_folded_frame_zooms_to_it_and_announces_it(self):
        js = VIEWER.read_text()
        show = js[js.index("function frameShow"):js.index("view.addEventListener('focusin'")]
        self.assertIn("fr.fs * scale < FR_LOD * 1.08", show)
        self.assertIn("panInto(box, null, freeRoom(), scale, tx, ty)", show)
        self.assertIn("if (box && opened) { frameShow(box); }", js, "a meaning or Technical detail opened while folded is made readable")
        self.assertIn("matches(':focus-visible')", js, "a keyboard focus pans and zooms to the control; a press does not move it from under the pointer")
        act = js[js.index("function frameAct"):js.index("this.frameOpen")]
        self.assertEqual(act.count("say("), 2)

    def test_on_paper_the_drawing_is_the_machine_alone(self):
        js, css = VIEWER.read_text(), CSS.read_text()
        self.assertIn(".smv-printing .smv-frame{display:none}", css)
        self.assertIn("@media print{.smv-frame{display:none}}", css)
        paper = js[js.index("this.forPrint = function"):js.index("function settleMode")]
        self.assertIn("var pe = fr ? { x0: 0, y0: 0, w: lay.w, h: lay.h } : ext;", paper)

    def test_the_view_is_sized_again_when_the_port_changes_and_never_inside_the_observer(self):
        js = VIEWER.read_text()
        self.assertIn("function reopen()", js)
        self.assertIn("if (fr && laidOut && shown()) { build(); }", js, "the words are sized for the new port")
        self.assertEqual(js.count("reopen();"), 2, "on a resize and on turning the toolbar")
        ro = js[js.index("var roWait = 0;"):js.index("ro.observe(view)")]
        self.assertIn("requestAnimationFrame(run)", ro, "a loop error is the browser's word for work done inside the callback")

    def test_terms_and_technical_detail_open_in_the_drawing_and_the_keyboard_reaches_them(self):
        js = VIEWER.read_text()
        self.assertIn("data-act", js)
        for needle in ("frameSet({ tech: !frOpen.tech }, 'tech')", "frameSet({ term: frOpen.term === k ? null : k }, 't' + k)",
                       "e.key === 'Escape'", "e.key === 'Enter' || e.key === ' '"):
            self.assertIn(needle, js)
        self.assertIn("ty += (was - fr.anchors[anchor]) * scale", js, "the line pressed stays where it was on screen")


class PageBarAbove(unittest.TestCase):
    def test_the_page_bar_stays_above_every_drawing_control_when_scrolled_under(self):
        import re
        src = (ROOT / "skill/statemap/scripts/smlib/render.py").read_text()
        nav = int(re.search(r"nav\.alts\{[^}]*z-index:(\d+)", src).group(1))
        css = CSS.read_text()
        inline = [int(z) for z in re.findall(r"z-index:(\d+)", css) if int(z) < 50]  # full screen and floating bars sit above on purpose
        self.assertGreater(nav, max(inline), "a toolbar, menu or find box scrolled under the page bar must not paint over it")


class CardData(unittest.TestCase):
    """The words of a card, as plain text, ready for the drawing to frame itself with."""

    def build(self):
        from smlib import render
        f = finding(message="State `pending` has no way out: no transition leaves the state, so the fragment_index stays put.",
                    verdict_reason="The **fragment_index** is never reset.", suggestion="Add a `done` state.",
                    verdict_terms=[note()])
        style = render._with_defaults(render.read_json(render.STYLE_FILE))
        ctx = render.Ctx(model(findings=[f], repo="/tmp/none", bundle="t"), style, "{path}", None)
        return render, f, ctx

    def test_every_field_is_plain_text_with_no_markup(self):
        render, f, ctx = self.build()
        tm = render.TermMarks(f, ctx)
        card = render.card_data(f, ctx, 3, tm)
        self.assertEqual(card["n"], 3)
        self.assertEqual(card["sev"], "medium")
        for key in ("title", "summary", "why", "impact", "todo", "sure"):
            self.assertTrue(card[key], key)
            self.assertNotRegex(card[key], r"[`*]|<[a-z/]", f"{key} is plain text")
        self.assertNotIn("*", card["tech"]["ruling"])
        self.assertEqual(card["tech"]["id"], f["id"])
        self.assertTrue(card["sevColour"].startswith("#"))
        self.assertLessEqual(len(card["summary"]), 300, "the summary is short enough to read in place")
        json.dumps(card)  # it travels in the drawing's own data

    def test_no_place_the_finding_names_is_lost_when_the_drawing_says_them(self):
        """The card's own words step aside on screen, so every place, the machine's section and the path travel in the data."""
        render, _, ctx = self.build()
        evidence = [{"file": f"app/f{i}.py", "line": i + 1} for i in range(14)]
        f = finding(evidence=evidence, path=["start", "pending", "done"], machine="shop:orders")
        card = render.card_data(f, ctx, None, render.TermMarks(f, ctx))
        self.assertEqual([w["t"] for w in card["where"]], [f"app/f{i}.py:{i + 1}" for i in range(12)], "the card's Technical detail lists up to 12")
        self.assertTrue(all(w["h"] for w in card["where"]))
        self.assertEqual(card["tech"]["path"], "start → pending → done")
        self.assertEqual(card["tech"]["machine"]["t"], "machine shop:orders")
        self.assertEqual(card["tech"]["machine"]["h"], "#" + ctx.anchor("shop:orders"))
        bare = render.card_data(finding(), ctx, None, render.TermMarks(finding(), ctx))
        self.assertEqual(bare["tech"]["path"], "")
        json.dumps(card)

    def test_each_term_carries_its_meaning_and_the_words_to_find_it_by(self):
        render, f, ctx = self.build()
        card = render.card_data(f, ctx, 1, render.TermMarks(f, ctx))
        self.assertTrue(card["terms"])
        for t in card["terms"]:
            self.assertEqual(set(t), {"k", "term", "meaning", "here", "forms"})
            self.assertTrue(t["forms"], "the forms the words really use")
        self.assertEqual(len({t["k"] for t in card["terms"]}), len(card["terms"]))

    def test_only_the_first_drawing_of_a_card_carries_its_words(self):
        src = (ROOT / "skill/statemap/scripts/smlib/render.py").read_text()
        self.assertIn("if card and i == 0:", src)
        self.assertIn("focus_drawing(f, ctx, card_data(f, ctx, number, tm))", src)


class Transport(unittest.TestCase):
    """Back, Play and Forward are in the drawing's own toolbar, not the step bar."""

    def setUp(self):
        self.js = VIEWER.read_text()

    def test_the_toolbar_has_them_and_hides_them_where_the_drawing_has_no_flow(self):
        self.assertIn("add('back', control('Back', 'Back one step', 'prev'", self.js)
        self.assertIn("add('fwd', control('Forward', 'Forward one step', 'next'", self.js)
        self.assertIn("add('play', control('Play'", self.js)
        self.assertIn("[backBtn, playBtn, fwdBtn].forEach(function (b) { b.hidden = !hasFlow; });", self.js)

    def test_the_step_bar_no_longer_carries_them(self):
        make = self.js[self.js.index("function makeFlowBar"):]
        make = make[:make.index("\n  }\n")]
        self.assertNotIn("fb.back", make)
        self.assertNotIn("fb.play", make)
        self.assertNotIn("fb.next", make)
        self.assertNotRegex(CSS.read_text(), r"data-fb=(back|next)")

    def test_pressing_one_starts_the_flow_of_its_own_drawing_when_none_is_running(self):
        src = self.js[self.js.index("function transportStart"):self.js.index("function transportFor")]
        self.assertIn("hook('flowFor')", src)
        self.assertIn("flowIsOf(host)", src)
        self.assertIn("transportPlay(host, trigger) { if (transportStart(host, trigger)) { flowToggle(); } }", src)
        # a flow started from a card's own button has no owner: it belongs to the drawing it plays in, and to no other toolbar
        own = self.js[self.js.index("function flowIsOf"):self.js.index("function transportStart")]
        self.assertIn("if (flow.owner) { return flow.owner === host; }", own)
        self.assertIn("instances[i] === flow.inst", own)
        self.assertNotIn("!flow.owner ||", src)
        self.assertIn("flowStep(d)", src)
        self.assertIn("transport: { play: transportPlay, step: transportStep, state: transportFor }", self.js)

    def test_the_state_reaches_every_toolbar(self):
        self.assertIn("function transportShow() { instances.forEach(", self.js)
        self.assertGreaterEqual(self.js.count("transportShow();"), 3, "on a step, on stop and on a drawing's first build")

    def test_the_side_column_in_landscape_the_bottom_row_in_portrait(self):
        self.assertIn("return landscape && !onPhone ? 'side' : 'bottom';", self.js)
        self.assertIn(".smv.smv-side .smv-bar", CSS.read_text())
        self.assertIn("border-top:1px solid #E3E5E8", CSS.read_text(), "the row's rule is above it, against the drawing")


if __name__ == "__main__":
    unittest.main()
