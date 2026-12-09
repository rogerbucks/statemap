"""The report is understandable in place: plain words, at about a 12-year-old's reading level, for someone with no context.

This is a key output requirement (see SKILL.md, section 7). These tests enforce it: every check has a plain template,
every finding card answers the five questions in order, every machine explains itself and what starts it, every arrow
is a numbered path with a condition, and no line is left unexplained.
"""

import json
import re
import shutil
import unittest

from helpers import ROOT, gold_out, machine, model, run
from smlib import plain, render
from smlib.checks import CHECKS, LIFECYCLE

QUESTIONS = ["Why it matters", "If it is not fixed", "What to do", "How sure we are"]
JARGON = re.compile(r"(?i)\b(transitions?|guards?|idempoten\w*|invariants?|predicates?|taint\w*|sinks?|fsm|state machines?|escalat\w+|"
                    r"nondetermin\w*|heuristics?|orphan\w*|semantics|enum|boolean)\b")


def syllables(word: str) -> int:
    word = word.lower()
    groups = re.findall(r"[aeiouy]+", word)
    n = len(groups) - (1 if word.endswith("e") and len(groups) > 1 and not word.endswith("le") else 0)
    return max(1, n)


def grade(text: str) -> float:
    """Flesch-Kincaid grade level; 12-year-olds read at about grade 7."""
    text = re.sub(r"[`“”*]", "", text)
    sentences = [s for s in re.split(r"[.!?]+\s", text + " ") if s.strip()]
    words = re.findall(r"[A-Za-z']+", text)
    if not sentences or not words:
        return 0.0
    return 0.39 * len(words) / len(sentences) + 11.8 * sum(syllables(w) for w in words) / len(words) - 15.59


class Templates(unittest.TestCase):
    def test_every_check_has_a_plain_template(self):
        missing = [cid for cid, _c, _f in CHECKS if cid not in plain.FINDING_TEXT]
        self.assertEqual(missing, [], "a check with no plain-language template would print raw tool text")
        # Findings a check raises under another id.
        for extra in ("machine-conflict",):
            self.assertIn(extra, plain.FINDING_TEXT)

    def test_each_template_answers_all_four_questions_with_nothing_left_unfilled(self):
        for cid, t in plain.FINDING_TEXT.items():
            self.assertEqual(set(t), {"what", "why", "impact", "todo"}, cid)
            for key, text in t.items():
                self.assertTrue(re.fullmatch(r"\{\w+\}", text) or text.strip().endswith((".", "?")), f"{cid}.{key} is not a sentence")
                self.assertNotRegex(text, r"\bTODO\b")
        f = {"id": "F-0000000000", "check": "dead-end-state", "message": "m", "machine": "m:x", "subject": "waiting",
             "severity": "low", "status": "confirmed", "category": "missing-state"}
        out = plain.plain_finding(f, model(machine("m:x", ["a", "waiting"], [])))
        self.assertIn("waiting", out["what"])
        for key in ("what", "why", "impact", "todo", "sure"):
            self.assertTrue(out[key] and "{" not in out[key], key)

    def test_templates_use_no_jargon_and_read_at_about_a_12_year_olds_level(self):
        for cid, t in plain.FINDING_TEXT.items():
            body = " ".join(t.values())
            self.assertIsNone(JARGON.search(body), f"{cid} uses jargon: {JARGON.search(body) and JARGON.search(body).group(0)}")
            self.assertLessEqual(grade(body), 11, f"{cid} reads at grade {grade(body):.1f}")
        everything = " ".join(" ".join(t.values()) for t in plain.FINDING_TEXT.values())
        self.assertLessEqual(grade(everything), 9, f"the templates together read at grade {grade(everything):.1f}")
        longest = max(len(s.split()) for t in plain.FINDING_TEXT.values() for s in t.values())
        self.assertLessEqual(longest, 38, "a template sentence is too long to follow")

    def test_unknown_checks_fall_back_to_the_tools_sentence_with_a_plain_frame(self):
        f = {"id": "F-1111111111", "check": "future-check", "message": "Something odd.", "severity": "low",
             "status": "candidate", "category": "security", "suggestion": "Do the thing."}
        out = plain.plain_finding(f, model())
        self.assertEqual(out["what"], "Something odd.")
        self.assertEqual(out["todo"], "Do the thing.")
        self.assertIn("security", out["why"])
        self.assertIn("Not checked yet", out["sure"])

    def test_every_status_has_a_plain_how_sure_line(self):
        for status in LIFECYCLE:
            f = {"id": "F-2222222222", "check": "dead-end-state", "message": "m", "severity": "low", "status": status,
                 "category": "missing-state", "verifier": "v"}
            self.assertTrue(plain.sure_text(f).strip(), status)

    def test_verifier_plain_words_replace_the_template_when_present(self):
        f = {"id": "F-3333333333", "check": "dead-end-state", "message": "m", "severity": "low", "status": "confirmed",
             "category": "missing-state", "subject": "s", "verdict_plain": "Orders freeze after payment fails.",
             "verdict_impact": "Customers wait for ever."}
        out = plain.plain_finding(f, model())
        self.assertEqual((out["what"], out["impact"]), ("Orders freeze after payment fails.", "Customers wait for ever."))
        f["status"] = "rejected"
        f["verdict_plain"] = "One lock covers every write."
        self.assertEqual(plain.plain_finding(f, model())["ruled_out"], "One lock covers every write.")
        self.assertNotIn("Customers wait", plain.plain_finding(f, model())["impact"], "a ruled-out finding keeps no impact line")


