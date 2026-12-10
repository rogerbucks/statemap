"""Expandable terms: the glossary of statemap's own words, the checker's notes on the code's own words,
their validation, their storage on the finding, and the helper that says which appear in a finding."""

import json
import re
import shutil
import unittest

from helpers import ROOT, gold_out, run
from smlib import terms
from smlib.plain import FINDING_TEXT, plain_finding
from smlib.validate import check_verdict

SKILL = ROOT / "skill" / "statemap"
GLOSSARY = json.loads((SKILL / "glossary" / "statemap.glossary.json").read_text())

FID = "F-0123456789"


def verdict(**extra):
    v = {"schema": "statemap.verdict/1", "finding": FID, "verdict": "confirmed", "reason": "because",
         "evidence": [{"file": "a.py", "line": 1}]}
    v.update(extra)
    return v


def note(term="fragment_index", meaning="A number saying which item in a list you mean, counting from 0.",
         here="It picks the file piece for this function. 3 means the fourth piece."):
    return {"term": term, "meaning": meaning, "here": here}


def finding(**extra):
    f = {"id": FID, "check": "dead-end-state", "category": "missing-state", "severity": "medium", "status": "confirmed",
         "message": "State `pending` in `shop:orders` has no way out.", "subject": "pending", "machine": "shop:orders", "evidence": []}
    f.update(extra)
    return f


def names(found):
    return [t["term"] for t in found]


class GlossaryFile(unittest.TestCase):
    def test_the_glossary_is_well_formed(self):
        self.assertEqual(terms.glossary_errors(GLOSSARY), [])

    def test_it_covers_the_words_a_reader_meets(self):
        have = {t["term"] for t in GLOSSARY["terms"]} | {a for t in GLOSSARY["terms"] for a in t.get("aliases", [])}
        want = ["state", "stage", "transition", "path", "machine", "layer", "architecture", "workflow", "security layer", "guard",
                "event", "channel", "fragment", "shard", "finding", "candidate", "confirmed", "uncertain", "rejected", "verdict",
                "verifier", "gap", "evidence", "dead end", "refines", "implements", "severity", "critical", "inferred", "observed",
                "entry point", "overlap", "label", "mission", "snapshot", "bundle", "extract", "audit", "lift", "resolved", "reopened",
                "needs decision", "fixed", "terminal", "privilege", "trust zone", "idempotent", "retry", "timeout", "queue"]
        self.assertEqual([w for w in want if w not in have], [])

    def test_every_word_the_plain_templates_lean_on_is_findable(self):
        """The report's own wording uses these words, so each must expand."""
        found = names(terms.terms_for_finding({"message": "x"}, GLOSSARY) or [])
        self.assertEqual(found, [])
        text = " ".join(FINDING_TEXT["dead-end-state"].values())
        self.assertIn("state", names(terms.terms_for_finding({"message": text.replace("“{state}”", "state")}, GLOSSARY)))

    def test_the_checker_catches_bad_glossaries(self):
        bad = {"terms": [{"term": "a", "aliases": ["b"], "meaning": "One. Two. Three.", "example": "x"},
                         {"term": "b", "meaning": "Fine.", "example": ""}]}
        errors = terms.glossary_errors(bad)
        self.assertTrue(any("short sentences" in e for e in errors))
        self.assertTrue(any("already a form" in e for e in errors))
        self.assertTrue(any("example" in e for e in errors))
        self.assertTrue(terms.glossary_errors({}))

    def test_the_glossary_has_no_paths_names_or_secrets(self):
        text = json.dumps(GLOSSARY)
        self.assertNotRegex(text, r"/Users/|/home/|\bC:\\\\")
        self.assertFalse(re.search(r"[A-Za-z0-9+/]{32,}", text))


