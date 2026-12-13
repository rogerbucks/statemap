"""Fixes for code-scanning alerts: owner-only files in OUT, and the SVG control-character filter.

Files statemap creates in OUT are owner-only from the moment they exist.

Review records can describe where a project keeps its secrets, so the lock file and the empty name a snapshot
claims before it is written are created 0o600, like the records `write_json` writes.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import gold_out
from smlib import delta, util


class OwnerOnly(unittest.TestCase):
    def setUp(self):
        self.old_mask = os.umask(0o022)
        self.addCleanup(os.umask, self.old_mask)

    def test_the_lock_file_is_owner_only(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-mode-"))
        self.addCleanup(shutil.rmtree, out, True)
        with util.out_lock(out, wait=1):
            self.assertEqual((out / util.LOCK_NAME).stat().st_mode & 0o777, 0o600)

    def test_a_snapshot_is_owner_only_from_its_claim_to_its_write(self):
        out = gold_out()
        self.addCleanup(shutil.rmtree, out, True)
        cfg = util.load_config(out)
        model = util.read_json(out / "shop.statemap.json")
        seen = []
        real = delta.write_json

        def spy(path, data):
            seen.append(path.stat().st_mode & 0o777)  # the claimed, still empty file
            return real(path, data)

        with mock.patch("smlib.delta.write_json", side_effect=spy):
            path = delta.save_snapshot(model, out, cfg)
        self.assertEqual(seen, [0o600])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class XmlClean(unittest.TestCase):
    """`xml_clean` drops exactly the characters XML 1.0 forbids (a regex range here once tripped a scanner)."""

    def test_it_drops_the_forbidden_characters_and_keeps_the_rest(self):
        from smlib.render import xml_clean
        forbidden = [c for c in map(chr, range(0x20)) if c not in "\t\n\r"] + ["￾", "￿"]
        self.assertEqual(xml_clean("a" + "".join(forbidden) + "b"), "ab")
        kept = "\t\n\r !~\u007fé�\U0001f600"
        self.assertEqual(xml_clean(kept), kept)


if __name__ == "__main__":
    unittest.main()
