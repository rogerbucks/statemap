"""The finding lifecycle tables in the docs must say what LIFECYCLE in checks.py says."""

import re
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts smlib on the path)
from smlib.checks import LIFECYCLE

SKILL = Path(__file__).resolve().parent.parent / "skill" / "statemap"
DOCS = [SKILL / "SKILL.md", SKILL / "references" / "checks.md"]


def parse_table(path):
    """{status: set of statuses named in its 'Moves to' cell, up to the first sentence break}."""
    text = path.read_text()
    start = text.index("| Status | Meaning")
    rows = {}
    for line in text[start:].splitlines()[2:]:
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        status = cells[0].strip("`")
        moves = re.split(r"\.\s", cells[2])[0]
        rows[status] = {m for m in re.findall(r"`([a-z_]+)`", moves) if m in LIFECYCLE}
    return rows


class LifecycleDocs(unittest.TestCase):
    def test_every_doc_table_matches_the_code(self):
        expected = {s: set(row["moves"]) - {s} for s, row in LIFECYCLE.items()}
        for doc in DOCS:
            with self.subTest(doc=doc.name):
                self.assertEqual(parse_table(doc), expected)


if __name__ == "__main__":
    unittest.main()