class Machines(unittest.TestCase):
    def test_a_function_name_becomes_words_and_a_leading_underscore_becomes_internal_helper(self):
        m = machine("smlib.cli:_plan_action", ["start"], [], kind="function")
        self.assertTrue(plain.is_internal(m["id"]))
        self.assertNotIn("_", plain.machine_title(m))
        self.assertEqual(plain.machine_title(m), "Plan action")
        self.assertIn("internal helper", plain.machine_ref(m))
        self.assertEqual(plain.summary_of(machine("x:cmd_plan", ["s"], [])), "Runs the `plan` command.")
        self.assertTrue(plain.summary_of(machine("x:load_config", ["s"], [])).startswith("Loads"))

    def test_the_extractors_own_summary_wins(self):
        m = machine("x:_plan_action", ["s"], [], summary="Handles the `statemap plan` command")
        self.assertEqual(plain.summary_of(m), "Handles the `statemap plan` command.")

    def test_a_summary_given_in_a_fragment_reaches_the_model(self):
        out = gold_out()
        try:
            frag = next((out / "fragments").glob("*.json"))
            data = json.loads(frag.read_text())
            data["machines"][0]["summary"] = "Plain words about this one."
            frag.write_text(json.dumps(data))
            self.assertEqual(run(out, "build"), 0)
            built = json.loads(next(out.glob("*.statemap.json")).read_text())
            self.assertIn("Plain words about this one.", [m.get("summary") for m in built["machines"]])
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_what_starts_a_machine_is_said(self):
        caller = machine("x:cmd_run", ["s", "t"], [{"from": "s", "to": "t", "event": "x._go", "channel": "call"}])
        callee = machine("x:_go", ["start", "end"], [{"from": "start", "to": "end", "event": "x._go", "channel": "call"}],
                         initial=["start"])
        mod = model(caller, callee, events={"call:x._go": {"emitters": [{"machine": "x:cmd_run"}], "consumers": [{"machine": "x:_go"}]}})
        self.assertIn("`x:cmd_run` calls it", plain.starts_text(callee, mod))
        entry = machine("x:web", ["a", "b"], [{"from": "a", "to": "b", "event": "POST /pay", "channel": "http", "entry": True}])
        self.assertIn("from outside the code", plain.starts_text(entry, model(entry)))

    def test_an_edge_label_says_what_makes_the_path_happen_never_the_functions_own_name(self):
        m = machine("smlib.cli:_plan_action", ["start", "a"], [], initial=["start"])
        guarded = {"from": "start", "to": "a", "event": "cli._plan_action", "channel": "call", "guard": "act == 'feature' and not args.id"}
        plain_call = {"from": "start", "to": "a", "event": "cli._plan_action", "channel": "call"}
        self.assertEqual(plain.edge_phrase(guarded, m), "if act is 'feature' and no args.id")
        self.assertNotIn("_plan_action", plain.edge_phrase(guarded, m))
        self.assertNotIn("_plan_action", plain.edge_phrase(plain_call, m))
        self.assertEqual(plain.edge_phrase(plain_call, m), "every time it is called")
        later = {"from": "a", "to": "start", "event": "refresh", "channel": None}
        self.assertEqual(plain.edge_phrase(later, m), "next, as `refresh` happens")

    def test_the_path_sentence_reads_from_x_when_y_it_goes_to_z(self):
        m = machine("x:f", ["start", "refused"], [], initial=["start"])
        t = {"from": "start", "to": "refused", "event": "f", "channel": "call", "guard": "n == 0"}
        self.assertEqual(plain.edge_sentence(t, m, render.states_of(m)), "From **start**, if n is 0, it goes to **refused**.")
        self.assertIn("any stage", plain.edge_sentence({**t, "from": "*"}, m, render.states_of(m)))


