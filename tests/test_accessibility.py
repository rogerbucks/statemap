"""The report meets WCAG 2.2 AA: contrast of the style file and page colours, and the page's structure."""

import json
import re
import shutil
import unittest
from html.parser import HTMLParser
from pathlib import Path

from helpers import FIXTURE, ROOT, gold_out, run
from smlib import render

STYLE = json.loads((ROOT / "skill" / "statemap" / "style" / "statemap.style.json").read_text())
WHITE = "#ffffff"  # pills carry white text


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    chan = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in chan]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class Contrast(unittest.TestCase):
    def need(self, fg, bg, ratio, what):
        self.assertGreaterEqual(contrast(fg, bg), ratio, f"{what}: {fg} on {bg} is {contrast(fg, bg):.2f}:1, needs {ratio}:1")

    def test_the_formula_matches_known_values(self):
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21, places=1)
        self.assertAlmostEqual(contrast("#777777", "#ffffff"), 4.48, places=1)

    def test_every_pill_colour_carries_white_text_at_4_5(self):
        groups = {"severity": STYLE["severity"], "status": STYLE["status"], "mission_status": STYLE["mission_status"],
                  "layers": STYLE["layers"], "risk": STYLE["opportunity"]["risk"],
                  "delta": {k: v for k, v in STYLE["delta"].items() if isinstance(v, dict)}}
        for group, items in groups.items():
            for key, v in items.items():
                self.need(WHITE, v["colour"], 4.5, f"{group}.{key} pill text")
                self.assertTrue(v.get("label"), f"{group}.{key} has no text label, so colour would be the only cue")
        self.need(WHITE, STYLE["opportunity"]["accent"], 4.5, "opportunity accent pill text")

    def test_every_status_has_a_colour_and_a_label(self):
        from smlib.checks import LIFECYCLE
        self.assertEqual(set(STYLE["status"]), set(LIFECYCLE))

    def test_state_kinds_text_on_fill_and_outline_on_the_drawing(self):
        for key, k in STYLE["state_kinds"].items():
            self.need(k["text"], k["fill"], 4.5, f"state kind {key} label")
            self.need(k["stroke"], render.DIAGRAM_BG, 3, f"state kind {key} outline")

    def test_lines_in_the_drawing_are_3_to_1(self):
        self.need(STYLE["edges"]["default"], render.DIAGRAM_BG, 3, "default edge")
        self.need(STYLE["edges"]["entry"], render.DIAGRAM_BG, 3, "entry edge")
        for key, v in STYLE["severity"].items():
            self.need(v["colour"], render.DIAGRAM_BG, 4.5, f"severity {key} flag text and outline on the drawing")
        self.need(render.DIAGRAM_TEXT, render.DIAGRAM_BG, 4.5, "edge labels")

    def test_page_colours_in_both_schemes(self):
        for scheme, t in render.TOKENS.items():
            for fg in ("fg", "muted", "ok", "warn"):
                self.need(t[fg], t["bg"], 4.5, f"{scheme} {fg} on page")
                self.need(t[fg], t["card"], 4.5, f"{scheme} {fg} on card")
            self.need(t["banner_fg"], t["banner_bg"], 4.5, f"{scheme} banner")
            self.need(t["line"], t["bg"], 3, f"{scheme} control and card outlines")
            self.need(t["focus"], t["bg"], 3, f"{scheme} focus ring on page")
            self.need(t["focus"], t["card"], 3, f"{scheme} focus ring on card")
            self.need(STYLE["opportunity"]["accent"], t["bg"], 3, f"{scheme} opportunity outline") if scheme == "light" else None
            self.need(STYLE["planned"]["accent"], t["bg"], 3, f"{scheme} planned outline") if scheme == "light" else None


