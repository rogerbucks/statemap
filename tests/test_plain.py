"""The report is understandable in place: plain words, at about a 12-year-old's reading level, for someone with no context.

This is a key output requirement (see SKILL.md, section 7). These tests enforce it: every check has a plain template,
every finding card answers the five questions in order, every machine explains itself and what starts it, every arrow
is a numbered path with a condition, and no line is left unexplained.
"""

import html
import json
import re
import shutil
import unittest

import fallback_geometry

from helpers import ROOT, gold_out, machine, model, run
from smlib import geom, plain, render
from smlib.checks import CHECKS, LIFECYCLE

QUESTIONS = ["Why it matters", "If it is not fixed", "Where in the code", "What to do", "How sure we are"]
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
        for needle in ("How to read a picture", "number in a circle", "Purple arrow", "Dashed arrow", "small dot", "(a dashed outline)",
                       "(a double outline)", "Any stage",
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
                # the card's own questions; "How this happens" has its own, inside its collapsed account
                dts = re.findall(r"<dt>([^<]+)</dt>", re.sub(r'<details class="how".*?</details>', "", card, flags=re.S))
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


class Conditions(unittest.TestCase):
    def test_a_condition_keeps_its_meaning(self):
        g = plain.guard_plain
        self.assertEqual(g("x is not None"), "x is not None")
        self.assertEqual(g("'a' not in statuses"), "'a' not in statuses")
        self.assertEqual(g("a != b"), "a is not b")
        self.assertEqual(g("act == 'x' and not args.id"), "act is 'x' and no args.id")
        self.assertEqual(g("not ready or n == 0"), "no ready or n is 0")
        self.assertEqual(g("fix != 'critical' and not security"), "fix is not 'critical' and no security")
        for out in (g("x != y"), g("v is not None"), g("k not in d")):
            self.assertNotIn("is no ", out)
            self.assertNotRegex(out, r"\bno in\b")


class Walks(unittest.TestCase):
    def build(self):
        return machine("x:go", ["start", "mid", "stuck", "done", "island"],
                       [{"from": "start", "to": "mid", "event": "a"}, {"from": "mid", "to": "stuck", "event": "b", "guard": "n > 1"},
                        {"from": "mid", "to": "done", "event": "c"}],
                       initial=["start"], states_kinds=None) if False else machine(
            "x:go", [{"id": "start", "kind": "initial"}, "mid", "stuck", {"id": "done", "kind": "terminal"}, "island"],
            [{"from": "start", "to": "mid", "event": "a", "id": "t1"}, {"from": "mid", "to": "stuck", "event": "b", "guard": "n > 1", "id": "t2"},
             {"from": "mid", "to": "done", "event": "c", "id": "t3"}], initial=["start"])

    def finding(self, check, subject, m):
        return {"id": "F-4444444444", "check": check, "subject": subject, "machine": m["id"], "message": "m", "severity": "low",
                "status": "confirmed", "category": "missing-state"}

    def test_a_walk_goes_from_the_start_step_by_step_to_the_problem(self):
        m = self.build()
        mod = model(m)
        steps = plain.walk_for_finding(self.finding("dead-end-state", "stuck", m), mod, "It is stuck.")
        self.assertEqual([s["n"] for s in steps], [1, 2, 2])
        self.assertEqual([s["problem"] for s in steps], [False, False, True])
        self.assertTrue(steps[0]["caption"].startswith("Step 1. From start"))
        self.assertIn("The problem: It is stuck.", steps[-1]["caption"])

    def test_a_walk_to_a_move_ends_on_that_move(self):
        m = self.build()
        steps = plain.walk_for_finding(self.finding("unhandled-failure", "t2", m), model(m), "Nothing handles it.")
        self.assertEqual([s["n"] for s in steps], [1, 2])
        self.assertTrue(steps[-1]["problem"])

    def test_an_unreachable_stage_says_so_instead_of_inventing_a_path(self):
        m = self.build()
        steps = plain.walk_for_finding(self.finding("unreachable-state", "island", m), model(m), "Nothing leads here.")
        self.assertEqual(len(steps), 1)
        self.assertIn("Nothing leads to", steps[0]["caption"])

    def test_a_machine_level_finding_and_a_finding_with_no_machine_each_get_one_honest_line(self):
        m = self.build()
        whole = plain.walk_for_finding(self.finding("no-failure-state", "", m), model(m), "No error stage.")
        self.assertIn("whole machine", whole[0]["caption"])
        none = plain.walk_for_finding({"id": "F-5", "check": "unresolved-ref", "subject": "a:b:c", "machine": None, "message": "m"}, model(), "Missing.")
        self.assertIn("not one machine", none[0]["caption"])

    def test_normal_flow_is_the_shortest_way_to_a_proper_finish(self):
        steps = plain.normal_flow(self.build())
        self.assertEqual([s["n"] for s in steps[:-1]], [1, 3])
        self.assertIn("finishes in “done”", steps[-1]["caption"])
        self.assertTrue(steps[-1]["end"], "the closing step is marked, so the drawing shows the stage it finishes in")
        self.assertFalse(any(s.get("end") for s in steps[:-1]))
        self.assertEqual(plain.normal_flow(machine("x:y", ["a"], [], initial=["a"])), [])

    def labelled(self):
        m = self.build()
        words = {"done": "the working copy has been deleted", "stuck": "waiting on a reply that never comes",
                 "island": "kept apart from the rest", "mid": "halfway there"}
        for s in m["states"]:
            if s["id"] in words:
                s["label"] = words[s["id"]]
        return m, words

    def test_every_caption_names_a_stage_in_the_same_words_as_the_drawing(self):
        m, words = self.labelled()
        drawn = {s["name"] for s in render.viewer_data(m, Drawings().ctx(m))["states"]}
        self.assertTrue(set(words.values()) <= drawn, "the drawing uses the plain labels")
        end = plain.normal_flow(m)[-1]["caption"]
        self.assertEqual(end, "It finishes in “the working copy has been deleted”.")
        captions = [
            plain.walk_for_finding(self.finding("dead-end-state", "stuck", m), model(m), "It cannot move on.")[-1]["caption"],
            plain.walk_for_finding(self.finding("unreachable-state", "island", m), model(m), "Nothing leads here.")[0]["caption"],
        ]
        self.assertIn("“waiting on a reply that never comes”", captions[0])
        self.assertIn("“kept apart from the rest”", captions[1])
        # A move from a stage nothing reaches names that stage by its label too.
        m["transitions"].append({"id": "t9", "from": "island", "to": "done", "event": "z", "channel": "internal", "sources": ["code"]})
        cap = plain.walk_for_finding(self.finding("unhandled-failure", "t9", m), model(m), "Nothing handles it.")[0]["caption"]
        self.assertIn("“kept apart from the rest”", cap)
        for c in captions + [end, cap]:
            for code_name in ("island", "stuck", "“done”"):
                self.assertNotIn(code_name, c, "a stage named by its code name, not the words the drawing shows")

    def test_finding_sentences_name_stages_by_their_plain_labels(self):
        m, _ = self.labelled()
        f = self.finding("dead-end-state", "stuck", m)
        self.assertEqual(plain._values(f, model(m))["state"], "waiting on a reply that never comes")
        f = self.finding("unhandled-failure", "t2", m)
        v = plain._values(f, model(m))
        self.assertEqual((v["t_from"], v["t_to"]), ("halfway there", "waiting on a reply that never comes"))

    def test_a_stage_explains_how_you_get_there_and_what_happens_next(self):
        m = self.build()
        ex = plain.state_explain(m, "mid")
        self.assertIn("a step along the way", ex["what"])
        self.assertEqual(len(ex["before"]), 1)
        self.assertEqual(len(ex["next"]), 2)
        self.assertTrue(ex["before"][0].startswith("Path 1: From start"))
        self.assertIn("starts", plain.state_explain(m, "start")["what"])


class Geometry(unittest.TestCase):
    """The built-in drawing (shown with scripting off, and before the live viewer builds), checked by measuring it:
    nothing off the canvas, nothing touching anything it is not part of, every word whole and beside its own line."""

    def svgs(self):
        out = gold_out()
        try:
            self.assertEqual(run(out, "render"), 0)
            raw = next(out.glob("*.report.html")).read_text()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        return fallback_geometry.SVG_RE.findall(raw)

    def assertClean(self, svg):
        self.assertEqual(fallback_geometry.problems(svg), [])

    def test_the_fixture_drawings_pass_the_geometry_check(self):
        svgs = self.svgs()
        self.assertTrue(svgs)
        for svg in svgs:
            self.assertClean(svg)
            self.assertNotIn("…", "".join(re.findall(r"<text[^>]*>([^<]*)</text>", svg)), "a word cut short")

    def test_a_busy_synthetic_machine_is_clean_too(self):
        m = Drawings().plan_like()
        m["transitions"] += [{"id": f"s{i}", "from": "a", "to": "a", "event": f"s{i}"} for i in range(2)]
        m["transitions"] += [{"id": f"b{i}", "from": "shown", "to": "start", "event": f"b{i}"} for i in range(3)]
        svg = render.layout_svg(m, Drawings().ctx(m))
        self.assertClean(svg)

    def long_words(self):
        name = "a stage whose name is far too long to fit on a single line of any sensible box"
        states = ["start", "middle_stage", "end"]
        ts = [{"from": "start", "to": "middle_stage", "event": "go",
               "label": "the courier says the parcel has been handed over at the door and signed for by someone"},
              {"from": "middle_stage", "to": "middle_stage", "event": "again",
               "label": "the same step is tried once more after a short wait because the other side was busy"},
              {"from": "middle_stage", "to": "end", "event": "done", "label": "every part has been checked and nothing is left to do"},
              {"from": "end", "to": "start", "event": "reset", "label": "someone asks to start the whole thing again from the very top"}]
        m = machine("x:long", states, ts, initial=["start"])
        m["states"][1]["label"] = name
        return m, name

    def test_long_words_wrap_and_are_never_cut(self):
        m, name = self.long_words()
        svg = render.layout_svg(m, Drawings().ctx(m))
        self.assertClean(svg)
        texts = [html.unescape(t) for t in re.findall(r"<text[^>]*>([^<]*)</text>", svg)]
        self.assertFalse([t for t in texts if "…" in t], "nothing is cut short with an ellipsis")
        self.assertEqual(" ".join(t for t in texts if t in name), name, "the stage's whole name is in its box, over several lines")
        for label in [t["label"] for t in m["transitions"]]:
            self.assertIn(label, " ".join(texts), "every path's words are there in full")
        named = [t for t in texts if t in name]
        self.assertTrue(all(geom.text_w(t, render.NODE_FS) <= render.STAGE_WRAP[1] for t in named), "the name wraps at a sensible width")
        self.assertLessEqual(len(named), render.STAGE_LINES, "the name is on at most three lines")

    def test_a_word_narrower_than_the_widest_line_is_never_broken(self):
        words = ["unauthenticated_session", "Authentication", "reauthentication_pending", "x", "timeout", "configuration_snapshot_id"]
        names = [f"{a} {b}" for a in words for b in words] + words
        for name in names:
            lines = render._wrap_name(name)
            kept = set(name.split())
            for w in kept:
                if geom.text_w(w, render.NODE_FS) <= render.STAGE_WRAP[1]:
                    self.assertTrue(any(w in ln.split() for ln in lines), f"{w!r} was broken in {name!r}: {lines}")

    def test_no_code_path_cuts_a_label_short(self):
        src = (ROOT / "skill/statemap/scripts/smlib/render.py").read_text()
        drawing = src[src.index("# ---------- diagram ----------"):src.index("def term(")]
        self.assertNotIn("…", drawing.replace('"…"', ""), "the built-in drawing never cuts words with an ellipsis")
        self.assertNotIn("edge_short(t, m, min(", drawing)

    def test_problem_stages_low_and_info_stay_quiet_medium_and_worse_are_filled(self):
        sevs = ["low", "info", "medium", "high", "critical"]
        states = [f"s_{x}" for x in sevs] + ["s_none"]
        m = machine("x:sev", states, [{"from": a, "to": b, "event": "e"} for a, b in zip(states, states[1:])], initial=["s_low"])
        ctx = Drawings().ctx(m)
        for sev in sevs:
            ctx.state_flags[(m["id"], f"s_{sev}")] = sev
        svg = render.layout_svg(m, ctx)
        self.assertClean(svg)
        soft = ctx.style["state_kinds"]["normal"]
        for sev in sevs:
            node = re.search(rf'<g class="node sev-{sev}" data-state="s_{sev}">.*?</g>', svg).group(0)
            body = re.search(r"<rect [^>]*>", node).group(0)
            colour = ctx.sev_colour(sev)
            self.assertIn('class="sev-ring"', node, "a ring, not colour alone")
            self.assertRegex(node, rf'class="sev-ring"[^>]*stroke="{colour}"')
            self.assertIn(f"▲ {sev}</text>", node, "and the word")
            if sev in ("low", "info"):
                self.assertIn(f'fill="{soft["fill"]}"', body, f"a {sev} stage keeps the soft tint")
                self.assertIn(f'stroke="{colour}"', body, f"a {sev} stage's outline is the severity grey")
                self.assertNotIn('fill="#FFFFFF"', node)
            else:
                self.assertIn(f'fill="{colour}"', body, f"a {sev} stage is filled with its colour")
                self.assertIn(f'stroke="{colour}"', body, f"a {sev} stage's outline is its severity colour, never another")
                self.assertIn('fill="#FFFFFF"', node)

    def test_a_flagged_stage_of_another_kind_is_outlined_in_its_severity_not_its_kind_colour(self):
        m = machine("x:kinds", ["a", "b"], [{"from": "a", "to": "b", "event": "e"}], initial=["a"])
        m["states"][0]["kind"], m["states"][1]["kind"] = "initial", "error"
        ctx = Drawings().ctx(m)
        ctx.state_flags[(m["id"], "a")], ctx.state_flags[(m["id"], "b")] = "high", "medium"
        svg = render.layout_svg(m, ctx)
        for sid, sev in (("a", "high"), ("b", "medium")):
            body = re.search(rf'data-state="{sid}"><title>[^<]*</title>(<rect [^>]*>)', svg).group(1)
            self.assertIn(f'stroke="{ctx.sev_colour(sev)}"', body)

    def test_the_legend_explains_the_quiet_low_and_info_treatment(self):
        out = gold_out()
        try:
            self.assertEqual(run(out, "render"), 0)
            raw = next(out.glob("*.report.html")).read_text()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        legend = html.unescape(re.sub(r"<[^>]+>", "", re.search(r'<div class="lvl-f howto">.*?</div>', raw, re.S).group(0)))
        for words in ("A low or info problem stays quiet: the stage keeps its pale fill, with a grey outline and a grey outer ring",
                      "a low or info one leaves it pale, with a grey outline and outer ring",
                      "A medium, high or critical problem fills its stage in the severity colour"):
            self.assertTrue(words in legend, words)
        self.assertFalse("A thick coloured outline" in legend)

    def test_many_moves_between_two_stages_share_a_stem_and_do_not_stretch_the_box(self):
        moves = [{"id": f"m{i}", "from": "a", "to": "b", "event": f"e{i}"} for i in range(8)]
        moves += [{"id": f"c{i}", "from": "a", "to": "c", "event": f"c{i}"} for i in range(4)]
        m = machine("x:many", ["a", "b", "c"], moves, initial=["a"])
        svg = render.layout_svg(m, Drawings().ctx(m))
        self.assertClean(svg)
        for sid in ("a", "b", "c"):
            h = float(re.search(rf'data-state="{sid}"><title>[^<]*</title><rect [^>]*height="([\d.]+)"', svg).group(1))
            self.assertLessEqual(h, 48, f"stage {sid}'s box stays a normal height: its lines share stems, not a tall side")

    def test_the_text_estimate_is_at_least_as_wide_as_the_page_draws_it(self):
        # Widths measured in a browser with the page's own font (the system sans-serif), in px.
        for s, size, bold, real in (("command", 12, False, 55.7), ("JSON", 12, False, 32.3), ("20", 10, True, 13.5),
                                    ("WWW", 12, False, 34.9), ("88", 10, True, 14.2), ("88", 11, False, 14.2),
                                    ("mmm", 11, False, 29.0), ("it", 11, False, 6.8), ("first", 11, False, 20.8)):
            self.assertGreaterEqual(geom.text_w(s, size, bold), real, f"{s!r} at {size}px")
        self.assertGreater(geom.text_w("20", 10, True), geom.text_w("20", 10), "bold counts wider")


class Wording(unittest.TestCase):
    def test_headlines_are_plain_sentences_with_no_ids_and_no_unfilled_blanks(self):
        out = gold_out()
        try:
            data = json.loads(next(out.glob("*.statemap.json")).read_text())
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertTrue(data["findings"])
        for f in data["findings"]:
            p = plain.plain_finding(f, data)
            for key in ("what", "why", "impact", "todo"):
                self.assertNotIn("…", p[key], f"{f['check']}.{key} has an unfilled blank")
            self.assertNotRegex(p["what"], r"F-[0-9a-f]{10}")
            self.assertNotIn("`" + (f.get("machine") or "\0") + "`", p["what"], "the code name belongs in the technical line")
            self.assertTrue(p["what"][0].isupper() or p["what"][0] in "“\"`", p["what"])

    def test_every_template_fills_for_a_finding_with_the_documented_subject(self):
        samples = {"unresolved-ref": "a.py:call:b.c", "broken-link": "a.md:target", "undeclared-state-ref": "t1:ghost",
                   "privilege-escalation": "s:t1", "unguarded-boundary": "s:t1", "mission-capability": "capability:c1",
                   "mission-invariant": "invariant:i1", "ui-friction": "capability:c1", "promoted-opportunity": "O-1",
                   "cannot-finish": "a,b", "equivalent-states": "a,b", "duplicate-transition": "t1|t2",
                   "nondeterministic-transition": "t1|t2", "duplicate-machine": "m1|m2", "unguarded-shared-write": "file:x.json"}
        m = machine("x:go", ["a", "b"], [{"from": "a", "to": "b", "event": "e", "id": "t1"}, {"from": "a", "to": "a", "event": "e2", "id": "t2"}])
        mod = model(m, mission_status=[{"id": "c1", "text": "Pay for an order."}, {"id": "i1", "text": "No double charge."}],
                    opportunities=[{"id": "O-1", "title": "Faster start"}])
        for check, tpl in plain.FINDING_TEXT.items():
            f = {"id": "F-6666666666", "check": check, "subject": samples.get(check, "a"), "machine": "x:go",
                 "message": "Msg [x] thing", "severity": "low", "status": "confirmed", "category": "error"}
            p = plain.plain_finding(f, mod)
            for key in ("what", "why", "impact", "todo"):
                if "{res}" in tpl[key] or "{cap_text}" in tpl[key]:
                    pass
                self.assertNotIn("{", p[key], f"{check}.{key}")
        f = {"id": "F-7", "check": "mission-capability", "subject": "capability:c1", "machine": None, "message": "long message", "severity": "low",
             "status": "confirmed", "category": "mission"}
        self.assertIn("Pay for an order", plain.plain_finding(f, mod)["what"])
        f = {"id": "F-8", "check": "orphan-consume", "subject": "call:mission._x", "machine": "x:go", "message": "m", "severity": "low",
             "status": "candidate", "category": "missing-link"}
        self.assertIn("calling", plain.plain_finding(f, mod)["what"])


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


class Slugs(unittest.TestCase):
    def test_machine_ids_that_differ_only_by_an_underscore_get_different_anchors(self):
        self.assertNotEqual(render.slug("opportunities:_promoted"), render.slug("opportunities:promoted"))

    def test_the_script_copes_with_undeclared_stages_and_keeps_evidence_marked(self):
        js = render.JS
        self.assertIn("m.ex[t.f]?m.ex[t.f].title", js)
        self.assertIn("clearHL(true)", js)
        self.assertIn("!panel.contains(tg)", js)


class Labels(Drawings):
    def labelled(self):
        m = machine("x:build", [{"id": "need_lift", "kind": "initial", "label": "needs the bigger picture drawn"},
                                {"id": "drawn", "kind": "terminal"}],
                    [{"from": "need_lift", "to": "drawn", "event": "build", "label": "when the model has been rebuilt",
                      "guard": "model.fresh and n > 2", "guard_expr": [{"var": "model.fresh", "op": "==", "value": True}, {"var": "n", "op": ">", "value": 2}],
                      "evidence": [{"file": "a.py", "line": 7}]},
                     {"from": "drawn", "to": "need_lift", "event": "again", "evidence": [{"file": "a.py", "line": 9}]}],
                    initial=["need_lift"])
        return m

    def paths(self, m):
        return render.paths_list(m, self.ctx(m))

    def test_labels_make_the_sentence_and_the_code_name_stays_in_small_print(self):
        html_ = self.paths(self.labelled())
        self.assertIn("needs the bigger picture drawn", html_)
        self.assertIn("when the model has been rebuilt", html_)
        self.assertIn('class="muted code-names"', html_)
        self.assertIn("<code>need_lift</code>", html_)

    def test_names_made_from_code_are_marked_auto_worded_and_labelled_ones_are_not(self):
        m = self.labelled()
        m["states"][1]["label"] = "all drawn"
        first, second = self.paths(m).split('<li value="2"')
        self.assertNotIn("auto-worded", first)  # path 1: both stages and the move have written words
        self.assertIn("auto-worded", second)  # path 2: the move has none
        m["transitions"][1]["label"] = "if someone asks again"
        self.assertNotIn("auto-worded", self.paths(m))
        self.assertNotIn("auto-worded", render.wording_note(m, self.ctx(m)))
        self.assertIn("auto-worded", render.wording_note(self.labelled(), self.ctx(self.labelled())))

    def test_conditions_are_a_plain_list_from_guard_expr_else_the_guard_words(self):
        m = self.labelled()
        self.assertEqual(plain.condition_list(m["transitions"][0]), ["model fresh is true", "n is more than 2"])
        html_ = self.paths(m)
        self.assertIn("All of these must be true:", html_)
        self.assertEqual(plain.condition_list({"guard": "a == b", "event": "e"}), ["a is b"])
        # the label says what makes the move happen; it is never shown as the condition
        self.assertEqual(plain.condition_list({"guard": "a == b", "label": "after it is rebuilt", "event": "e"}), ["a is b"])
        self.assertEqual(plain.condition_list({"event": "e"}), [])
        single = dict(m["transitions"][0], guard_expr=[{"var": "kind", "op": "in", "value": ["x", "y"]}])
        self.assertEqual(plain.condition_list(single), ["kind is one of “x”, “y”"])

    def test_check_this_sits_beside_every_move_with_its_evidence_and_works_without_scripting(self):
        m = self.labelled()
        html_ = self.paths(m)
        self.assertEqual(html_.count('<details class="chk"'), len(m["transitions"]))
        self.assertIn('<a class="ev" href="file:///r/a.py:7">a.py:7</a>', html_)
        self.assertIn("<summary>Check this</summary>", html_)  # a plain details element: no script needed

    def test_the_tick_is_saved_only_in_this_browser(self):
        js = render.JS
        self.assertIn("localStorage", js)
        self.assertIn("Looks right", js)
        self.assertIn("Looks wrong", js)
        self.assertIn("stay in this browser only", js)
        for net in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "new Image"):
            self.assertNotIn(net, js)

    def test_a_label_a_reader_found_wrong_is_noted_against_the_machine_and_not_used_to_reject(self):
        m = self.labelled()
        ctx = self.ctx(m)
        ctx.model["label_notes"] = [{"target": "x:build#t", "note": "The label says rebuilt; the code only checks.", "file": "a.py"}]
        ctx.model["findings"] = [{"id": "F1", "status": "confirmed", "machine": "x:build",
                                  "verdict_label_notes": [{"target": "x:build@drawn", "note": "Drawn means saved, not shown."}]}]
        note = render.wording_note(m, ctx)
        self.assertIn("The label says rebuilt", note)
        self.assertIn("Drawn means saved", note)
        self.assertIn("may not match the code", note)

    def test_wildcards_and_the_generated_system_view_are_not_called_auto_worded(self):
        self.assertFalse(plain.state_auto("*"))
        m = self.labelled()
        m["states"][1]["label"] = "all drawn"
        m["transitions"][1].update(label="if asked again", **{"from": "*"})
        self.assertNotIn("auto-worded", self.paths(m))
        g = self.labelled()
        g["generated"] = True
        self.assertNotIn("auto-worded", self.paths(g))
        self.assertNotIn("auto-worded", render.wording_note(g, self.ctx(g)))
        html_ = render.paths_list(self.labelled(), self.ctx(self.labelled()))
        self.assertEqual(html_.count("Does path"), 0)  # the tick's legend names its path in the script, not the markup
        self.assertIn("' path '+pn", render.JS)
        self.assertIn("aria-label=\"Clear my tick for", render.JS)

    def test_the_check_this_link_colour_is_a_defined_theme_colour(self):
        self.assertIn("details.chk summary{cursor:pointer;min-height:24px;color:var(--focus)}", render.CSS)
        self.assertNotIn("var(--link", render.CSS)

    def test_an_old_fragment_without_labels_still_reads_as_words(self):
        m = machine("x:go", ["need_lift", "done"], [{"from": "need_lift", "to": "done", "event": "go"}], initial=["need_lift"])
        sts = {s["id"]: s for s in m["states"]}
        self.assertIn("need lift", plain.edge_sentence(m["transitions"][0], m, sts))
        self.assertTrue(plain.move_auto(m["transitions"][0]) and plain.state_auto(sts["need_lift"]))

    def test_the_label_fields_exist_in_the_schemas_and_reach_the_model(self):
        frag = json.loads((ROOT / "skill/statemap/schema/fragment.schema.json").read_text())
        self.assertIn("label", frag["$defs"]["transition"]["properties"])
        self.assertIn("label", frag["$defs"]["state"]["properties"])
        self.assertIn("label_notes", frag["properties"])
        self.assertIn("label_notes", json.loads((ROOT / "skill/statemap/schema/verdict.schema.json").read_text())["properties"])
        from smlib import model as model_mod
        f = {"schema": "statemap.fragment/1", "file": "a.py", "sha256": "0" * 64,
             "label_notes": [{"target": "a:m#t", "note": "n"}],
             "machines": [{"id": "a:m", "layer": "code", "kind": "function", "initial": ["s"],
                           "states": [{"id": "s", "kind": "initial", "label": "start here"}],
                           "transitions": [{"from": "s", "to": "s", "event": "go", "label": "when told", "source": "observed",
                                            "confidence": "high", "evidence": [{"file": "a.py", "line": 1}]}]}]}
        out = model_mod.stitch([f], [], {})
        self.assertEqual(out["machines"][0]["transitions"][0]["label"], "when told")
        self.assertEqual(out["machines"][0]["states"][0]["label"], "start here")
        self.assertEqual(out["label_notes"][0]["note"], "n")

    def test_briefs_and_the_guide_ask_for_labels_label_notes_and_or_splits(self):
        refs = ROOT / "skill/statemap/references"
        guide = (refs / "extraction-guide.md").read_text()
        self.assertIn("## Plain labels", guide)
        self.assertNotIn("Split an OR", guide)  # an OR stays inside one condition tree
        self.assertNotIn("Leave `guard_expr`", guide)  # the old rule: no tree for anything with OR or a call
        self.assertNotIn("AND of simple", guide)
        self.assertIn("`var2`", guide)  # one variable against another
        self.assertIn("A named constant", guide)  # a constant is written as a call
        self.assertIn('"int": true', guide)  # a count is a whole number
        self.assertIn("a condition tree", (ROOT / "skill/statemap/references/document-guide.md").read_text())
        for word in ('{"any"', '{"all"', '{"not"', '{"call"'):
            self.assertIn(word, guide)
        for name in ("extract.md", "extract-doc.md", "lift.md", "security.md", "audit.md"):
            text = (refs / "prompts" / name).read_text()
            self.assertIn("label", text, name)
            self.assertIn("guard_expr", text, name)
            self.assertNotIn("one move per alternative", text, name)
        for name in ("audit.md", "verify.md"):
            self.assertIn("label_notes", (refs / "prompts" / name).read_text(), name)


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

    def test_the_skill_says_how_to_show_the_report_without_naming_an_app(self):
        skill = (ROOT / "skill/statemap/SKILL.md").read_text()
        self.assertIn("Show the report; do not just name a file", skill)
        self.assertIn("inline summary", skill)
        self.assertIn("prefers-reduced-motion", skill)
        for app in ("Claude", "Chrome", "Safari", "VS Code"):
            self.assertNotIn(app, skill.split("Show the report;")[1].split("- `<name>.tasks.md`")[0])


if __name__ == "__main__":
    unittest.main()