class Drawings(unittest.TestCase):
    def ctx(self, m):
        style = render._with_defaults(json.loads((ROOT / "skill/statemap/style/statemap.style.json").read_text()))
        return render.Ctx(model(m, findings=[], repo="/r", bundle="b"), style, "file://{abs}:{line}")

    def plan_like(self, n_extra=0):
        states = ["start", "refused", "a", "b", "accepted", "shown"]
        ts = [{"from": "start", "to": "refused", "event": "go", "channel": "call", "guard": f"act == {i}"} for i in range(3)]
        ts += [{"from": "start", "to": "a", "event": "go", "channel": "call", "guard": "x"},
               {"from": "start", "to": "accepted", "event": "go", "channel": "call", "guard": "y"},
               {"from": "accepted", "to": "shown", "event": "refresh"},  # a move between two boxes in one column
               {"from": "start", "to": "shown", "event": "go", "channel": "call", "guard": "z"},
               {"from": "shown", "to": "start", "event": "again"}]  # a way back
        ts += [{"from": "a", "to": "b", "event": f"e{i}"} for i in range(n_extra)]
        return machine("x:go", states, ts, initial=["start"])

    def test_every_path_is_a_numbered_arrow_and_there_is_no_line_without_an_arrowhead(self):
        m = self.plan_like()
        svg = render.layout_svg(m, self.ctx(m))
        self.assertIsNotNone(svg)
        self.assertNotIn("<line", svg)
        edge_paths = re.findall(r"<path d=\"M[^>]*>", svg.split("</defs>")[1])
        self.assertEqual(len(edge_paths), len(m["transitions"]))
        for p in edge_paths:
            self.assertIn("marker-end=", p, "a line with no arrowhead is unexplained")
        badges = re.findall(r'<text [^>]*class="en"[^>]*>(\d+)</text>', svg)
        self.assertEqual(badges, [str(i) for i in range(1, len(m["transitions"]) + 1)])

    def test_a_move_inside_one_column_and_a_way_back_go_round_through_the_gutter_and_lane(self):
        m = self.plan_like()
        svg = render.layout_svg(m, self.ctx(m))
        paths = re.findall(r'<path d="(M[^"]*)"', svg.split("</defs>")[1])
        by_event = {t["event"]: p for t, p in zip(m["transitions"], paths)}
        self.assertRegex(by_event["refresh"], r"^M[\d.]+ [\d.]+ H[\d.]+ V[\d.]+ H[\d.]+$", "same-column move is routed round the side")
        self.assertRegex(by_event["again"], r"^M[\d.]+ [\d.]+ H[\d.]+ V[\d.]+ H[\d.]+ V[\d.]+ H[\d.]+$", "way back runs through a lane")

    def test_paths_leave_and_arrive_at_different_heights_so_they_do_not_pile_up(self):
        m = self.plan_like()
        svg = render.layout_svg(m, self.ctx(m))
        starts = re.findall(r'<path d="M[\d.]+ ([\d.]+) C', svg.split("</defs>")[1])
        self.assertGreater(len(set(starts)), 3)

    def test_too_many_paths_gives_a_table_not_a_tangle(self):
        m = self.plan_like(n_extra=12)
        ctx = self.ctx(m)
        self.assertTrue(render.too_busy(m, ctx))
        self.assertIsNone(render.layout_svg(m, ctx))
        html = render.machine_section(m, ctx)
        self.assertIn("No picture", html)
        self.assertIn('<ol class="paths">', html)
        self.assertEqual(html.count("<li value="), len(m["transitions"]))

    def test_every_machine_section_has_a_summary_a_start_a_path_list_and_a_key(self):
        m = self.plan_like()
        html = render.machine_section(m, self.ctx(m))
        for needle in ('class="msum"', "What starts it:", '<ol class="paths">', "The numbers match the circles"):
            self.assertIn(needle, html)
        self.assertEqual(html.count("<li value="), len(m["transitions"]), "every path is listed in words")
        self.assertIn("From <strong>start</strong>, if act is 0, it goes to <strong>refused</strong>.", html)
        self.assertIn("internal helper" if plain.is_internal(m["id"]) else "x:go", html)

    def test_the_legend_explains_every_mark(self):
        out = gold_out()
        try:
            self.assertEqual(run(out, "render"), 0)
            raw = next(out.glob("*.report.html")).read_text()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        for needle in ("How to read a picture", "number in a circle", "Purple arrow", "Dashed arrow", "green dot", "Any stage",
                       "every line is a path"):
            self.assertIn(needle, raw)


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        src = next(cls.out.glob("*.statemap.json"))
        data = json.loads(src.read_text())
        data["findings"][0]["status"] = "rejected"  # one ruled out, so the collapsed group is on the page
        data["findings"][0]["verdict_reason"] = "The code has a lock."
        src.write_text(json.dumps(data))
        assert run(cls.out, "render") == 0
        cls.raw = next(cls.out.glob("*.report.html")).read_text()
        cls.model = json.loads(src.read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def cards(self):
        return re.findall(r'(<article class="finding [^>]*>.*?</article>)', self.raw, re.S)

    def test_every_finding_is_on_the_page_as_a_card(self):
        ids = {f["id"] for f in self.model["findings"]}
        self.assertTrue(ids)
        self.assertEqual({re.search(r'id="(F-[0-9a-f]+)"', c).group(1) for c in self.cards()}, ids)

    def test_every_card_answers_the_questions_in_order_with_the_technical_detail_below(self):
        for card in self.cards():
            self.assertIn('<h4 class="fwhat">', card)
            if 'ruled' in card.split(">", 1)[0]:
                self.assertIn("<dt>Why it was a false alarm</dt>", card)
            else:
                dts = re.findall(r"<dt>([^<]+)</dt>", card)
                self.assertEqual(dts, QUESTIONS)
            self.assertLess(card.index('<h4 class="fwhat">'), card.index('class="tech"'))
            self.assertIn("Technical detail", card)
            what = re.search(r'<h4 class="fwhat">(.*?)</h4>', card, re.S).group(1)
            self.assertNotRegex(re.sub(r"<[^>]+>", "", what), r"F-[0-9a-f]{10}", "the headline carries an id")

    def test_a_ruled_out_finding_is_hidden_at_working_and_collapsed_at_full(self):
        rejected = [f for f in self.model["findings"] if f["status"] == "rejected"]
        self.assertTrue(rejected, "the fixture should have a rejected finding (see test_pipeline)")
        for f in rejected:
            card = next(c for c in self.cards() if f'id="{f["id"]}"' in c)
            self.assertIn(" done", card.split(">", 1)[0])  # CSS hides .done at Overview and Working
        for m in re.finditer(r'<details class="ruled-out lvl-f">(.*?)</details>', self.raw, re.S):
            self.assertIn("Ruled out", m.group(1))
        self.assertIn('class="ruled-out lvl-f"', self.raw)
        self.assertNotIn('class="ruled-out lvl-f" open', self.raw)

    def test_the_overview_opens_with_a_plain_paragraph_and_the_most_important_problems(self):
        overview = re.search(r'<section id="overview".*?</section>', self.raw, re.S).group(0)
        lede = re.search(r'<p class="lede">(.*?)</p>', overview, re.S).group(1)
        text = re.sub(r"<[^>]+>", "", lede)
        self.assertLess(overview.index('class="lede"'), overview.index('class="cards"'), "the paragraph comes before the numbers")
        self.assertRegex(text, r"We read \d+ source files? and drew \d+ small pictures?")
        self.assertRegex(text, r"possible problems?")
        self.assertLessEqual(grade(text), 11, f"the opening paragraph reads at grade {grade(text):.1f}")
        self.assertIn("The most important problems, in plain words", overview)
        self.assertIn("Words used in this report", overview)

    def test_every_machine_explains_itself(self):
        sections = re.findall(r'<section class="machine lvl-f".*?</section>', self.raw, re.S)
        self.assertEqual(len(sections), len(self.model["machines"]))
        for s in sections:
            self.assertIn('class="msum"', s)
            self.assertIn("What starts it:", s)
            title = re.search(r"</span>\s*([^<]+?)(?:<span|</h4>)", re.search(r"<h4.*?</h4>", s, re.S).group(0), re.S).group(1)
            self.assertFalse(title.strip().startswith("_"), "a leading underscore in a heading")

    def test_the_report_never_names_a_path_by_repeating_its_function(self):
        # Edge labels (<text class="el">) come from the condition or the trigger.
        for label in re.findall(r'<text [^>]*class="el"[^>]*>([^<]*)</text>', self.raw):
            self.assertNotRegex(label, r"^_|\._")


class VerdictFields(unittest.TestCase):
    def test_the_verdict_schema_and_brief_ask_for_plain_words(self):
        schema = json.loads((ROOT / "skill/statemap/schema/verdict.schema.json").read_text())
        self.assertIn("plain", schema["properties"])
        self.assertIn("impact", schema["properties"])
        brief = (ROOT / "skill/statemap/references/prompts/verify.md").read_text()
        for needle in ('"plain"', '"impact"', "12-year-old"):
            self.assertIn(needle, brief)

    def test_plain_fields_are_applied_kept_and_shown(self):
        out = gold_out()
        try:
            data = json.loads(next(out.glob("*.statemap.json")).read_text())
            f = next(x for x in data["findings"] if x["status"] == "candidate")
            verdict = {"schema": "statemap.verdict/1", "finding": f["id"], "verdict": "confirmed", "reason": "Technical reason.",
                       "plain": "Orders freeze when payment fails.", "impact": "Customers wait for ever.",
                       "evidence": [{"file": f["evidence"][0]["file"], "line": f["evidence"][0]["line"]}], "verifier": "t"}
            (out / "verdicts").mkdir(exist_ok=True)
            (out / "verdicts" / f"{f['id']}.json").write_text(json.dumps(verdict))
            self.assertEqual(run(out, "verdicts"), 0)
            self.assertEqual(run(out, "analyse"), 0)  # a re-run must not drop them
            self.assertEqual(run(out, "render"), 0)
            data = json.loads(next(out.glob("*.statemap.json")).read_text())
            g = next(x for x in data["findings"] if x["id"] == f["id"])
            self.assertEqual((g["verdict_plain"], g["verdict_impact"]), ("Orders freeze when payment fails.", "Customers wait for ever."))
            raw = next(out.glob("*.report.html")).read_text()
            self.assertIn("Orders freeze when payment fails.", raw)
            self.assertIn("Customers wait for ever.", raw)
            self.assertIn("Technical reason.", raw)
        finally:
            shutil.rmtree(out, ignore_errors=True)


class Docs(unittest.TestCase):
    def test_plain_language_is_a_stated_output_requirement(self):
        skill = (ROOT / "skill/statemap/SKILL.md").read_text()
        readme = (ROOT / "README.md").read_text()
        for text in (skill, readme):
            self.assertIn("12-year-old", text)
            self.assertIn("plain", text.lower())
        self.assertIn("Plain language is a key output requirement", skill)
        guide = (ROOT / "skill/statemap/references/extraction-guide.md").read_text()
        self.assertIn("summary", guide)


if __name__ == "__main__":
    unittest.main()
