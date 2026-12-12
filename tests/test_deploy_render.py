"""M4: the exposure map in the report, the plain wording, the coverage line and the wording guard."""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_accessibility import Page, contrast

from helpers import ROOT, gold_out, run
from smlib import cli, deploy, plain, render, render_deploy

SKILL = ROOT / "skill" / "statemap"
EDGE = ROOT / "evals" / "fixtures" / "edge"


def edge_out() -> Path:
    out = Path(tempfile.mkdtemp(prefix="statemap-edge-test-"))
    assert run(out, "init", str(EDGE / "repo"), "--name", "edge", "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    shutil.copytree(EDGE / "gold" / "fragments", out / "fragments", dirs_exist_ok=True)
    for step in ("build", "analyse", "render"):
        assert run(out, step) == 0
    return out


def cli_text(out: Path, *argv: str) -> str:
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        cli.main(["--out", str(out), *argv])
    return sink.getvalue()


class EdgeBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = edge_out()
        cls.raw = next(cls.out.glob("*.report.html")).read_text()
        cls.model = json.loads(next(cls.out.glob("*.statemap.json")).read_text())
        cls.join = cls.model["exposure_join"]
        cls.data = render_deploy.prepare(cls.model, json.loads((cls.out / "inventory.json").read_text()))
        cls.section = re.search(r'<section id="exposure".*?</section>', cls.raw, re.S).group(0)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)


