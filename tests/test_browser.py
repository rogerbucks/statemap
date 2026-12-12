"""The live drawings in a real browser: the rendered report is loaded in headless Chrome (when there is one) and every drawing is built.
The other tests lay the drawings out under node with a fake page; this one is what catches a drawing that throws on its first build,
a window error from the toolbar settling, the toolbar of one drawing driving another's flow, and what a keyboard or paper gets."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import ROOT, gold_out, run

NODE = shutil.which("node")
CANDIDATES = [os.environ.get("CHROME", ""), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome") or "", shutil.which("chromium") or "", shutil.which("chrome") or ""]
CHROME = next((c for c in CANDIDATES if c and Path(c).exists()), None)
DRIVER = ROOT / "tests" / "browser_check.js"


@unittest.skipUnless(NODE and CHROME, "needs node and a Chrome to drive")
class LiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = gold_out()
        assert run(out, "render") == 0
        report = next(out.glob("*.report.html"))
        done = subprocess.run([NODE, str(DRIVER), CHROME, str(report)], capture_output=True, text=True, timeout=240)
        assert done.returncode == 0, done.stderr
        cls.r = json.loads(done.stdout)

    def test_every_drawing_builds_on_the_first_try_and_the_page_throws_nothing(self):
        b = self.r["build"]
        self.assertGreater(b["hosts"], 0)
        self.assertEqual(b["failed"], 0, "a drawing that throws is left as its plain fallback")
        self.assertGreater(b["carded"], 0, "the finding cards' drawings carry their words")
        self.assertEqual(self.r["errors"], [])

    def test_turning_the_viewport_raises_no_window_error_and_the_words_are_sized_again(self):
        self.assertEqual(self.r["windowErrors"], [], "settling the toolbar inside the observer's callback is a window error")
        px = self.r["px"]
        self.assertTrue(px["laptop"] and px["phone"] and px["back"])
        self.assertEqual(px["laptop"], px["back"], "the same port, the same size of words")
        self.assertNotEqual(px["laptop"], px["phone"], "words sized again for the phone's port, not left from the laptop's")
        for size in px["laptop"] + px["phone"]:
            self.assertLessEqual(size, 14.55, "never larger on screen than the page's own text")

    def test_a_carded_machine_opens_nearly_as_large_as_the_same_drawing_without_its_frame(self):
        """The machine comes first. Measured in a real browser at a laptop, a small laptop, a tall window and a phone: a stage's name
        on screen is at least 85% of what the same drawing opens at with no frame round it (the drawing before the words moved in),
        and its words are either read as they open (11 to 14.5px) or folded to their headings, never in between."""
        sizes = self.r["sizes"]
        self.assertEqual(sorted(sizes), ["1024x768", "1280x800", "390x844", "800x1100"])
        for win, rows in sizes.items():
            self.assertGreater(len(rows), 10, f"the fixture's finding cards' drawings at {win}")
            readable = 0
            for r in rows:
                with self.subTest(f"{win} {r['id']}"):
                    self.assertIsNotNone(r["plain"], "the same drawing without its frame builds too")
                    self.assertGreaterEqual(r["label"], 0.85 * r["plain"], f"the machine opens at {r['label']}px, {r['plain']}px without the frame")
                    self.assertLessEqual(r["body"], 14.55)
                    if r["folded"]:
                        self.assertLess(r["body"], 8)
                        self.assertGreaterEqual(r["body"], 4.5, "folded headings are never sub-pixel: at least about 5px on screen")
                    else:
                        readable += 1
                        self.assertGreaterEqual(r["body"], 11 - 0.05, "words that are not folded are readable")
            if win in ("1280x800", "800x1100"):
                self.assertGreaterEqual(readable, len(rows) // 4, f"words are not folded away wherever they could be read, at {win}")

    def test_a_card_hidden_to_the_eye_stays_for_a_screen_reader_with_one_set_of_tab_stops(self):
        a = self.r["a11y"]
        self.assertNotEqual(a["h4Display"], "none")
        self.assertEqual(a["h4Position"], "absolute")
        self.assertNotEqual(a["dlDisplay"], "none")
        self.assertEqual(a["hiddenTabbable"], 0)
        self.assertEqual(a["frameFirst"], "smv-frame", "first in the order of the drawing")
        self.assertEqual(a["wordsAriaHidden"], a["words"], "the frame's words are said once, by the card's copy")

    def test_a_keyboard_reaching_a_folded_frame_unfolds_it_and_so_does_technical_detail(self):
        k = self.r["keys"]
        self.assertTrue(k["folded"])
        self.assertFalse(k["focus"]["small"], "focus on a link zooms to where the words read")
        self.assertGreater(k["focus"]["scale"], k["s1"])
        self.assertTrue(k["foldedAgain"])
        self.assertEqual(k["tech"]["expanded"], "true")
        self.assertFalse(k["tech"]["small"], "an unfolded Technical detail is readable, not folded")

    def test_a_step_note_in_a_framed_drawing_is_words_or_a_numbered_marker_that_opens_the_whole_note(self):
        n = self.r["notes"]
        self.assertGreater(n["steps"], 0)
        self.assertEqual(n["framed"], n["steps"], "every step was shown in a drawing with its words framed round it")
        self.assertEqual(n["ellipsis"], [], "nothing drawn is cut short")
        self.assertTrue(n["text"] or n["marker"], "the fixture has notes on lines")
        for t in n["text"]:
            self.assertLessEqual(len(t), 24)
        for mk, opened, keyed in zip(n["marker"], n["opened"], n["keyed"]):
            self.assertRegex(mk["label"], r"^N\d+$")
            self.assertEqual((mk["role"], mk["tab"]), ("button", "0"), "a marker is reachable by keyboard")
            self.assertIn("Press for how this step happens", mk["aria"])
            self.assertTrue(opened["shown"], "pressing a marker opens the step's account")
            self.assertIn("The note on its line", opened["text"])
            self.assertTrue(keyed["shown"], "and so does Enter on it")

    def test_a_toolbar_never_drives_another_drawings_flow(self):
        t = self.r["transport"]
        if t["articles"] < 2:
            self.skipTest("the fixture has fewer than two drawings with a flow")
        self.assertTrue(t["started"])
        self.assertTrue(t["afterB"].startswith("Pause"), "Play in drawing B starts B's own flow")
        self.assertTrue(t["afterA"].startswith("Play the flow"), "and drawing A's toolbar shows it idle again")
        self.assertTrue(t["flowBarInB"])
        self.assertFalse(t["flowBarInA"])

    def test_on_paper_the_drawing_is_the_machine_alone_and_the_card_says_the_rest(self):
        p = self.r["print"]
        self.assertEqual(p["frame"], "none")
        self.assertEqual(p["h4"], "static")
        self.assertTrue(p["viewBox"].startswith("0 0 "), "no frame's room round it")


if __name__ == "__main__":
    unittest.main()