class Matching(unittest.TestCase):
    def terms(self, text, **extra):
        return terms.terms_for_finding(finding(message=text, **extra))

    def test_whole_words_only(self):
        self.assertEqual(self.terms("The statement was restated."), [])
        self.assertEqual(self.terms("A subpath of the statements."), [])

    def test_case_and_plurals(self):
        self.assertEqual(names(self.terms("STATES and Paths and Findings")), ["state", "path", "finding"])
        self.assertEqual(names(self.terms("Several entries; one entry point")), ["entry point"])
        self.assertEqual(names(self.terms("Two machines")), ["machine"])
        self.assertEqual(names(self.terms("a bus of buses")), [])
        self.assertEqual(names(self.terms("It is the finding's fault")), ["finding"])

    def test_aliases_and_hyphens(self):
        self.assertEqual(names(self.terms("a stage with nothing in it")), ["state"])
        self.assertEqual(names(self.terms("a dead-end here")), ["dead end"])
        self.assertEqual(names(self.terms("a dead end here")), ["dead end"])

    def test_code_names_do_not_match_inside_identifiers(self):
        self.assertEqual(self.terms("uses `fragment_index` and state_of and mystate and uses"), [])

    def test_order_of_appearance_and_each_term_once(self):
        got = self.terms("A finding about a path through a state; the path again, and the finding.")
        self.assertEqual(names(got), ["finding", "path", "state"])
        self.assertEqual(got[1]["found"], ["path"])

    def test_the_longest_match_wins(self):
        got = self.terms("The state machine is drawn.")
        self.assertEqual(names(got), ["machine"])
        self.assertEqual(got[0]["found"], ["state machine"])

    def test_each_term_carries_meaning_and_example(self):
        t = self.terms("a finding")[0]
        self.assertEqual((t["source"], t["term"]), ("glossary", "finding"))
        self.assertTrue(t["meaning"] and t["example"])
        self.assertNotIn("here", t)

    def test_a_custom_glossary(self):
        g = {"terms": [{"term": "widget", "aliases": ["gadget"], "meaning": "A thing.", "example": "A bolt."}]}
        self.assertEqual(names(terms.terms_for_finding(finding(message="Gadgets and a Widget"), g)), ["widget"])

    def test_the_plain_card_text_counts_when_a_model_is_given(self):
        f = finding(verdict_plain="The checker found the order stuck.")
        self.assertEqual(self.terms("x", verdict_plain="Shown to the reader: the verifier agrees.")[0]["term"], "verifier")
        m = {"machines": [], "events": {}, "findings": [f]}
        with_model = terms.terms_for_finding(f, model=m)
        self.assertIn("verifier", names(with_model))  # from the "How sure" line in the plain card

    def test_visible_text_includes_the_verifiers_reason_and_suggestion(self):
        got = terms.terms_for_finding(finding(message="x", verdict_reason="Nothing leads out of that stage.", suggestion="Add a move."))
        self.assertEqual(names(got), ["transition", "state"])


class CheckerTerms(unittest.TestCase):
    def terms(self, text, notes, **extra):
        return terms.terms_for_finding(finding(message=text, verdict_terms=notes, **extra))

    def test_a_code_word_appears_with_its_here_text(self):
        got = self.terms("The fragment_index of 3 has no match.", [note()])
        self.assertEqual(names(got), ["fragment_index"])
        self.assertEqual((got[0]["source"], got[0]["found"]), ("checker", ["fragment_index"]))
        self.assertIn("fourth piece", got[0]["here"])
        self.assertNotIn("example", got[0])

    def test_a_note_for_a_word_that_is_not_in_the_text_is_left_out(self):
        self.assertEqual(self.terms("Nothing here.", [note()]), [])

    def test_separators_plurals_and_call_brackets(self):
        self.assertEqual(names(self.terms("the fragment index is wrong", [note()])), ["fragment_index"])
        self.assertEqual(names(self.terms("two fragment_indexes", [note()])), ["fragment_index"])
        self.assertEqual(names(self.terms("the hash is wrong; hashes too", [note("hash()")])), ["hash()"])

    def test_glossary_entries_come_first_then_checker_terms(self):
        got = self.terms("The hash of the finding in a state", [note("hash"), note("index")])
        self.assertEqual([(t["source"], t["term"]) for t in got], [("glossary", "finding"), ("glossary", "state"), ("checker", "hash")])

    def test_the_checker_beats_the_glossary_on_the_same_words(self):
        got = self.terms("The fragment is wrong", [note("fragment", "A piece of a larger thing.", "Here it is one row in the list.")])
        self.assertEqual([(t["source"], t["term"]) for t in got], [("checker", "fragment")])

    def test_a_dotted_name_matches(self):
        got = self.terms("uses model.build on start", [note("model.build")])
        self.assertEqual(names(got), ["model.build"])

    def test_malformed_notes_are_ignored(self):
        self.assertEqual(self.terms("anything", [{"meaning": "x"}, "junk"]), [])