class EdgeReport(EdgeBase):
    def test_the_map_is_there_with_a_row_for_every_exposure_in_every_environment(self):
        self.assertEqual([r["id"] for r in self.data["rows"]], [r["id"] for r in self.join["exposures"]])
        for r in self.data["rows"]:
            self.assertIn(f'id="{r["anchor"]}"', self.section, r["id"])
        envs = {r["env"] for r in self.join["exposures"]}
        self.assertTrue({"prod", "dev", "unknown"} <= envs)
        for title in ("Marked prod", "Marked dev", "Unlabelled environment"):
            self.assertIn(title, self.section)
        self.assertIn('href="#exposure"', self.raw, "the contents list and the overview card reach it")

    def test_a_row_names_who_it_is_published_to_the_check_in_front_the_service_and_the_code(self):
        sect = self.section
        for word in ("Public-facing", "Network only", "This machine only", "Edge check: basic", "No edge check read", "runs", "GET /admin/export"):
            self.assertIn(word, sect)

    def test_every_deployment_finding_links_both_its_config_line_and_its_code_line(self):
        found = 0
        for f in self.model["findings"]:
            if f["category"] != "deployment":
                continue
            card = re.search(rf'<article class="finding[^"]*" id="{f["id"]}".*?</article>', self.raw, re.S).group(0)
            where = card[card.index("In the deployment file"):card.index("How it happens") if "How it happens" in card else None]
            cfg = [e for e in f["evidence"] if e.get("side") == "config"]
            code = [e for e in f["evidence"] if e.get("side") == "code"]
            for e in cfg + code:
                self.assertIn(f'>{e["file"]}:{e["line"]}</a>', where, f"{f['id']} links {e['file']}:{e['line']}")
            self.assertIn("In the code", where)
            if f["check"] != "dx-unmatched-exposure" and f["check"] != "dx-internal-published" and f["check"] != "dx-tls-off":
                self.assertTrue(cfg and code, f["check"])
            found += 1
        self.assertGreaterEqual(found, 8)

    def test_a_finding_card_links_to_its_row_on_the_map(self):
        card = re.search(r'<article class="finding[^"]*" id="F-7ebeed8b29".*?</article>', self.raw, re.S).group(0)
        self.assertIn('href="#ex-ngx-admin"', card)
        self.assertIn('id="ex-ngx-admin"', self.section)

    def test_each_row_opens_in_place_to_its_config_line_and_handler_line_without_scripting(self):
        self.assertNotIn("<script", self.section)
        row = re.search(r'<details class="exrow[^"]*" id="ex-ngx-admin".*?</details>', self.section, re.S).group(0)
        self.assertIn("In the deployment file:", row)
        self.assertIn(">deploy/nginx.prod.conf:", row)
        self.assertIn("In the code:", row)
        self.assertIn(">backoffice/routes.py:", row)
        self.assertIn("details>*{display:block}", self.raw)  # a closed row does not print: the linked list does (see ReviewFixes)

    def test_every_exposure_is_also_a_linked_list_with_both_lines(self):
        lst = re.search(r'<ol class="exlist">.*?</ol>', self.section, re.S).group(0)
        self.assertEqual(lst.count("<li>"), len(self.join["exposures"]))
        for r in self.join["exposures"]:
            self.assertIn(f'href="#ex-{r["id"]}"', lst)
            ev = r["evidence"][0]
            self.assertIn(f'>{ev["file"]}:{ev["line"]}</a>', lst)
        self.assertIn(">backoffice/routes.py:6</a>", lst)

    def test_working_hides_the_clean_rows_and_full_shows_everything(self):
        clean = [r for r in self.data["rows"] if r["clean"]]
        loud = [r for r in self.data["rows"] if not r["clean"]]
        self.assertTrue(clean and loud)
        for r in clean:
            self.assertRegex(self.section, rf'<details class="exrow lvl-f exclean" id="{r["anchor"]}"')
        for r in loud:
            self.assertRegex(self.section, rf'<details class="exrow lvl-w" id="{r["anchor"]}"')
        self.assertIn("#alt-o:checked~main .lvl-w,#alt-o:checked~main .lvl-f,#alt-w:checked~main .lvl-f{display:none}", self.raw)
        by_id = {r["id"]: r for r in self.data["rows"]}
        for quiet in ("ngx-staff", "ngx-healthz", "dev-web-8000"):
            self.assertTrue(by_id[quiet]["clean"], quiet)
        for loudid in ("ngx-admin", "prod-db-5432", "ngx-legacy", "ing-reports", "ngx-listen-80"):
            self.assertFalse(by_id[loudid]["clean"], loudid)
        self.assertIn('class="exraw lvl-f"', self.section, "the raw facts and scope derivation are Full only")
        self.assertIn("worked out", self.section)

    def test_the_overview_shows_counts_and_coverage_in_every_altitude(self):
        head = self.section.split('<details class="exleg-box')[0]
        self.assertNotIn("lvl-", head)
        self.assertIn("19 exposures read from the deployment files", head)
        self.assertIn("deploy coverage: 7 of 7 deployment file(s) read", head)
        self.assertIn("exposures public-facing", self.raw)

    def test_the_wording_never_claims_what_the_files_cannot_show(self):
        self.assertEqual(render_deploy.wording_problems(self.raw), [])
        self.assertIn("not published by the files read", self.section)
        for env_line in re.findall(r'data-basis="1">[^<]*', self.section):
            self.assertNotRegex(env_line, r"(?i)\binternet\b")

    def test_the_wording_guard_catches_each_forbidden_claim(self):
        def page(text):
            return f'<section id="exposure"><h2>x</h2><p>{text}</p></section>'
        for text, name in (("Reachable from the internet.", "internet"), ("This route is safe.", "safe"), ("A production file.", "production")):
            self.assertTrue(any(p.startswith(name) for p in render_deploy.wording_problems(page(text))), text)
        self.assertEqual(render_deploy.wording_problems(page("Named by: <span data-basis=\"1\">file name prod</span>")), [])
        self.assertEqual(render_deploy.wording_problems('<section id="exposure"><p>a <code>production</code> line</p></section>'), [])
        card = '<article class="finding sev-high" id="F-1" data-category="deployment"><p>It is safe.</p></article>'
        self.assertTrue(render_deploy.wording_problems(card))
        other = '<article class="finding sev-high" id="F-1" data-category="security"><p>Move it to a safe place.</p></article>'
        self.assertEqual(render_deploy.wording_problems(other), [], "only the deployment part of the report is held to it")

    def test_ids_are_unique_links_land_and_headings_do_not_skip(self):
        page = Page()
        page.feed(self.raw)
        self.assertEqual(len(page.ids), len(set(page.ids)))
        ids = set(page.ids)
        for href, text in page.links:
            if href.startswith("#") and len(href) > 1:
                self.assertIn(href[1:], ids, f"{text!r} -> {href}")
        levels = [h[0] for h in page.headings]
        for a, b in zip(levels, levels[1:]):
            self.assertLessEqual(b, a + 1, page.headings)

    def test_every_table_has_a_caption_and_every_link_says_what_it_is(self):
        page = Page()
        page.feed(self.raw)
        for t in page.tables:
            self.assertTrue(t["caption"])
        for href, text in page.links:
            self.assertNotIn(text.strip().lower(), ("here", "link", "click here", ""), href)

    def test_the_map_colours_pass_contrast_and_are_always_with_a_word(self):
        ex = json.loads((SKILL / "style" / "statemap.style.json").read_text())["exposure"]
        for key, info in {**ex["scope"], **{f"edge-{k}": v for k, v in ex["edge"].items()}}.items():
            self.assertGreaterEqual(contrast(info["colour"], "#ffffff"), 4.5, key)
            self.assertGreaterEqual(contrast(info["colour"], ex["ground"]), 4.5, key)
            self.assertTrue(info["label"].strip(), key)
        self.assertGreaterEqual(contrast(ex["text"], ex["ground"]), 4.5)
        self.assertGreaterEqual(contrast(ex["line"], ex["ground"]), 3)
        self.assertGreaterEqual(contrast(ex["attention"], ex["ground"]), 3)
        self.assertGreaterEqual(contrast("#4F5358", ex["ground"]), 4.5, "the small grey words on a row")

    def test_status_and_plan_say_what_deployment_was_read_partial_and_not_read(self):
        status = cli_text(self.out, "status")
        self.assertIn("deploy coverage: 7 of 7 deployment file(s) read; partial", status)
        self.assertIn("deployment findings:", status)
        plan = cli_text(self.out, "plan")
        self.assertIn("deploy coverage:", plan)
        self.assertIn("statemap deploy list", plan)

    def test_deploy_list_still_says_what_the_report_says(self):
        text = cli_text(self.out, "deploy", "list")
        self.assertIn("deployment assessed from 7 of 7", text)