class Page(HTMLParser):
    """Collects what the structural tests need from the rendered report."""

    def __init__(self):
        super().__init__()
        self.headings, self.ids, self.links, self.svgs, self.tables = [], [], [], [], []
        self.tags, self.attrs = [], []
        self._link = None
        self._svg = None
        self._table = None
        self._head = None
        self._title = None
        self.focusable = []
        self.title_text = ""
        self.body_seen = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append(tag)
        self.attrs.append((tag, a))
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "body":
            self.body_seen = True
        if tag in ("a", "input", "summary") and self.body_seen:
            self.focusable.append((tag, a))
        if re.fullmatch(r"h[1-6]", tag):
            self._head = [int(tag[1]), ""]
        if tag == "a":
            self._link = [a.get("href", ""), ""]
        if tag == "svg":
            self._svg = {"attrs": a, "title": False, "desc": False}
            self.svgs.append(self._svg)
        if tag == "title" and self._svg is not None:
            self._svg["title"] = True
        if tag == "title" and self._svg is None:
            self._title = ""
        if tag == "desc" and self._svg is not None:
            self._svg["desc"] = True
        if tag == "table":
            self._table = {"caption": False, "th": []}
            self.tables.append(self._table)
        if tag == "caption" and self._table is not None:
            self._table["caption"] = True
        if tag == "th" and self._table is not None:
            self._table["th"].append(a.get("scope"))

    def handle_endtag(self, tag):
        if re.fullmatch(r"h[1-6]", tag) and self._head:
            self.headings.append(tuple(self._head))
            self._head = None
        if tag == "a" and self._link:
            self.links.append(tuple(self._link))
            self._link = None
        if tag == "svg":
            self._svg = None
        if tag == "table":
            self._table = None
        if tag == "title" and self._title is not None:
            self.title_text, self._title = self._title, None

    def handle_data(self, data):
        if self._head:
            self._head[1] += data
        if self._link:
            self._link[1] += data
        if self._title is not None:
            self._title += data