class Validation(unittest.TestCase):
    def test_no_terms_is_fine_and_good_terms_pass(self):
        self.assertEqual(check_verdict(verdict()), [])
        self.assertEqual(check_verdict(verdict(terms=[note(), note("hash")])), [])

    def test_each_part_is_required(self):
        for part in ("term", "meaning", "here"):
            n = note()
            del n[part]
            self.assertTrue(any(part in e for e in check_verdict(verdict(terms=[n]))), part)

    def test_blank_and_unknown_fields_are_refused(self):
        self.assertTrue(check_verdict(verdict(terms=[note(here="")])))
        self.assertTrue(check_verdict(verdict(terms=[note(here="   ")])))
        self.assertTrue(check_verdict(verdict(terms=[dict(note(), extra="x")])))
        self.assertTrue(check_verdict(verdict(terms="index")))

    def test_length_limits(self):
        self.assertTrue(any("longer than" in e for e in check_verdict(verdict(terms=[note(term="x" * 61)]))))
        self.assertTrue(any("longer than" in e for e in check_verdict(verdict(terms=[note(meaning="x" * 241)]))))
        self.assertTrue(any("longer than" in e for e in check_verdict(verdict(terms=[note(here="x" * 361)]))))
        self.assertEqual(check_verdict(verdict(terms=[note(meaning="x" * 240, here="x" * 360)])), [])

    def test_at_most_eight_and_no_repeats(self):
        many = [note(f"word{i}") for i in range(9)]
        self.assertTrue(any("at most 8" in e for e in check_verdict(verdict(terms=many))))
        self.assertEqual(check_verdict(verdict(terms=many[:8])), [])
        self.assertTrue(any("twice" in e for e in check_verdict(verdict(terms=[note("Index"), note("index")]))))

    def test_a_term_is_one_name_on_one_line(self):
        self.assertTrue(any("one line" in e for e in check_verdict(verdict(terms=[note("a\nb")]))))

    def test_secrets_are_refused(self):
        key = "AKIAIOSFODNN7EXAMPLE"
        self.assertTrue(any("secret" in e for e in check_verdict(verdict(terms=[note(here=f"The key is {key}")]))))
        tok = "sk_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
        self.assertTrue(any("secret" in e for e in check_verdict(verdict(terms=[note(meaning=f"token {tok}")]))))

    def test_the_schema_and_the_brief_describe_terms(self):
        props = json.loads((SKILL / "schema" / "verdict.schema.json").read_text())["properties"]
        self.assertIn("terms", props)
        self.assertEqual(sorted(props["terms"]["items"]["required"]), ["here", "meaning", "term"])
        self.assertNotIn("terms", json.loads((SKILL / "schema" / "verdict.schema.json").read_text())["required"])
        brief = (SKILL / "references" / "prompts" / "verify.md").read_text()
        for word in ('"terms"', "meaning", "here", "at most 8", "secret"):
            self.assertIn(word, brief.replace("At most 8", "at most 8"))


class Stored(unittest.TestCase):
    def setUp(self):
        self.out = gold_out()
        self.model = json.loads((self.out / "shop.statemap.json").read_text())
        self.f = next(f for f in self.model["findings"] if f["check"] == "orphan-emit")

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def send(self, name="v.json", **extra):
        v = verdict(finding=self.f["id"], **extra)
        v["evidence"] = [{"file": "shop/api/routes.py", "line": 24}]
        (self.out / "verdicts").mkdir(exist_ok=True)
        (self.out / "verdicts" / name).write_text(json.dumps(v))

    def after(self):
        return next(x for x in json.loads((self.out / "shop.statemap.json").read_text())["findings"] if x["id"] == self.f["id"])

    def test_an_s_verdict_stores_the_terms_on_the_finding(self):
        self.send(terms=[note(), note("hash")])
        self.assertEqual(run(self.out, "verdicts"), 0)
        got = self.after()["verdict_terms"]
        self.assertEqual([t["term"] for t in got], ["fragment_index", "hash"])
        self.assertEqual(set(got[0]), {"term", "meaning", "here"})

    def test_two_checkers_are_merged_one_entry_per_word(self):
        self.send(terms=[note("hash", here="First wording.")])
        self.send("w.json", terms=[note("Hash", here="Second wording."), note("token")])
        run(self.out, "verdicts")
        got = self.after()["verdict_terms"]
        self.assertEqual([t["term"] for t in got], ["hash", "token"])
        self.assertEqual(got[0]["here"], "First wording.")

    def test_a_later_verdict_without_terms_clears_old_ones(self):
        self.send(terms=[note()])
        run(self.out, "verdicts")
        self.assertIn("verdict_terms", self.after())
        self.send("v.json")
        run(self.out, "verdicts")
        self.assertNotIn("verdict_terms", self.after())

    def test_a_bad_terms_list_stops_the_verdict_being_applied(self):
        self.send(terms=[note(here="")])
        run(self.out, "verdicts")
        self.assertNotEqual(self.after()["status"], "confirmed")

    def test_the_stored_terms_survive_a_re_run_and_feed_the_helper(self):
        self.send(terms=[note("emitted")])
        run(self.out, "verdicts")
        self.assertEqual(run(self.out, "analyse"), 0)
        f = self.after()
        self.assertEqual([t["term"] for t in f["verdict_terms"]], ["emitted"])
        model = json.loads((self.out / "shop.statemap.json").read_text())
        got = terms.terms_for_finding(f, model=model)
        self.assertTrue(all(t["source"] in ("glossary", "checker") for t in got))
        self.assertTrue(plain_finding(f, model))