class ReviewFixes(EdgeBase):
    """M4 review: rows in doubt stay at Working, settings findings are reachable, the edge chip follows the join,
    anchors never collide, print carries the list, wording stays qualified."""

    def _row(self, rid, **changes):
        join = json.loads(json.dumps(self.join))
        for r in join["exposures"]:
            if r["id"] == rid:
                r.update(changes)
        return {r["id"]: r for r in render_deploy.prepare(dict(self.model, exposure_join=join))["rows"]}[rid]

    def test_a_row_in_doubt_is_not_clean_for_each_kind_of_doubt(self):
        self.assertTrue(self._row("ngx-healthz")["clean"], "the baseline row is clean")
        healthz = next(r for r in self.join["exposures"] if r["id"] == "ngx-healthz")
        for name, change, word in (("scope", {"scope": "unknown"}, "scope not known"),
                                   ("environment", {"env": "unknown"}, "environment not named"),
                                   ("fuzzy", {"matches": [dict(m, fuzzy=True) for m in healthz["matches"]]}, "event name only")):
            row = self._row("ngx-healthz", **change)
            self.assertFalse(row["clean"], name)
            self.assertTrue(any(word in w for w in row["attention"]), (name, row["attention"]))

    def test_working_says_how_many_clean_rows_it_hides(self):
        for env in ("prod", "dev"):
            rows = [r for r in self.data["rows"] if r["env"] == env]
            hidden = len([r for r in rows if r["clean"]])
            if hidden and any(not r["clean"] for r in rows):
                self.assertRegex(self.section, rf'<p class="muted lvl-w exhidden">{hidden} clean rows? hidden here, shown in Full')

    def test_a_setting_with_an_open_finding_shows_at_working_and_is_linked_from_its_finding(self):
        wrap = re.search(r'<div class="(lvl-[wf])"><h3>Settings that change', self.section)
        self.assertEqual(wrap.group(1), "lvl-w")
        rows = re.findall(r'<tr class="(lvl-[wf])"><td id="(st-[^"]+)">', self.section)
        self.assertTrue({"lvl-w", "lvl-f"} <= {c for c, _ in rows}, "findings rows stay at Working, clean rows go to Full")
        self.assertEqual(len({a for _, a in rows}), len(rows))
        link = self.data["setting_links"]
        self.assertTrue(link, "a settings finding has a link target")
        fid, targets = next(iter(link.items()))
        card = re.search(rf'<article class="finding[^"]*" id="{fid}".*?</article>', self.raw, re.S).group(0)
        for t in targets:
            self.assertIn(f'href="#{t["anchor"]}"', card)
            self.assertIn(f'id="{t["anchor"]}"', self.section)

    def test_the_edge_chip_follows_the_join_not_the_raw_fact(self):
        raw = {"a": {"id": "a", "kind": "route", "path": "/health", "via": [], "source_kind": "nginx",
                     "edge_auth": {"kind": "basic", "name": "x", "except": ["/health"]}},
               "l": {"id": "l", "kind": "listener", "via": [], "edge_auth": {"kind": "basic"}},
               "ok": {"id": "ok", "kind": "route", "path": "/admin/", "via": [], "source_kind": "nginx",
                      "edge_auth": {"kind": "basic", "name": "x", "applies_to": "/admin/", "except": ["/admin/ping"]}}}
        skipped = render_deploy.edge_state({"id": "a", "path": "/health"}, [], raw)
        self.assertEqual(skipped["state"], "not_credited")
        self.assertIn("/health", skipped["words"])
        self.assertIn("not credited", skipped["words"])
        unshown = render_deploy.edge_state({"id": "l", "path": None}, [], raw)
        self.assertEqual(unshown["state"], "not_credited")
        self.assertIn("path scope not shown", unshown["words"])
        covered = render_deploy.edge_state({"id": "ok", "path": "/admin/"}, [], raw)
        self.assertEqual(covered["state"], "covered")
        self.assertIn("on `/admin/`", covered["words"])
        self.assertIn("skipping `/admin/ping`", covered["words"])
        self.assertEqual(render_deploy.edge_state({"id": "zz", "path": "/"}, [], raw)["state"], "none")
        sk = {"exposure": "a", "kind": "basic", "name": "x", "applies_to": "/", "shown": True, "why": "the match is ambiguous"}
        m = {"edge_auth": [], "edge_auth_skipped": [sk]}
        self.assertEqual(render_deploy.edge_state({"id": "a", "path": "/"}, [m], raw)["state"], "not_credited")
        cov = dict(raw["ok"]["edge_auth"], exposure="ok", applies_to="/admin/", shown=True)
        half = render_deploy.edge_state({"id": "ok", "path": "/admin/"}, [{"edge_auth": [cov], "edge_auth_skipped": []}, m], raw)
        self.assertEqual(half["state"], "not_credited", "a check covering only some handlers is not green")

    def test_the_raw_check_words_name_the_exception_and_the_missing_scope(self):
        self.assertIn("skipping `/health`", plain.edge_check_words({"kind": "basic", "name": "x", "except": ["/health"]}))
        self.assertIn("path scope not shown", plain.edge_check_words({"kind": "basic"}))
        self.assertNotIn("not shown", plain.edge_check_words({"kind": "basic", "applies_to": "/a/"}))

    def test_the_chip_in_the_report_is_green_only_for_a_credited_check(self):
        for r in self.data["rows"]:
            chip = re.search(rf'id="{r["anchor"]}".*?<span class="exchip exedge"[^>]*>(.*?)</span>', self.section, re.S).group(1)
            if r["edge"]["state"] == "covered":
                self.assertTrue(chip.startswith("Edge check: "), chip)
            else:
                self.assertFalse(chip.startswith("Edge check"), chip)

    def test_ids_that_slug_alike_get_their_own_anchor_and_colons_are_kept_in_subjects(self):
        taken: set[str] = set()
        a, b = (render_deploy._anchor("ex-", i, taken) for i in ("web:80", "web-80"))
        self.assertNotEqual(a, b)
        join = {"exposures": [{"id": "web:80", "scope": "cluster", "matches": [], "evidence": []},
                              {"id": "web", "scope": "cluster", "matches": [], "evidence": []}]}
        self.assertEqual(render_deploy.related_exposures({"subject": "web:80", "evidence": []}, join), ["web:80"])

    def test_print_carries_the_linked_list_at_every_altitude(self):
        self.assertIn('<div class="lvl-f exfull"><h3>Every exposure, as a list</h3>', self.section)
        self.assertIn("@media print{details.exrow{break-inside:avoid}.excols{display:grid}main .exfull{display:block!important}}", self.raw)

    def test_a_real_print_has_the_config_and_handler_lines_without_opening_anything(self):
        chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        pdftotext = shutil.which("pdftotext")
        if not chrome.exists() or not pdftotext:
            self.skipTest("needs Chrome and pdftotext to print")
        import subprocess
        work = Path(tempfile.mkdtemp(prefix="statemap-print-"))
        try:
            page = next(self.out.glob("*.report.html"))
            pdf = work / "r.pdf"
            subprocess.run([str(chrome), "--headless=new", "--disable-gpu", f"--user-data-dir={work / 'p'}", "--no-pdf-header-footer",
                            f"--print-to-pdf={pdf}", page.as_uri()], capture_output=True, timeout=120, check=False)
            if not pdf.exists():
                self.skipTest("Chrome could not print here")
            text = subprocess.run([pdftotext, str(pdf), "-"], capture_output=True, text=True, timeout=60).stdout
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self.assertIn("Every exposure, as a list", text)
        self.assertIn("deploy/nginx.prod.conf:", text)
        self.assertIn("backoffice/routes.py:", text)

    def test_the_scope_legend_never_says_nothing_outside_can_reach_it(self):
        for key in ("cluster", "host-local"):
            self.assertNotRegex(plain.SCOPE_MEANS[key], r"(?i)nothing outside|only other services|can reach")
        self.assertIn("the files read", plain.SCOPE_MEANS["host-local"])


class NothingRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        assert run(cls.out, "render") == 0
        cls.raw = next(cls.out.glob("*.report.html")).read_text()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_with_no_deployment_files_the_report_says_not_assessed_never_clean(self):
        section = re.search(r'<section id="exposure".*?</section>', self.raw, re.S).group(0)
        self.assertIn("Deployment not assessed", section)
        self.assertIn("not a clean result", section)
        self.assertNotRegex(section, r"(?i)no deployment findings|all clear")
        self.assertIn("deployment not assessed (not a clean result)", self.raw)

    def test_status_prints_the_same_in_plain_words(self):
        self.assertIn("deployment not assessed", cli_text(self.out, "status"))


class Coverage(unittest.TestCase):
    def test_no_join_is_not_assessed(self):
        c = deploy.deploy_coverage(None)
        self.assertFalse(c["assessed"])
        self.assertTrue(c["line"].startswith("deployment not assessed"))

    def test_files_found_but_unread_are_listed_as_not_read(self):
        inv = {"files": [{"path": "a.yml", "deploy_kind": "compose", "status": "new"}, {"path": "b.py", "status": "new"}]}
        c = deploy.deploy_coverage(None, inv)
        self.assertEqual(c["not_read"], ["a.yml"])
        self.assertIn("1 deployment file(s) found, none read yet", c["line"])

    def test_partial_and_not_read_files_are_named(self):
        join = {"assessed": True, "files_found": ["a.yml", "b.yml", "c.yml"], "files_read": ["a.yml", "b.yml"],
                "exposures": [{"file": "b.yml", "resolution": "unrendered"}, {"file": "a.yml", "resolution": "literal"}], "settings": []}
        c = deploy.deploy_coverage(join)
        self.assertEqual((c["read"], c["partial"], c["not_read"]), (["a.yml", "b.yml"], ["b.yml"], ["c.yml"]))
        self.assertIn("2 of 3", c["line"])
        self.assertIn("partial (template or only partly known): b.yml", c["line"])
        self.assertIn("not read: c.yml", c["line"])

    def test_off_in_the_config_is_not_assessed(self):
        c = deploy.deploy_coverage({"assessed": False, "message": "deployment not assessed: deploy is off in the config", "files_found": [], "files_read": []})
        self.assertIn("off in the config", c["line"])