class RenderedReport(unittest.TestCase):
    def need(self, fg, bg, ratio, what):
        self.assertGreaterEqual(contrast(fg, bg), ratio, f"{what}: {fg} on {bg} is {contrast(fg, bg):.2f}:1, needs {ratio}:1")

    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        # With the shop's mission accepted, so the mission table and its sub-headings are on the page too.
        for name in ("mission.json", "expectations.json"):
            shutil.copy(FIXTURE / name, cls.out / name)
        assert run(cls.out, "analyse") == 0
        assert run(cls.out, "render") == 0
        cls.raw = next(cls.out.glob("*.report.html")).read_text()
        cls.page = Page()
        cls.page.feed(cls.raw)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_document_language_title_and_viewport(self):
        self.assertIn('<html lang="en">', self.raw)
        self.assertTrue(self.page.title_text.strip())
        self.assertIn("width=device-width,initial-scale=1", self.raw)
        self.assertNotIn("user-scalable=no", self.raw)

    def test_landmarks_and_a_skip_link_first_in_the_tab_order(self):
        tags = self.page.tags
        for landmark in ("header", "nav", "main"):
            self.assertEqual(tags.count(landmark), 1, landmark)
        tag, attrs = self.page.focusable[0]
        self.assertEqual((tag, attrs.get("class"), attrs.get("href")), ("a", "skip", "#main"))
        self.assertIn("main", self.page.ids)
        nav = next(a for t, a in self.page.attrs if t == "nav")
        self.assertTrue(nav.get("aria-label"))

    def test_the_altitude_switch_works_from_the_keyboard_and_shows_focus(self):
        radios = [a for t, a in self.page.attrs if t == "input"]
        self.assertEqual(len(radios), 3)
        for a in radios:
            self.assertTrue(a.get("aria-label"))
            self.assertNotIn("tabindex", a)
        self.assertIn(":focus-visible", self.raw)
        self.assertRegex(self.raw, r"#alt-o:focus-visible~nav label\[for=alt-o\]")

    def test_one_h1_and_no_skipped_heading_levels(self):
        levels = [lvl for lvl, _ in self.page.headings]
        self.assertEqual(levels.count(1), 1)
        self.assertEqual(levels[0], 1)
        for prev, cur in zip(levels, levels[1:]):
            self.assertLessEqual(cur, prev + 1, f"heading level jumps from h{prev} to h{cur}")
        self.assertTrue(all(text.strip() for _, text in self.page.headings), "an empty heading")

    def test_every_section_is_named_by_its_heading(self):
        sections = [a for t, a in self.page.attrs if t == "section" and a.get("id")]
        self.assertGreaterEqual(len(sections), 5)
        for a in sections:
            labelled = a.get("aria-labelledby")
            self.assertTrue(labelled, f"section {a['id']} has no accessible name")
            self.assertIn(labelled, self.page.ids)

    def test_ids_are_unique_and_every_in_page_link_lands(self):
        ids = self.page.ids
        self.assertEqual(len(ids), len(set(ids)), sorted({i for i in ids if ids.count(i) > 1}))
        for href, text in self.page.links:
            if href.startswith("#") and len(href) > 1:
                self.assertIn(href[1:], ids, f"{text!r} links to a missing target")

    def test_link_text_makes_sense_out_of_context(self):
        vague = {"", "here", "click here", "more", "link", "read more", "this", "go"}
        for href, text in self.page.links:
            self.assertNotIn(text.strip().lower(), vague, f"link to {href} has the text {text!r}")
        self.assertTrue(any(t.startswith("finding ") for _, t in self.page.links) or any(t.startswith("machine ") for _, t in self.page.links))

    def test_every_drawing_is_an_image_with_a_name_and_a_description(self):
        self.assertTrue(self.page.svgs)
        for s in self.page.svgs:
            self.assertEqual(s["attrs"].get("role"), "img")
            self.assertTrue(s["title"] and s["desc"])
            for ref in s["attrs"]["aria-labelledby"].split():
                self.assertIn(ref, self.page.ids + re.findall(r'<(?:title|desc) id="([^"]+)"', self.raw))

    def test_severity_and_status_are_words_as_well_as_colours(self):
        pills = re.findall(r'<span class="pill" style="background:#[0-9A-Fa-f]{6}">([^<]*)</span>', self.raw)
        self.assertTrue(pills)
        self.assertTrue(all(p.strip() for p in pills), "a coloured pill with no text")
        cards = re.findall(r'<article class="finding sev-(\w+)[^"]*"[^>]*><div class="fh"><span class="pill"[^>]*>([^<]+)</span>', self.raw)
        self.assertTrue(cards)
        for sev, label in cards:
            self.assertEqual(label.lower(), sev)
        # A flagged state or transition in a drawing also carries a shape and the severity word.
        self.assertRegex(self.raw, r'<text [^>]*class="fl"[^>]*>▲ (critical|high|medium|low|info)</text>')

    def test_tables_have_captions_and_column_headers(self):
        self.assertTrue(self.page.tables)
        for t in self.page.tables:
            self.assertTrue(t["caption"])
            self.assertTrue(t["th"] and all(s == "col" for s in t["th"]))

    def test_the_mission_section_is_on_the_page(self):
        self.assertIn('id="mission"', self.raw)
        self.assertTrue(any("Mission capabilities" in c or "Mission" in c for _, c in self.page.headings))

    def test_it_stays_offline_and_the_script_is_only_an_inline_enhancement(self):
        self.assertNotRegex(self.raw, r"(?i)<script[^>]*\ssrc=|\son\w+=|javascript:")
        scripts = re.findall(r"(?i)<script\b([^>]*)>", self.raw)
        self.assertEqual(sorted(scripts), ["", ' type="application/json" id="sm-data"'], "one inline script and one data island, nothing else")
        self.assertNotRegex(self.raw, r"(?i)(src|href)=\"https?://|@import|url\(\s*['\"]?https?:")
        self.assertNotIn("<link", self.raw)

    def script(self):
        return re.search(r"<script>(.*?)</script\b[^>]*>", self.raw, re.S | re.I).group(1)

    def test_the_page_is_complete_without_scripting(self):
        # Nothing is hidden in the HTML itself, every control the script adds is built by the script, and the
        # altitude switch, the details and the contents list are native.
        body = re.sub(r"<script>.*?</script\b[^>]*>", "", self.raw, flags=re.S | re.I)
        self.assertNotRegex(body, r"<[^>]+\shidden[\s>=]")
        self.assertNotIn('id="q"', body)
        self.assertIn('class="toc"', body)
        self.assertIn("<details", body)
        self.assertEqual(body.count('type="radio"'), 3)

    def test_the_filter_bar_is_labelled_keyboard_operable_and_announced(self):
        js = self.script()
        for needle in ('<label for="q">', '<label for="grp">', "<legend>Show severity</legend>", 'type="search"', 'type="checkbox"',
                       'type="button"', "setAttribute('role','search')", "setAttribute('aria-label'", 'role="status"', 'aria-live="polite"', "Escape"):
            self.assertIn(needle, js)
        self.assertNotRegex(js, r"(?i)\.onclick|onkeydown|\.innerHTML\s*=\s*[^;]*(location|q\.value)")
        for word in ("Expand all", "Collapse all"):
            self.assertIn(word, js)
        self.assertNotRegex(js.replace("http://www.w3.org/2000/svg", ""), r"https?://|XMLHttpRequest|fetch\(|import\(|WebSocket")

    def test_a_link_to_a_part_hidden_at_this_altitude_opens_it_with_and_without_the_script(self):
        # Without it: CSS :target shows the part. With it: the script also opens collapsed groups and switches altitude.
        self.assertIn("main .lvl-w:target,main .lvl-f:target", self.raw)
        self.assertIn(".ruled-out:has(:target)", self.raw)
        js = self.script()
        for needle in ("hashchange", "scrollIntoView", ".open=true", "altitude('alt-f')", "focus("):
            self.assertIn(needle, js)

    def test_controls_have_a_visible_focus_ring_and_a_target_at_least_24px(self):
        self.assertRegex(self.raw, r"button:focus-visible,input:focus-visible,select:focus-visible")
        for rule in (r"\.tools button\{[^}]*min-height:(\d+)px", r"\.tools input\[type=search\],\.tools select\{[^}]*min-height:(\d+)px",
                     r"ul\.toc a\{[^}]*min-height:(\d+)px", r"nav\.alts label\{[^}]*min-height:(\d+)px"):
            self.assertGreaterEqual(int(re.search(rule, self.raw).group(1)), 24, rule)
        self.assertRegex(self.raw, r"\.tools input\[type=checkbox\]\{width:(\d+)px;height:(\d+)px")
        self.assertGreaterEqual(int(re.search(r"\.tools input\[type=checkbox\]\{width:(\d+)px", self.raw).group(1)), 18)

    def test_the_sticky_bar_does_not_cover_what_has_focus(self):
        self.assertRegex(self.raw, r"nav\.alts\{position:sticky;top:0")
        self.assertRegex(self.raw, r"html\{scroll-padding-top:7rem\}")
        css = re.search(r"@media print\{(.*)\}\s*</style>", self.raw, re.S).group(1)
        self.assertIn(".tools", css)

    def test_the_contents_list_is_a_labelled_nav_of_links_that_land(self):
        nav = re.search(r"<nav[^>]*>.*?</nav>", self.raw, re.S).group(0)
        self.assertIn('aria-label="Report view and contents"', nav)
        hrefs = re.findall(r'<li><a href="#([\w-]+)">', nav)
        self.assertGreaterEqual(len(hrefs), 5)
        for h in hrefs:
            self.assertIn(h, self.page.ids)

    def test_a_wide_drawing_scrolls_from_the_keyboard_and_has_a_name(self):
        for a in (a for t, a in self.page.attrs if t == "div" and a.get("class") == "diagram"):
            self.assertEqual(a.get("tabindex"), "0")
            self.assertTrue(a.get("aria-label"))

    def test_clicking_a_stage_arrow_finding_or_word_opens_a_reachable_explanation(self):
        js = self.script()
        for needle in ("setAttribute('role','complementary')", "setAttribute('aria-labelledby','ctx-h')", 'id="ctx-h" tabindex="-1"',
                       "pH.focus()", "lastTrigger.focus()", "e.key==='Escape'", "Close</button>",
                       "g.setAttribute('tabindex','0')", "g.setAttribute('role','button')", "e.key!=='Enter'&&e.key!==' '",
                       "x.setAttribute('tabindex','0')", "How it gets here", "What happens next", "Show how this happens"):
            self.assertIn(needle, js)
        self.assertIn("svg.setAttribute('role','group')", js, "the drawing must stop being an image so its parts can be reached")
        self.assertIn('class="term" data-term=', self.raw)

    def test_the_flow_plays_inside_the_drawing_pausable_stepwise_and_has_a_reduced_motion_fallback(self):
        js = self.script()
        for needle in ("matchMedia('(prefers-reduced-motion: reduce)')", "SMV.flow({", "explain:explainStep", "aria-current"):
            self.assertIn(needle, js)
        for needle in ("mode: 'whole', playing: false", "'Pause the flow'", "'Back one step'", "'Pause: hold the whole flow still'",
                       "'Whole flow: show every step moving at once'", "fb.hold.setAttribute('aria-pressed'",
                       "'Forward one step'", "'Stop the flow'", "setAttribute('role', 'progressbar')", "setAttribute('aria-live', 'polite')",
                       "'Whole flow shown, '", "'Press Play to go step by step.'",
                       "if (reduced()) { beltsClear(); return; }  // less motion: the marked path and its arrowheads show the way; nothing moves",
                       "flow.playing = !reduced();  // less motion: step by step, only as the reader asks"):
            self.assertIn(needle, js)
        self.assertRegex(self.raw, r"@media \(prefers-reduced-motion:reduce\)\{\*\{animation:none!important;transition:none!important")
        self.assertNotRegex(js, r"setInterval|loop")
        self.assertEqual(js.count("iterations"), 1, "only the moving dashes repeat, and only while a flow shows")
        self.assertIn("if (flow.i >= last) { flow.playing = false; }", js, "a flow ends by itself instead of starting over")
        self.assertIn("if (i < 0) { return; }  // Back in the whole flow: nothing to go back to, and its pause stays as it is\n    flow.playing = false;", js,
                      "stepping stops it playing")
        self.assertIn("fwdBtn.focus({ preventScroll: true })", js, "with Play gone (less motion), focus goes on to Forward")

    def test_highlight_colours_meet_contrast_on_the_drawing(self):
        self.need(render.HL, render.DIAGRAM_BG, 3, "walked path")
        self.need(render.PROBLEM, render.DIAGRAM_BG, 4.5, "problem step")
        self.need("#ffffff", render.HL, 3, "token outline")

    def test_without_the_script_every_finding_walk_and_machine_is_still_readable(self):
        import json as j
        body = re.sub(r"<script\b.*?</script\b[^>]*>", "", self.raw, flags=re.S | re.I)
        cards = re.findall(r'<article class="finding [^>]*>.*?</article>', body, re.S)
        self.assertTrue(cards)
        for c in cards:
            if " ruled" not in c.split(">", 1)[0]:
                walk = re.search(r'<div class="walk-in"><h5>How it happens</h5>.*?</ol>', c, re.S)  # open in the card, not folded away
                self.assertTrue(walk and "<li" in walk.group(0), "a finding with no step-by-step list")
        data = j.loads(re.search(r'<script type="application/json" id="sm-data">(.*?)</script>', self.raw, re.S).group(1))
        self.assertEqual(set(data), {"machines", "findings", "terms"})
        self.assertEqual(len(data["findings"]), len(cards))
        self.assertNotIn("</", re.search(r'id="sm-data">(.*?)</script>', self.raw, re.S).group(1))
        for term in data["terms"]:
            self.assertIn(f'id="term-{term.replace(" ", "-")}"', body, "every clickable word is also in the glossary")

    def test_the_script_parses(self):
        import shutil as sh
        import subprocess
        import tempfile
        node = sh.which("node")
        if not node:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.js"
            path.write_text(self.script())
            r = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_print_stylesheet_hides_chrome_and_forces_a_light_page(self):
        css = re.search(r"@media print\{(.*)\}\s*</style>", self.raw, re.S).group(1)
        self.assertIn(".skip,nav.alts{display:none}", css)
        self.assertIn("--bg:#ffffff", css)
        self.assertIn("break-inside:avoid", css)


if __name__ == "__main__":
    unittest.main()
