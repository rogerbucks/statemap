"""The views sidecar (M2 of docs/plans/results-mcp.md): written by render, safe at write time, read by the results server."""

import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_mcp import FAKE_KEY, FAKE_REPO, Dirs, doc, finding, quiet

from helpers import gold_out, run
from smlib import __version__, mcp_bundle, render, util, views
from smlib.mcp_bundle import VIEW_REASONS, WITHHELD, BundleStore, strip_links

HOME = os.path.expanduser("~")
CUSTOM_TEMPLATE = "vscode://file/{abs}:{line}"
ABS_PATH = re.compile(r"(?<![\w.])/(?:Users|home|private|var|tmp|root|Volumes)/")
_S = {}


def setUpModule():
    out = gold_out()
    _S["out"] = out
    _S["repo"] = json.loads((out / "config.json").read_text(encoding="utf-8"))["repo"]
    assert run(out, "render") == 0
    _S["source"] = (out / "shop.statemap.json").read_text(encoding="utf-8")
    _S["report"] = (out / "shop.report.html").read_text(encoding="utf-8")
    _S["default"] = (out / "shop.views.json").read_text(encoding="utf-8")
    assert run(out, "render", "--link-template", CUSTOM_TEMPLATE) == 0
    _S["custom"] = (out / "shop.views.json").read_text(encoding="utf-8")
    assert run(out, "render") == 0  # leave the default template in the folder


def tearDownModule():
    shutil.rmtree(_S["out"], ignore_errors=True)


def walk(node, path=()):
    """Every (path, value) of a JSON tree."""
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, path + (i,))


def sidecar(text=None):
    return json.loads(text or _S["default"])


def drawn_and_not(side):
    drawn = next(i for i, e in side["findings"].items() if e["parts"])
    plain_one = next(i for i, e in side["findings"].items() if not e["parts"])
    return drawn, plain_one


def shop_ctx(model):
    return render.Ctx(model, render._with_defaults(util.read_json(util.STYLE_FILE)), "", None)