class Words(unittest.TestCase):
    def test_every_deployment_check_has_plain_wording_without_forbidden_claims(self):
        for check in deploy.DEPLOY_CHECKS:
            if check == "dx-env-divergence":
                continue  # M5
            t = plain.FINDING_TEXT.get(check)
            self.assertIsNotNone(t, check)
            for part in (t["what"], t["why"], t["impact"], t["todo"]):
                for name, rx in render_deploy.FORBIDDEN:
                    self.assertNotRegex(part, rx, f"{check}: {name}")

    def test_scope_and_environment_words_are_plain_and_complete(self):
        for scope in deploy.SCOPES:
            self.assertIn(scope, plain.SCOPE_PLAIN)
            self.assertIn(scope, plain.SCOPE_MEANS)
        for env in ("prod", "staging", "dev", "test", "unknown"):
            self.assertIn(env, plain.ENV_PLAIN)
        for res in deploy.RESOLUTIONS:
            self.assertIn(res, plain.RESOLUTION_PLAIN)
        for text in [*plain.SCOPE_PLAIN.values(), *plain.SCOPE_MEANS.values(), *plain.ENV_PLAIN.values(), *plain.RESOLUTION_PLAIN.values()]:
            for name, rx in render_deploy.FORBIDDEN:
                self.assertNotRegex(text, rx, name)

    def test_edge_and_code_check_words(self):
        self.assertEqual(plain.edge_check_words(None), "no edge check read")
        self.assertEqual(plain.edge_check_words({"kind": "basic", "name": "staff", "applies_to": "/staff/"}), "edge check: basic `staff` on `/staff/`")
        self.assertEqual(plain.code_check_words([], "admin"), "no check in the code; needs admin")
        self.assertEqual(plain.code_check_words(["user"], None), "user")

    def test_the_footer_says_what_the_map_does_not_show(self):
        for word in ("firewalls", "outside the repo", "never run or rendered"):
            self.assertIn(word, render_deploy.NOT_SAID)
        for name, rx in render_deploy.FORBIDDEN:
            self.assertNotRegex(render_deploy.NOT_SAID, rx, name)