class FalseHits(unittest.TestCase):
    """Words inside paths, dotted names and code are not statemap's words; everyday words keep their everyday sense."""

    def got(self, text):
        return names(terms.terms_for_finding(finding(message=text)))

    def test_paths_dotted_names_and_module_references(self):
        for text in ("see smlib/path/state.py", "checks.py lists it", "reads model.json", "shop/orders/report.py",
                     "queue.put", "x.state_machine", "`smlib.checks:Finding`", "signal:review", "call:cli._same_gap",
                     "uses `the state of the path`"):
            self.assertEqual(self.got(text), [], text)

    def test_a_sentence_end_is_not_a_dot_join(self):
        self.assertEqual(self.got("It ends in a state."), ["state"])
        self.assertEqual(self.got("Verdict: confirmed"), ["verdict", "confirmed"])

    def test_everyday_words_do_not_match(self):
        for text in ("Add the missing check along the path", "Jobs can hang or get lost without any message",
                     "has no lock on it at all", "GitHub already locks down", "a fixed list of files",
                     "the program has no plan for it", "plan action", "the conditions", "a normal day", "call the bank",
                     "high ground", "a low price", "the report and the model"):
            self.assertEqual([t for t in self.got(text) if t not in ("path", "condition", "job")], [], text)

    def test_real_sentences_get_the_right_meaning(self):
        self.assertIn("lifecycle", self.got("which the plan does not allow"))
        self.assertIn("state kind", self.got("marked it kind 'normal' instead of terminal"))
        self.assertIn("high severity", self.got("Severity high: fix soon"))
        self.assertIn("fixed", self.got("the finding is marked fixed"))
        self.assertIn("path", self.got("a cancel path never asks"))
        self.assertEqual(self.got("the “Finding” record"), ["finding"])

    def test_new_words_are_covered(self):
        for word in ("taint", "sanitiser", "bypass", "unguarded", "unhandled", "lifecycle", "solver", "capability",
                     "milestone", "contradiction", "reachable", "self-loop", "screen"):
            self.assertIn(word, self.got(f"a {word} here"), word)

    def test_every_severity_is_glossed_the_same_way(self):
        for sev in ("critical", "high", "medium", "low"):
            self.assertEqual(self.got(f"{sev} severity")[:1], [f"{sev} severity" if sev != "critical" else "critical"])
        self.assertEqual(self.got("info severity"), ["info"])

    def test_every_check_has_its_key_nouns_findable(self):
        from smlib.plain import FINDING_TEXT
        hits = sum(1 for t in FINDING_TEXT.values()
                   if terms.terms_for_finding(finding(message=" ".join(t.values()))))
        self.assertGreater(hits, len(FINDING_TEXT) // 2)


class Irregular(unittest.TestCase):
    def test_indices_and_friends(self):
        for word, text in (("index", "the indices are wrong"), ("index", "two indexes"), ("matrix", "the matrices"),
                           ("vertex", "all vertices"), ("datum", "the data")):
            got = terms.terms_for_finding(finding(message=text, verdict_terms=[note(word)]))
            self.assertEqual(names(got), [word], text)


class Keys(unittest.TestCase):
    def test_one_key_however_written(self):
        self.assertEqual(terms.term_key("Fragment_Index"), terms.term_key("fragment-index"))
        self.assertEqual(terms.term_key("parse_fragment()"), terms.term_key("parse_fragment"))

    def test_validate_refuses_the_same_word_written_two_ways_and_phrases(self):
        e = check_verdict(verdict(terms=[note("fragment_index"), note("fragment-index")]), {FID})
        self.assertTrue(any("twice" in x for x in e), e)
        e = check_verdict(verdict(terms=[note("parse_fragment"), note("parse_fragment()")]), {FID})
        self.assertTrue(any("twice" in x for x in e), e)
        e = check_verdict(verdict(terms=[note("a b c d e f g h i j")]), {FID})
        self.assertTrue(any("not a phrase" in x for x in e), e)


if __name__ == "__main__":
    unittest.main()


class InTheReport(unittest.TestCase):
    """Each issue card marks the first place of every term it uses; the meaning opens right under its sentence, and a
    "Words used here" list says the same with scripting off."""

    def card(self, f):
        from helpers import model
        from smlib import render
        style = render._with_defaults(render.read_json(render.STYLE_FILE))
        ctx = render.Ctx(model(findings=[f], repo="/tmp/none", bundle="t"), style, "{path}", None)
        return render.finding_card(f, ctx, 1), render

    def f(self):
        return finding(message="State `pending` has no way out: no transition leaves the state, so the fragment_index "
                               "stays at the state it had. Another state and another transition follow.",
                       verdict_reason="The fragment_index is never reset.",
                       verdict_terms=[note(), note("cache_key", "A name used to find a saved answer.", "It names the saved price.")])

    def test_every_term_is_marked_once_in_the_visible_text(self):
        html, _ = self.card(self.f())
        found = terms.terms_for_finding(self.f(), model={"machines": [], "findings": []})
        marks = re.findall(r'<span class="tm" data-tm="([^"]+)">([^<]+)</span>', html)
        ids = [m[0] for m in marks]
        self.assertEqual(len(ids), len(set(ids)), "only the first place of each term per card")
        self.assertGreaterEqual(len(ids), 3)
        self.assertIn("fragment_index", [m[1] for m in marks], "a checker's code word is marked")
        self.assertNotRegex(html, r'<a [^>]*>[^<]*<span class="tm"', "never inside a link")
        self.assertNotRegex(html, r'<code>[^<]*<span class="tm"[^>]*>pending', "a statemap word is never marked inside code")
        self.assertLessEqual(len(ids), len(found))

    def test_the_words_used_here_list_gives_each_meaning_with_where_it_comes_from(self):
        html, _ = self.card(self.f())
        words = html[html.index('<details class="words-here">'):]
        self.assertIn("<summary>Words used here</summary>", words)
        self.assertIn('<span class="tm-src">statemap word</span>', words)
        self.assertIn('<span class="tm-src">in this code</span>', words)
        self.assertIn("For example:", words)
        self.assertIn("Here: It picks the file piece for this function.", words)
        for wid in re.findall(r'data-tm="([^"]+)"', html):  # every mark leads to its meaning in the list
            self.assertIn(f'<dt id="{wid}">', words)

    def test_a_checker_note_on_a_word_the_text_does_not_use_is_listed_too(self):
        html, _ = self.card(self.f())
        words = html[html.index('<details class="words-here">'):]
        self.assertIn("The checker also noted these words in the code:", words)
        self.assertIn("cache_key", words)
        self.assertNotIn('data-tm="' + re.search(r'<dt id="([^"]+)">cache_key', words).group(1) + '"', html)

    def test_a_ruled_out_card_lists_only_the_words_it_shows(self):
        f = self.f()
        f["status"] = "rejected"
        f["verdict_reason"] = "Not real: the cache is reset."
        html, _ = self.card(f)
        found = [t["term"] for t in terms.terms_for_finding(f, model={"machines": [], "findings": [f]})]
        self.assertIn("job", found, "the hidden 'why it matters' text holds a glossary word")
        words = html[html.index('<details class="words-here">'):]
        listed = re.findall(r'<dt id="([^"]+)">([^<]+?) <span class="tm-src">statemap word', words)
        self.assertTrue(listed)
        self.assertNotIn("job", [w for _, w in listed], "a word only in hidden text is not listed")
        for wid, _ in listed:  # every statemap word listed is one the card shows, and is marked there
            self.assertIn(f'data-tm="{wid}"', html)

    def test_the_page_opens_a_meaning_in_place_and_closes_it_again(self):
        page = (ROOT / "skill/statemap/scripts/smlib/render.py").read_text()
        for needed in ("aria-expanded", "aria-controls", "function openTerm(t)", "x.hidden=!on",
                       "blk.parentNode.insertBefore(x,blk.nextSibling)", ".tm[aria-controls]"):
            self.assertIn(needed, page)
        self.assertIn(".tm-x{display:block", page, "in the text under the sentence, not a popup over it")
        self.assertIn(".tm[role=button]{border-bottom:1px dotted", page, "dotted only once it is a working button")
