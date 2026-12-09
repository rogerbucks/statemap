"""The person-facing docs say it in plain words, once, with a picture; the glossary stays true to the code."""
from __future__ import annotations

import re
import unittest

from helpers import ROOT
from smlib.checks import GAP_MOVES, LIFECYCLE

SKILL = ROOT / "skill/statemap"
DOCS = {
    "README.md": ROOT / "README.md",
    "SKILL.md": SKILL / "SKILL.md",
    "layers.md": SKILL / "references/layers.md",
    "checks.md": SKILL / "references/checks.md",
}
GLOSSARY = SKILL / "references/glossary.md"
WANTED_TERMS = ("stage", "move", "machine", "fragment", "shard", "lift", "verdict", "finding", "gap")


def code_text() -> str:
    parts = [p.read_text() for p in (SKILL / "scripts/smlib").glob("*.py")] + [p.read_text() for p in (SKILL / "schema").glob("*.json")]
    return "\n".join(parts)


class InShort(unittest.TestCase):
    def test_every_person_facing_doc_opens_with_three_plain_sentences_and_links_the_glossary(self):
        for name, path in DOCS.items():
            text = path.read_text()
            m = re.search(r"> \*\*In short\*\*\n((?:>.*\n)+)", text)
            self.assertIsNotNone(m, f"{name} has no 'In short' box")
            body = m.group(1)
            self.assertEqual(len(re.findall(r"^> [123]\. ", body, re.M)), 3, f"{name}: the box holds three points")
            self.assertIn("glossary", body.lower(), f"{name}: the box links the glossary")
            self.assertIn("glossary.md", text, name)
            self.assertIn("## Exact rules", text, f"{name}: the exact rules sit below, under their own heading")
            self.assertLess(text.index("In short"), text.index("## Exact rules"), name)

    def test_the_in_short_boxes_use_no_code_names_in_backticks(self):
        for name, path in DOCS.items():
            box = re.search(r"> \*\*In short\*\*\n((?:>.*\n)+)", path.read_text()).group(1)
            self.assertNotIn("`", box, name)


class Diagrams(unittest.TestCase):
    def blocks(self, text):
        return re.findall(r"```mermaid\n(.*?)```", text, re.S)

    def test_flows_are_drawn_with_a_key_and_said_in_words(self):
        want = {"README.md": 2, "SKILL.md": 1, "layers.md": 1, "checks.md": 1}
        for name, path in DOCS.items():
            text = path.read_text()
            blocks = self.blocks(text)
            self.assertGreaterEqual(len(blocks), want[name], name)
            for b in blocks:
                self.assertTrue(b.lstrip().startswith("flowchart"), name)
                self.assertIn("subgraph Key", b, f"{name}: colour carries meaning, so the diagram has a key")
                self.assertEqual(len(re.findall(r"^\s*subgraph\b", b, re.M)), len(re.findall(r"^\s*end\s*$", b, re.M)), name)
                self.assertIn("classDef", b, name)
            self.assertIn("In words:", text, f"{name}: every diagram has its plain-words twin")

    def test_no_label_line_is_wider_than_the_boxes_draw_it(self):
        """GitHub's diagram font is wider than the layout measures, so a long line is clipped inside its box."""
        limit = 14  # GitHub clips a 16-character title in a bold box, so the limit is tighter than the text width suggests
        for name, path in DOCS.items():
            for b in self.blocks(path.read_text()):
                labels = re.findall(r'"([^"]*)"', b) + re.findall(r"\|([^|\"]+)\|", b)
                for label in labels:
                    for line in label.split("<br/>"):
                        self.assertLessEqual(len(line), limit, f"{name}: {line!r} is over {limit} characters; break it with <br/>")

    def test_the_finding_diagram_matches_the_lifecycle_in_the_code(self):
        text = DOCS["checks.md"].read_text()
        diagram = self.blocks(text)[0]
        for status in ("candidate", "rejected", "uncertain", "fixed", "resolved", "reopened", "needs_decision"):
            self.assertIn(status, diagram)
        for old, news in (("fixed", {"resolved", "reopened"}), ("reopened", {"fixed"})):
            self.assertTrue(news <= set(LIFECYCLE[old]["moves"]), (old, news))

    def test_the_diagram_colours_are_not_the_only_signal(self):
        for name, path in DOCS.items():
            for b in self.blocks(path.read_text()):
                if "classDef good" in b:
                    for word in ("Solved", "Ruled out", "Confirmed", "Unsure"):
                        self.assertIn(word, b, f"{name}: a status is named in words, not only coloured")


class Glossary(unittest.TestCase):
    text = GLOSSARY.read_text()

    def test_every_term_is_defined_once_with_a_code_word_that_exists(self):
        terms = re.findall(r"^- \*\*(.+?)\*\* \(code word: `(.+?)`\): (.+)", self.text, re.M)
        self.assertGreaterEqual(len(terms), 20)
        names = [t[0].lower() for t in terms]
        self.assertEqual(len(names), len(set(names)), "a term is explained once")
        source = code_text()
        for name, word, meaning in terms:
            self.assertIn(word, source, f"{name}: code word {word!r} is not in the code or schema")
            self.assertGreater(len(meaning.split()), 4, name)
        for want in WANTED_TERMS:
            self.assertIn(want, names, want)

    def test_every_finding_and_gap_status_is_in_the_glossary(self):
        for status in list(LIFECYCLE) + list(GAP_MOVES):
            self.assertIn(f"`{status}`", self.text, status)

    def test_every_doc_links_it_and_it_links_back(self):
        for name, path in DOCS.items():
            self.assertIn("glossary.md", path.read_text(), name)
        for back in ("README.md", "SKILL.md", "layers.md", "checks.md"):
            self.assertIn(back, self.text, back)
        for rel in ("references/model-routing.md", "references/prompts/extract.md", "references/prompts/verify.md",
                    "schema/fragment.schema.json", "schema/verdict.schema.json"):
            self.assertIn("glossary", (SKILL / rel).read_text(), rel)
        for link in re.findall(r"\]\(([^)#]+\.md)\)", self.text):
            self.assertTrue((GLOSSARY.parent / link).resolve().exists(), link)

    def test_it_names_nothing_private(self):
        for path in list(DOCS.values()) + [GLOSSARY]:
            low = path.read_text().lower()
            for word in ("roger", "arbux", "mac14", "obsidian", "vault"):
                self.assertNotIn(word, low, f"{path.name} mentions {word}")


if __name__ == "__main__":
    unittest.main()