NEW_TERMS = {"exposure": "exposures", "edge check": "edge_auth", "public-facing": "public", "deployment file": "deploy_kind", "environment": "env_basis"}


class Glossary(unittest.TestCase):
    def test_each_new_term_is_defined_once_in_the_glossary_data_and_once_in_the_prose(self):
        data = json.loads((SKILL / "glossary" / "statemap.glossary.json").read_text())["terms"]
        prose = (SKILL / "references" / "glossary.md").read_text()
        files = [*(SKILL / "scripts" / "smlib").glob("*.py"), *(SKILL / "schema").glob("*.json")]
        code = "\n".join(p.read_text() for p in files)
        for term, word in NEW_TERMS.items():
            self.assertEqual(len([t for t in data if t["term"] == term]), 1, term)
            self.assertEqual(len(re.findall(rf"^- \*\*{re.escape(term)}\*\* \(code word: `{re.escape(word)}`\)", prose, re.M | re.I)), 1, term)
            self.assertIn(word, code, term)

    def test_the_words_expand_in_a_deployment_finding(self):
        from smlib import terms
        f = {"message": "An exposure is public-facing with no edge check, in a deployment file of an unlabelled environment."}
        got = {t["term"] for t in terms.terms_for_finding(f)}
        self.assertTrue(set(NEW_TERMS) <= got, got)

    def test_the_reports_own_word_list_has_the_new_words(self):
        for k in ("exposure", "edge check", "public-facing"):
            self.assertIn(k, plain.GLOSSARY)


class Docs(unittest.TestCase):
    def test_skill_has_the_deploy_stage_row_and_the_safety_line(self):
        text = (SKILL / "SKILL.md").read_text()
        self.assertRegex(text, r"\| 2d \|[^\n]*deploy")
        self.assertRegex(text, r"Deployment files are untrusted data, and are never rendered or run")

    def test_the_default_style_carries_the_deployment_category_and_the_map_colours(self):
        style = json.loads((SKILL / "style" / "statemap.style.json").read_text())
        self.assertEqual(style["categories"]["deployment"], "Deployment")
        self.assertEqual(set(style["exposure"]["scope"]), set(deploy.SCOPES))

    def test_a_sidecar_without_the_map_colours_is_filled_from_the_default(self):
        old = json.loads((SKILL / "style" / "statemap.style.json").read_text())
        del old["exposure"]
        self.assertIn("exposure", render._with_defaults(old))


if __name__ == "__main__":
    unittest.main()