class TestWrite(unittest.TestCase):
    def test_shape_and_source_match(self):
        side = sidecar()
        self.assertEqual(side["schema"], "statemap.views/1")
        self.assertEqual(side["source_sha256"], hashlib.sha256(_S["source"].encode("utf-8")).hexdigest())
        self.assertEqual(side["generator_version"], __version__)
        self.assertEqual((side["bundle"], side["bundle_role"]), ("shop", "views"))
        ids = {f["id"] for f in json.loads(_S["source"])["findings"]}
        self.assertEqual(set(side["findings"]), ids)
        for e in side["findings"].values():
            self.assertIsInstance(e["text"], str)
            self.assertTrue(e["text"])
            for ev in e["evidence"]:
                self.assertEqual(set(ev), {"file", "line"})
            for p in e["parts"]:
                self.assertEqual(set(p), {"machine", "data", "notes", "terms"})
                self.assertTrue(p["data"]["states"])
            if not e["parts"]:
                self.assertTrue(e["reason"])  # a finding with no drawing says why

    def test_the_first_part_carries_the_card_and_its_terms(self):
        side = sidecar()
        drawn, _ = drawn_and_not(side)
        part = side["findings"][drawn]["parts"][0]
        card = part["data"]["card"]
        self.assertEqual(card["tech"]["id"], drawn)
        self.assertEqual(part["terms"], card["terms"])
        for e in side["findings"].values():
            for later in e["parts"][1:]:
                self.assertNotIn("card", later["data"])

    def test_bundle_table_lists_the_views_file(self):
        self.assertIn("<td>views</td><td><code>shop.views.json</code></td>", _S["report"])
        self.assertEqual(util.bundle_paths(Path("/x"), "n")["views"], Path("/x/n.views.json"))

    def test_the_drawings_are_the_reports_drawings(self):
        """The sidecar and the HTML path share one function: each part's drawing data is in the page, unchanged."""
        blobs = [json.loads(html.unescape(m)) for m in re.findall(r' data-g="([^"]*)"', _S["report"])]
        page = {json.dumps([b["states"], b["edges"], b["boxes"], b["path"]], sort_keys=True) for b in blobs}
        seen = 0
        for e in sidecar()["findings"].values():
            for p in e["parts"]:
                d = p["data"]
                self.assertIn(json.dumps([d["states"], d["edges"], d["boxes"], d["path"]], sort_keys=True), page)
                seen += 1
        self.assertGreater(seen, 10)

    def test_no_repo_root_home_file_url_or_absolute_path(self):
        for name in ("default", "custom"):
            text = _S[name]
            for banned in (_S["repo"], HOME, str(_S["out"]), "file://", "vscode://", "{abs}"):
                self.assertNotIn(banned, text, f"{banned!r} in the {name} sidecar")
            self.assertIsNone(ABS_PATH.search(text), f"an absolute path in the {name} sidecar")

    def test_the_template_makes_no_difference(self):
        self.assertEqual(sidecar(_S["default"])["findings"], sidecar(_S["custom"])["findings"])

    def test_every_h_is_null_and_every_href_is_an_anchor(self):
        for name in ("default", "custom"):
            seen_h = 0
            for path, v in walk(sidecar(_S[name])["findings"]):
                if path and path[-1] == "h":
                    self.assertIsNone(v, path)
                    seen_h += 1
                if path and path[-1] == "href":
                    self.assertRegex(v, r"^#[A-Za-z0-9_]")
            self.assertGreater(seen_h, 20)  # where[].h and tech.machine.h really are present, and null
        side = sidecar()
        drawn, _ = drawn_and_not(side)
        card = side["findings"][drawn]["parts"][0]["data"]["card"]
        self.assertTrue(card["where"])
        self.assertTrue(all(w["h"] is None and w["t"] for w in card["where"]))
        self.assertIsNone(card["tech"]["machine"]["h"])

    def test_links_are_cut_to_same_document_anchors(self):
        data = {"h": "file:///Users/x/a.py", "where": [{"t": "a.py:1", "h": "vscode://file//x/a.py:1"}],
                "boxes": [{"href": "#m-shop"}, {"href": "javascript:alert(1)"}, {"href": "data:text/html,<b>"},
                          {"href": "https://example.com/x"}, {"href": "//evil.example/x"}, {"href": "#"}, {"href": 7},
                          {"href": "#a b"}, {"href": "#ok.id-1:2"}]}
        out = strip_links(data)
        self.assertIsNone(out["h"])
        self.assertIsNone(out["where"][0]["h"])
        self.assertEqual(out["where"][0]["t"], "a.py:1")
        self.assertEqual(out["boxes"], [{"href": "#m-shop"}, {}, {}, {}, {}, {}, {}, {}, {"href": "#ok.id-1:2"}])
        self.assertEqual(data["h"], "file:///Users/x/a.py")  # the input is not changed

    def test_findings_with_no_drawing_get_a_reason(self):
        side = sidecar()
        _, none = drawn_and_not(side)
        e = side["findings"][none]
        self.assertEqual((e["parts"], e["reason"]), ([], views.REASONS["none"]))
        model = json.loads(_S["source"])
        model["findings"][0]["status"] = "rejected"
        built = views.build(shop_ctx(model), "0" * 64, _S["out"])
        ruled = built["findings"][model["findings"][0]["id"]]
        self.assertEqual((ruled["parts"], ruled["reason"]), ([], views.REASONS["ruled"]))
        self.assertIn("false alarm", ruled["text"])

    def test_the_cap_per_finding(self):
        for name in ("default", "custom"):
            for e in sidecar(_S[name])["findings"].values():
                self.assertLess(len(json.dumps(e, ensure_ascii=False, separators=(",", ":"))), views.FINDING_CAP)
        model = json.loads(_S["source"])
        old = views.FINDING_CAP
        views.FINDING_CAP = 2000
        try:
            built = views.build(shop_ctx(model), "0" * 64, _S["out"])
        finally:
            views.FINDING_CAP = old
        over = [e for e in built["findings"].values() if e["reason"] == views.REASONS["over"]]
        self.assertGreater(len(over), 10)
        for e in over:  # over the cap: text and evidence stay, the drawing goes, and it says why
            self.assertEqual(e["parts"], [])
            self.assertTrue(e["text"])
        self.assertIn("150,000", views.REASONS["over"])

    def test_secrets_are_withheld_whole_and_ordinary_ids_are_not(self):
        model = json.loads(_S["source"])
        a, b = model["findings"][0], model["findings"][1]
        a["message"] = f"The key is {FAKE_KEY} in the file."
        a["suggestion"] = f"Remove {FAKE_KEY}"
        a["evidence"][0]["file"] = f"src/{FAKE_KEY}.py"
        sha = hashlib.sha256(b"x").hexdigest()
        b["message"] = f"Built from {sha} and {'a1' * 20}"
        with quiet() as log:
            built = views.build(shop_ctx(model), "0" * 64, _S["out"])
        text = json.dumps(built, ensure_ascii=False)
        self.assertNotIn(FAKE_KEY, text)
        self.assertIn(WITHHELD, text)
        self.assertIn("looked like secrets", log.getvalue())
        self.assertNotIn(FAKE_KEY, log.getvalue())
        self.assertIn(sha, json.dumps(built["findings"][b["id"]]))
        self.assertIn("a1" * 20, json.dumps(built["findings"][b["id"]]))

    def test_high_entropy_state_ids_stay_distinct(self):
        text = _S["source"]
        m = next(m for m in json.loads(text)["machines"] if m["id"] == "shop.api:session")
        old = [s["id"] for s in m["states"]][:2]
        new = ["handleOAuth2CallbackWithPKCEVerifierAAA", "handleOAuth2CallbackWithPKCEVerifierBBB"]
        for o, n in zip(old, new):
            text = text.replace(json.dumps(o), json.dumps(n))
        with quiet():
            built = views.build(shop_ctx(json.loads(text)), "0" * 64, _S["out"])
        checked = 0
        for e in built["findings"].values():
            for p in e["parts"]:
                if p["machine"] != "shop.api:session":
                    continue
                d = p["data"]
                ids = [s["id"] for s in d["states"]]
                self.assertEqual(len(ids), len(set(ids)), ids)
                known = set(ids)
                for x in d["edges"] + d["fails"]:
                    self.assertIn(x["f"], known)
                    self.assertIn(x["t"], known)
                if sum(i.startswith("[withheld") for i in ids) == 2:
                    checked += 1
        self.assertGreater(checked, 0)

    def test_the_whole_file_is_kept_inside_the_budget(self):
        model = json.loads(_S["source"])
        full = views.build(shop_ctx(model), "0" * 64, _S["out"])
        size = views._size(full)
        old = views.BUDGET
        views.BUDGET = size // 2
        try:
            with quiet() as log:
                small = views.build(shop_ctx(model), "0" * 64, _S["out"])
        finally:
            views.BUDGET = old
        self.assertLessEqual(views._size(small), size // 2)
        self.assertIn("left out", log.getvalue())
        left = [fid for fid, e in small["findings"].items() if e.get("reason") == views.REASONS["budget"]]
        self.assertTrue(left)
        for fid, e in small["findings"].items():
            self.assertEqual(e["text"], full["findings"][fid]["text"])  # every finding keeps its text
        for fid in left:
            self.assertEqual(small["findings"][fid]["parts"], [])
        self.assertTrue(any(e["parts"] for e in small["findings"].values()))  # the smaller ones are still drawn

    def test_editor_links_and_home_paths_are_removed(self):
        model = json.loads(_S["source"])
        f = model["findings"][0]
        f["message"] = "see vscode://file/Users/zed/proj/a.py:3 or cursor://file/Users/zed/p/a.py:1 or ssh://git@host/Users/zed/p"
        f["suggestion"] = "open ~/private/key.txt and vscode-insiders://file/home/zed/x.py"
        text = json.dumps(views.build(shop_ctx(model), "0" * 64, _S["out"]))
        for banned in ("vscode://", "vscode-insiders://", "cursor://", "ssh://", "Users/zed", "key.txt"):
            self.assertNotIn(banned, text)
        self.assertNotIn("vscode://", _S["custom"])

    def test_repo_root_in_a_message_is_removed(self):
        model = json.loads(_S["source"])
        model["findings"][0]["message"] = f"Failed at {model['repo']}/shop/a.py and {HOME}/notes and file:///etc/hosts"
        text = json.dumps(views.build(shop_ctx(model), "0" * 64, _S["out"]))
        for banned in (model["repo"], HOME, "file://"):
            self.assertNotIn(banned, text)

    def test_the_sidecar_is_deterministic(self):
        model = json.loads(_S["source"])
        one = views.build(shop_ctx(model), "0" * 64, _S["out"])
        two = views.build(shop_ctx(model), "0" * 64, _S["out"])
        self.assertEqual(one, two)

    def test_no_sidecar_without_a_source_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = util.bundle_paths(Path(tmp), "shop")
            with quiet():
                self.assertIsNone(views.write(shop_ctx(json.loads(_S["source"])), paths))
            self.assertFalse(paths["views"].exists())

    def test_finish_writes_the_sidecar_too(self):
        out = Path(tempfile.mkdtemp(prefix="statemap-test-"))
        self.addCleanup(shutil.rmtree, out, True)
        shutil.copytree(_S["out"], out, dirs_exist_ok=True)
        (out / "shop.views.json").unlink()
        self.assertEqual(run(out, "finish"), 0)
        self.assertEqual(sidecar((out / "shop.views.json").read_text())["schema"], "statemap.views/1")


class Views(Dirs):
    """A results folder holding the shop bundle and its sidecar, or a small made-up pair."""

    def put_pair(self, stem="b", source=None, side=None, stale=False):
        text = source if isinstance(source, str) else json.dumps(source or doc(finding(1)))
        Path(self.root, f"{stem}.statemap.json").write_text(text, encoding="utf-8")
        sha = "0" * 64 if stale else hashlib.sha256(text.encode("utf-8")).hexdigest()
        body = {"schema": "statemap.views/1", "source_sha256": sha, "generator_version": "x", "findings": {}}
        body.update(side or {})
        self.put_views(stem, body)

    def put_views(self, stem, content):
        text = content if isinstance(content, str) else json.dumps(content)
        Path(self.root, f"{stem}.views.json").write_text(text, encoding="utf-8")

    def drawing(self, fid, stem="b"):
        return self.load(stem).drawing(fid)


PART = {"machine": "m", "data": {"states": [{"id": "a"}], "edges": []}, "notes": [], "terms": []}


class TestLoad(Views):
    def test_the_shop_drawings_load(self):
        self.put_pair("shop", source=_S["source"], side=None)
        Path(self.root, "shop.views.json").write_text(_S["default"], encoding="utf-8")
        b = self.load("shop")
        self.assertEqual(b.views_reason, "")
        drawn, none = drawn_and_not(sidecar())
        parts, reason = b.drawing(drawn)
        self.assertEqual(reason, "")
        self.assertTrue(parts[0]["data"]["states"])
        self.assertEqual(parts[0]["data"]["card"]["tech"]["id"], drawn)
        self.assertEqual(b.drawing(none), (None, views.REASONS["none"]))
        self.assertEqual(b.drawing("F-nothere"), (None, VIEW_REASONS["none"]))

    def test_missing_sidecar_says_so(self):
        self.put("b", doc(finding(1)))
        self.assertEqual(self.drawing(finding(1)["id"]), (None, VIEW_REASONS["missing"]))

    def test_stale_sidecar_says_so(self):
        self.put_pair(side={"findings": {finding(1)["id"]: {"parts": [PART], "text": "t"}}}, stale=True)
        self.assertEqual(self.drawing(finding(1)["id"]), (None, VIEW_REASONS["stale"]))

    def test_a_changed_source_makes_the_sidecar_stale(self):
        self.put_pair(side={"findings": {finding(1)["id"]: {"parts": [PART], "text": "t"}}})
        self.assertEqual(self.drawing(finding(1)["id"])[1], "")
        self.put("b", doc(finding(1), finding(2)))
        self.assertEqual(self.drawing(finding(1)["id"]), (None, VIEW_REASONS["stale"]))

    def test_cache_follows_the_sidecar(self):
        fid = finding(1)["id"]
        self.put_pair(side={"findings": {fid: {"parts": [PART], "text": "t"}}})
        store = self.store()
        with quiet():
            self.assertEqual(store.load("b").drawing(fid)[1], "")
            self.put_views("b", {"schema": "statemap.views/1", "source_sha256": "0" * 64, "findings": {}})
            self.assertEqual(store.load("b").drawing(fid), (None, VIEW_REASONS["stale"]))

    def test_unknown_or_bad_versions(self):
        fid = finding(1)["id"]
        for schema in ("statemap.views/2", "statemap.views/0", "statemap.views/x", "statemap.model/1", "", None, 1):
            self.put_pair(side={"schema": schema})
            self.assertEqual(self.drawing(fid), (None, VIEW_REASONS["version"]), schema)
        self.put_pair(side={"schema": "statemap.views/1", "extra": "ignored"})  # a newer minor field is ignored
        self.assertEqual(self.drawing(fid), (None, VIEW_REASONS["none"]))

    def test_unreadable_sidecars(self):
        fid = finding(1)["id"]
        self.put_pair()
        for bad in ("not json", "[]", '{"schema": "statemap.views/1", "source_sha256": NaN}', "[" * 200 + "]" * 200, "",
                    json.dumps({"schema": "statemap.views/1", "source_sha256": hashlib.sha256(json.dumps(doc(finding(1))).encode()).hexdigest(),
                                "findings": []})):
            self.put_views("b", bad)
            self.assertEqual(self.drawing(fid), (None, VIEW_REASONS["invalid"]), bad[:30])
        self.assertEqual(self.load("b").findings[0]["id"], fid)  # the bundle itself still loads: findings are served as text

    def test_a_sidecar_that_escapes_the_root_is_not_read(self):
        fid = finding(1)["id"]
        outside = tempfile.mkdtemp(prefix="statemap-mcp-out-")
        self.addCleanup(shutil.rmtree, outside, True)
        self.put_pair(side={"findings": {fid: {"parts": [PART], "text": "t"}}})
        shutil.move(str(Path(self.root, "b.views.json")), str(Path(outside, "b.views.json")))
        os.symlink(Path(outside, "b.views.json"), Path(self.root, "b.views.json"))
        self.assertEqual(self.drawing(fid), (None, VIEW_REASONS["missing"]))

    def test_a_directory_is_not_a_sidecar(self):
        self.put("b", doc(finding(1)))
        os.mkdir(Path(self.root, "b.views.json"))
        self.assertEqual(self.drawing(finding(1)["id"]), (None, VIEW_REASONS["missing"]))

    def test_load_cleans_links_paths_and_secrets_again(self):
        fid = finding(1)["id"]
        dirty = json.loads(json.dumps(PART))
        dirty["data"]["card"] = {"where": [{"t": f"{FAKE_REPO}/a.py:1", "h": "file:///Users/x/a.py"}],
                                 "tech": {"said": f"key {FAKE_KEY} here", "machine": {"t": "machine m", "h": "#m"}}}
        dirty["data"]["boxes"] = [{"href": "javascript:alert(1)"}, {"href": "#m-ok"}]
        dirty["notes"] = [{"text": f"see {FAKE_REPO}/secret.txt", "href": "#how-x-1"}]
        self.put_pair(side={"findings": {fid: {"parts": [dirty], "text": "t"}}})
        with quiet():
            parts, reason = self.load("b").drawing(fid)
        self.assertEqual(reason, "")
        text = json.dumps(parts)
        for banned in (FAKE_REPO, FAKE_KEY, "file://", "javascript:", "Users/x"):
            self.assertNotIn(banned, text)
        self.assertIn(WITHHELD, text)
        card = parts[0]["data"]["card"]
        self.assertIsNone(card["where"][0]["h"])
        self.assertIsNone(card["tech"]["machine"]["h"])
        self.assertEqual(parts[0]["data"]["boxes"], [{}, {"href": "#m-ok"}])
        self.assertEqual(parts[0]["notes"][0]["href"], "#how-x-1")

    def test_unknown_fields_are_not_passed_through(self):
        fid = finding(1)["id"]
        part = dict(PART, surprise={"x": 1})
        self.put_pair(side={"findings": {fid: {"parts": [part], "text": "t", "surprise": 1}, "F-unlisted": {"parts": [PART]}}})
        b = self.load("b")
        parts, _ = b.drawing(fid)
        self.assertEqual(set(parts[0]), {"machine", "data", "notes", "terms"})
        self.assertEqual(set(b.views[fid]), {"parts", "text", "reason"})
        self.assertNotIn("F-unlisted", b.views)  # an id the bundle does not hold is dropped

    def test_a_part_without_drawing_data_is_dropped(self):
        fid = finding(1)["id"]
        bad = [{"machine": "m", "data": "no"}, {"machine": "m", "data": {"states": 1, "edges": []}}, "x", None]
        self.put_pair(side={"findings": {fid: {"parts": bad, "text": "t", "reason": "Nothing to draw."}}})
        self.assertEqual(self.drawing(fid), (None, "Nothing to draw."))

    def test_an_entry_over_the_cap_gets_text_only(self):
        fid = finding(1)["id"]
        big = json.loads(json.dumps(PART))
        big["data"]["states"] = [{"id": f"s{i}", "name": "x" * 900} for i in range(200)]
        self.put_pair(side={"findings": {fid: {"parts": [big], "text": "kept"}}})
        parts, reason = self.drawing(fid)
        self.assertIsNone(parts)
        self.assertEqual(reason, "The drawing is too large to show.")
        self.assertEqual(self.load("b").views[fid]["text"], "kept")

    def test_a_secret_never_leaves_a_loaded_drawing_by_a_key(self):
        fid = finding(1)["id"]
        part = json.loads(json.dumps(PART))
        part["data"][FAKE_KEY] = "x"
        self.put_pair(side={"findings": {fid: {"parts": [part], "text": "t"}}})
        with quiet() as log:
            parts, _ = self.load("b").drawing(fid)
        self.assertNotIn(FAKE_KEY, json.dumps(parts))
        self.assertNotIn(FAKE_KEY, log.getvalue())

    def test_load_keeps_distinct_ids_distinct(self):
        fid = finding(1)["id"]
        a, b = "handleOAuth2CallbackWithPKCEVerifierAAA", "handleOAuth2CallbackWithPKCEVerifierBBB"
        part = {"machine": "m", "data": {"states": [{"id": a, "name": "one"}, {"id": b, "name": "two"}, {"id": "admin", "name": "x"}],
                                         "edges": [{"n": 1, "f": a, "t": b}, {"n": 2, "f": b, "t": "admin"}],
                                         "fails": [{"n": 1, "f": a, "t": "admin"}], "start": [a],
                                         "boxes": [{"state": b, "states": [a, b]}]}, "notes": [], "terms": []}
        self.put_pair(side={"findings": {fid: {"parts": [part], "text": "t"}}})
        with quiet():
            parts, reason = self.load("b").drawing(fid)
        self.assertEqual(reason, "")
        d = parts[0]["data"]
        ids = [s["id"] for s in d["states"]]
        self.assertEqual(len(set(ids)), 3)
        self.assertNotIn(a, json.dumps(d))
        self.assertEqual((d["edges"][0]["f"], d["edges"][0]["t"], d["edges"][1]["f"]), (ids[0], ids[1], ids[1]))
        self.assertEqual((d["fails"][0]["f"], d["start"], d["boxes"][0]["state"], d["boxes"][0]["states"]), (ids[0], [ids[0]], ids[1], ids[:2]))
        self.assertEqual(ids[2], "admin")

    def test_a_views_file_over_the_read_limit_says_so(self):
        fid = finding(1)["id"]
        self.put_pair(side={"findings": {fid: {"parts": [PART], "text": "t", "pad": "x" * 5000}}})
        source_size = Path(self.root, "b.statemap.json").stat().st_size
        self.assertLess(source_size, 4000)
        old = mcp_bundle.MAX_BYTES
        mcp_bundle.MAX_BYTES = 4000
        try:
            with quiet():
                b = self.store().load("b")
        finally:
            mcp_bundle.MAX_BYTES = old
        self.assertEqual(b.drawing(fid), (None, VIEW_REASONS["too_large"]))

    def test_the_views_file_is_listed_by_no_tool_as_a_bundle(self):
        self.put_pair()
        self.assertEqual(self.store().stems(), ["b"])
        self.assertIs(mcp_bundle.BundleStore, BundleStore)


if __name__ == "__main__":
    unittest.main()
