"""How this happens: the mechanism behind a finding, from the model, from a verifier and from an explainer; in the
report with scripting off; in the drawing's step bar; and the note drawn beside a line, which never overlaps."""

import copy
import json
import re
import shutil
import subprocess
import unittest

import viewer_geometry as vg
from test_viewer import STANDIN

from helpers import ROOT, gold_out, run
from smlib import checks, cli, plain
from smlib.render import mech_line
from smlib.util import read_json
from smlib.validate import check_explain, check_verdict, mechanism_errors

NODE = shutil.which("node")
SCHEMA = ROOT / "skill/statemap/schema"
VIEWER = ROOT / "skill/statemap/scripts/smlib/viewer.js"
FILES = {"shop/api/routes.py": {}}


def mech(**over):
    m = {"overall": ["The impersonate route lets a signed-in user become admin.",
                     "Its only check is that the caller is signed in.",
                     "So any user can make themselves an admin."],
         "steps": [{"step": 2, "happens": "A user sends the impersonate request.", "lets": "The route sets the role to admin.",
                    "evidence": [{"file": "shop/api/routes.py", "line": 24}], "stop": "A check that the caller is an admin.",
                    "gap": "weak", "question": "Why can they get through?", "answer": "Only signed-in is checked.",
                    "mark": "checks signed-in only"}]}
    m.update(over)
    return m


def verdict(fid, v="confirmed", **extra):
    out = {"schema": "statemap.verdict/1", "finding": fid, "verdict": v, "reason": "because",
           "evidence": [{"file": "shop/api/routes.py", "line": 24}], "verifier": "test"}
    out.update(extra)
    return out


class Schema(unittest.TestCase):
    def test_a_verdict_takes_a_mechanism_and_it_is_checked(self):
        self.assertEqual(check_verdict(verdict("F-0123456789", mechanism=mech()), None, FILES), [])
        bad = mech()
        bad["steps"][0]["gap"] = "sort of"
        self.assertTrue(check_verdict(verdict("F-0123456789", mechanism=bad), None, FILES))
        bad = mech()
        bad["steps"][0]["mark"] = "x" * 35
        self.assertTrue(check_verdict(verdict("F-0123456789", mechanism=bad), None, FILES), "the note is short")

    def test_a_missing_or_weak_check_needs_evidence_in_the_inventory(self):
        bad = mech()
        del bad["steps"][0]["evidence"]
        self.assertIn("needs the evidence lines", " ".join(mechanism_errors(bad, FILES)))
        bad = mech()
        bad["steps"][0]["evidence"] = [{"file": "not/there.py", "line": 3}]
        self.assertTrue(mechanism_errors(bad, FILES))
        self.assertEqual(mechanism_errors(mech(), FILES), [])

    def test_the_overall_account_is_a_few_sentences_and_each_step_is_said_once(self):
        self.assertTrue(mechanism_errors(mech(overall=["One."]), FILES))
        self.assertTrue(mechanism_errors(mech(overall=["One.", "Two."]), FILES), "three to six, as the briefs say")
        self.assertTrue(mechanism_errors(mech(overall=["S."] * 7), FILES))
        two = mech()
        two["steps"] = two["steps"] * 2
        self.assertIn("twice", " ".join(mechanism_errors(two, FILES)))

    def test_a_ruled_out_finding_has_no_mechanism_and_no_secret_goes_in(self):
        self.assertTrue(check_verdict(verdict("F-0123456789", "rejected", mechanism=mech()), None, FILES))
        leaky = mech(overall=["The key is AKIAABCDEFGHIJKLMNOP here.", "Two.", "Three."])
        self.assertIn("secret", " ".join(check_verdict(verdict("F-0123456789", mechanism=leaky), None, FILES)))

    def test_the_explain_schema_shares_the_verdict_schemas_mechanism(self):
        v, e = (read_json(SCHEMA / f"{n}.schema.json") for n in ("verdict", "explain"))
        self.assertEqual(v["$defs"], e["$defs"])
        rec = {"schema": "statemap.explain/1", "finding": "F-0123456789", "mechanism": mech(), "explainer": "t"}
        self.assertEqual(check_explain(rec, {"F-0123456789"}, FILES), [])
        self.assertTrue(check_explain(rec, {"F-0123456789"}, FILES, ruled_out={"F-0123456789"}))


class Pipeline(unittest.TestCase):
    """Verdicts store the mechanism; an explain brief and its records round-trip; the report shows it."""

    @classmethod
    def setUpClass(cls):
        cls.out = gold_out()
        cls.src = cls.out / "shop.statemap.json"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def findings(self):
        return read_json(self.src)["findings"]

    def by_check(self, check):
        return [f for f in self.findings() if f["check"] == check]

    def write(self, folder, name, rec):
        (self.out / folder).mkdir(exist_ok=True)
        (self.out / folder / name).write_text(json.dumps(rec))

    def test_1_verdicts_store_it_and_the_report_says_it_was_checked(self):
        esc = self.by_check("privilege-escalation")[0]
        self.write("verdicts", f"{esc['id']}.json", verdict(esc["id"], mechanism=mech()))
        self.assertEqual(run(self.out, "verdicts"), 0)
        f = next(x for x in self.findings() if x["id"] == esc["id"])
        self.assertEqual(f["verdict_mechanism"]["source"], "verified")
        model = read_json(self.src)
        m = plain.mechanism(f, model)
        self.assertEqual(m["source"], "verified")
        self.assertEqual(m["overall"][0], mech()["overall"][0])
        by = {s["step"]: s for s in m["steps"]}
        self.assertEqual(by[2]["source"], "verified")
        self.assertEqual(by[1]["source"], "model", "a step the verifier left out is worded from the model")
        self.assertEqual(run(self.out, "analyse"), 0)  # carried over a re-run
        self.assertIn("verdict_mechanism", next(x for x in self.findings() if x["id"] == esc["id"]))

    def test_2_an_explain_brief_and_its_records_round_trip(self):
        bypass = self.by_check("auth-bypass-path")[0]
        self.write("verdicts", f"{bypass['id']}.json", verdict(bypass["id"]))
        self.assertEqual(run(self.out, "verdicts"), 0)
        self.assertEqual(run(self.out, "brief", "explain", "1"), 0)
        brief = (self.out / "briefs" / "explain-01.md").read_text()
        self.assertIn(bypass["id"], brief)
        self.assertIn("Path steps, as the report numbers them", brief)
        self.assertIn("validate --explanations", brief)
        self.assertNotIn("{{", brief)
        rec = {"schema": "statemap.explain/1", "finding": bypass["id"], "explainer": "test",
               "mechanism": mech(steps=[dict(mech()["steps"][0], step=1, gap="missing", mark="no sign-in check here")])}
        self.write("explanations", f"{bypass['id']}.json", rec)
        self.assertEqual(run(self.out, "validate", "--explanations"), 0)
        self.assertEqual(run(self.out, "explanations"), 0)
        f = next(x for x in self.findings() if x["id"] == bypass["id"])
        self.assertEqual(f["verdict_mechanism"]["source"], "explained")
        self.assertEqual(f["status"], "confirmed", "explaining never changes the ruling")
        self.assertTrue((self.out / "explanations" / "applied" / f"{bypass['id']}.json").exists())
        self.write("explanations", "bad.json", dict(rec, finding="F-ffffffffff"))
        self.assertEqual(run(self.out, "validate", "--explanations"), 1)
        self.assertEqual(run(self.out, "explanations"), 1, "a record for no finding is refused")

    def test_3_the_report_has_how_this_happens_with_scripting_off(self):
        self.assertEqual(run(self.out, "render"), 0)
        page = (self.out / "shop.report.html").read_text()
        esc = self.by_check("privilege-escalation")[0]
        card = page[page.index(f'id="{esc["id"]}"'):]
        card = card[:card.index("</article>")]
        how = re.search(r'<details class="how" id="how-[^"]+"><summary>How this happens</summary>(.*?)</details>', card, re.S)
        self.assertTrue(how, "collapsed: no open attribute, so it reads and prints without the script")
        self.assertIn("checked against the code", how.group(1))
        # The verifier wrote only the gap step: the label says which steps are still the model's, and each says so.
        self.assertRegex(how.group(1), r'<p class="how-src muted">The overview is checked against the code; step 1 is '
                                       r'from the model, not yet checked against the code\.</p>')
        steps = re.findall(r'<li id="how-[^"]+-(\d+)"[^>]*>(.*?)</li>', how.group(1), re.S)
        own = {n: "This step is from the model, not yet checked against the code." in body for n, body in steps}
        self.assertEqual(own, {"1": True, "2": False})
        self.assertNotIn("Worded", page)
        self.assertIn("<h6>Overview</h6>", how.group(1))
        self.assertIn('class="ev"', how.group(1), "the step's evidence links")
        taint = self.by_check("taint-to-sink")[0]
        card = page[page.index(f'id="{taint["id"]}"'):]
        self.assertIn("from the model, not yet checked against the code", card[:card.index("</article>")])
        self.assertEqual(len(re.findall(r"<script(?![^>]*application/json)", page)), 1, "one executable script")
        data = json.loads(re.search(r'<script type="application/json" id="sm-data">(.*?)</script>', page, re.S).group(1))
        m = data["findings"][esc["id"]]["mech"]
        self.assertTrue(m["o"] and m["steps"]["2"]["line"].startswith("Check too weak"))
        self.assertTrue(m["src"].startswith("The overview is checked against the code; step 1"))
        self.assertEqual((m["steps"]["1"]["own"], m["steps"]["2"]["own"]), (False, True))
        self.assertEqual(m["steps"]["1"]["src"], "This step is from the model, not yet checked against the code.")

    def test_4_explanations_only_for_kept_findings_and_only_for_steps_on_the_path(self):
        cand = next(x for x in self.findings() if x.get("status", "candidate") == "candidate"
                    and x["check"] == "auth-bypass-path")
        rec = {"schema": "statemap.explain/1", "finding": cand["id"], "explainer": "test", "mechanism": mech()}
        self.write("explanations", "cand.json", rec)
        self.assertEqual(run(self.out, "explanations"), 1, "a finding no verifier has looked at gets no checked account")
        self.assertNotIn("verdict_mechanism", next(x for x in self.findings() if x["id"] == cand["id"]))
        (self.out / "explanations" / "cand.json").rename(self.out / "cand.refused")
        self.write("verdicts", f"{cand['id']}.json", verdict(cand["id"]))
        self.assertEqual(run(self.out, "verdicts"), 0)
        far = mech(steps=[dict(mech()["steps"][0], step=9)])
        self.write("explanations", "far.json", dict(rec, mechanism=far))
        self.assertEqual(run(self.out, "explanations"), 1, "step 9 is not on a two-step path")
        (self.out / "explanations" / "far.json").rename(self.out / "far.refused")
        esc = self.by_check("privilege-escalation")[0]
        self.write("verdicts", f"{esc['id']}.2.json", verdict(esc["id"], verifier="second", mechanism=far))
        self.assertEqual(run(self.out, "verdicts"), 0, "the ruling stands; the stray step is left out")
        f = next(x for x in self.findings() if x["id"] == esc["id"])
        self.assertEqual([s["step"] for s in f["verdict_mechanism"]["steps"]], [2])


class FromTheModel(unittest.TestCase):
    """The deterministic account: for every check with a path, a few sentences and one record per step, never a
    claim about the code."""

    @classmethod
    def setUpClass(cls):
        out = gold_out()
        cls.model = read_json(out / "shop.statemap.json")
        shutil.rmtree(out, ignore_errors=True)

    def test_every_finding_gets_an_account_from_the_model(self):
        seen = set()
        for f in self.model["findings"]:
            m = plain.model_mechanism(f, self.model)
            walk = plain.walk_for_finding(f, self.model, plain.plain_finding(f, self.model)["what"])
            self.assertEqual(m["source"], "model")
            self.assertTrue(3 <= len(m["overall"]) <= 6, f["check"])
            self.assertLessEqual(len(m["steps"]), len(walk))
            if any(st.get("n") for st in walk):
                seen.add(f["check"])
                self.assertTrue(m["steps"], f["check"])
            for s in m["steps"]:
                self.assertIn(s["gap"], plain.GAP_KINDS)
                self.assertLessEqual(len(s.get("mark", "")), plain.MARK_MAX)
            for text in plain.mechanism_text(m):
                self.assertNotRegex(text, r"(?i)\bthe code (checks|does|sets|calls|has|lets)\b", f["check"])
                self.assertNotRegex(text, r"F-[0-9a-f]{10}")
        self.assertTrue({"privilege-escalation", "auth-bypass-path", "taint-to-sink"} <= seen)

    def test_a_bypass_says_only_what_this_path_shows(self):
        model = copy.deepcopy(self.model)
        f = next(x for x in model["findings"] if x["check"] == "auth-bypass-path")
        mid, _, tid = f["path"][0].partition("#")
        m = next(x for x in model["machines"] if x["id"] == mid)
        t = next(x for x in m["transitions"] if x["id"] == tid)
        t["auth"] = ["user"]  # a lower-level check on the path
        m["transitions"].append(dict(t, id="checked_way_in", event="OTHER /way", auth=["admin"]))  # a checked move in
        text = " ".join(plain.model_mechanism(f, model)["overall"])
        self.assertIn("no move on this path asks for it", text)
        self.assertNotIn("no move into it asks", text)
        self.assertNotIn("open all the way", text, "the path has a check: it is not open all the way")
        self.assertIn("anyone who can pass a check for", text)
        self.assertIn("This path asks for “user” at most, which is less than the “admin” the stage needs.", text)
        plain_f = next(x for x in self.model["findings"] if x["id"] == f["id"])
        self.assertIn("open all the way", " ".join(plain.model_mechanism(plain_f, self.model)["overall"]),
                      "with no check at all, it is")

    def test_a_closing_result_and_overlapping_conditions_have_their_own_lines(self):
        for f in self.model["findings"]:
            m = plain.model_mechanism(f, self.model)
            lines = [mech_line(s) for s in m["steps"]]
            self.assertEqual(len(lines), len(set(lines)), f"{f['check']}: no two steps say the same line")
            if f["check"] == "nondeterministic-transition":
                last = m["steps"][-1]
                self.assertEqual(last["gap"], "none", "an overlap between conditions is not a check")
                self.assertTrue(mech_line(last).startswith("Conditions overlap: "))
            if f["check"] in ("auth-bypass-path", "taint-to-sink"):
                self.assertTrue(mech_line(m["steps"][-1]).startswith("The result: "))

    def test_a_reopened_finding_goes_back_to_the_models_account(self):
        model = copy.deepcopy(self.model)
        f = next(x for x in model["findings"] if x["check"] == "privilege-escalation")
        f.update(status="fixed", verdict_mechanism=dict(mech(), source="verified", by="t"),
                 verdict_hashes={"shop/api/routes.py": "old"})
        checks.analyse(model)
        again = next(x for x in model["findings"] if x["id"] == f["id"])
        self.assertEqual(again["status"], "reopened")
        self.assertNotIn("verdict_mechanism", again, "read from the code before the fix changed it")
        # An explainer's account is kept through a new verdict only while the lines it was read from are unchanged.
        g = {"status": "confirmed", "verdict_mechanism": dict(mech(), source="explained"),
             "verdict_hashes": {"shop/api/routes.py": "same"}}
        cli._keep_mechanism(g, [verdict("F-0123456789")], {"shop/api/routes.py": "same"})
        self.assertIn("verdict_mechanism", g)
        cli._keep_mechanism(g, [verdict("F-0123456789")], {"shop/api/routes.py": "changed"})
        self.assertNotIn("verdict_mechanism", g)

    def test_escalation_says_it_is_a_feature_not_access_left_behind(self):
        f = next(x for x in self.model["findings"] if x["check"] == "privilege-escalation")
        m = plain.model_mechanism(f, self.model)
        text = " ".join(m["overall"])
        self.assertIn("feature", text)
        self.assertIn("not “admin” access left behind", text)
        gap = [s for s in m["steps"] if s["gap"] != "none"]
        self.assertTrue(gap and gap[-1]["mark"])
        self.assertEqual(plain.SOURCE_WORDS["model"], "from the model, not yet checked against the code")


MECH_FLOW = STANDIN + r"""
var bar = null, overviews = [], opened = 0, out = {};
function fb(name) { var hit = null; bar.walk(function (c) { if (c.getAttribute && c.getAttribute('data-fb') === name) { hit = c; } }); return hit; }
function card() { return document.querySelector('.smv-flow-card'); }
var trigger = new El('button'); document.body.appendChild(trigger);
var M = { '1': { line: 'What lets it happen: the sign-in.', happens: 'Signs in.', lets: 'The sign-in.', stop: 'Nothing.', gap: 'none', gapw: '',
                 q: '', a: '', mark: '', src: 'from the model', ev: [] },
          '2': { line: 'Check too weak: checks user only', happens: 'Becomes admin.', lets: 'The route.', stop: 'An admin check.', gap: 'weak',
                 gapw: 'Check too weak', q: 'Why?', a: 'Only signed-in.', mark: 'checks user only', src: 'checked against the code',
                 ev: [{ t: 'a.py:3', h: 'file:///a.py#3' }, { t: 'a.py:9', h: 'file:///a.py#9' }] } };
window.SMV.flow({ title: 't', trigger: trigger, steps: [{ n: 1, caption: 'Step 1. one' }, { n: 2, caption: 'two', problem: true }],
  hostFor: function () { return null; }, show: function () {}, explain: function () {}, clear: function () {},
  mech: function (i) { return M[String(i + 1)] || null; }, overview: function (t) { overviews.push(t.getAttribute('data-fb')); },
  opened: function () { opened++; } });
bar = document.querySelector('.smv-flow');
function vis(n) { var b = fb(n); return !!b && !b.hidden; }
out.start = { why: vis('why'), ov: fb('overview').getAttribute('aria-pressed'), sbs: fb('stepwise').getAttribute('aria-pressed'),
              mline: vis('mline'), whyLabel: fb('why').getAttribute('aria-label'), whyTip: fb('why').getAttribute('data-tip') };
fb('why').click();
out.overviews = overviews.slice();
fb('stepwise').click();
out.step = { ov: fb('overview').getAttribute('aria-pressed'), sbs: fb('stepwise').getAttribute('aria-pressed'), mline: vis('mline'),
             line: fb('mline').textContent, expanded: fb('mline').getAttribute('aria-expanded'), card: !card().hidden,
             text: card().textContent, opened: opened, active: window.SMV.flowActive() };
key('ArrowRight');
out.step2 = { line: fb('mline').textContent, card: !card().hidden, text: card().textContent, label: fb('mline').getAttribute('aria-label') };
key('Escape');
out.esc1 = { card: !card().hidden, expanded: fb('mline').getAttribute('aria-expanded'), active: window.SMV.flowActive(),
             focus: document.activeElement === fb('mline') };
fb('mline').click();
out.reopened = !card().hidden;
fb('overview').click();
out.overview = { ov: fb('overview').getAttribute('aria-pressed'), mline: vis('mline'), card: !card().hidden, overviews: overviews.slice() };
window.SMV.flowTo(1, true);
out.flowTo = { line: fb('mline').textContent, card: !card().hidden };
key('Escape'); key('Escape');
out.stopped = !window.SMV.flowActive();
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "needs node to play a flow")
class InTheStepBar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        done = subprocess.run([NODE, "-e", MECH_FLOW, str(VIEWER), "normal"], capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.r = json.loads(done.stdout)

    def test_the_whole_flow_offers_why_and_the_overview_is_chosen(self):
        s = self.r["start"]
        self.assertTrue(s["why"])
        self.assertEqual((s["ov"], s["sbs"]), ("true", "false"))
        self.assertFalse(s["mline"], "no step's line in the whole flow")
        self.assertEqual(s["whyLabel"], s["whyTip"], "named and with a quick tooltip")
        self.assertEqual(self.r["overviews"], ["why"])

    def test_step_by_step_shows_the_line_and_opens_the_full_account_in_place(self):
        s = self.r["step"]
        self.assertEqual((s["ov"], s["sbs"]), ("false", "true"))
        self.assertTrue(s["mline"] and s["card"] and s["active"])
        self.assertEqual(s["expanded"], "true")
        self.assertEqual(s["line"], "What lets it happen: the sign-in.")
        self.assertIn("What lets it happen", s["text"])
        self.assertEqual(s["opened"], 1, "the issue card's own account opens too")
        s2 = self.r["step2"]
        self.assertEqual(s2["line"], "Check too weak: checks user only")
        self.assertTrue(s2["card"], "the open account follows the step")
        self.assertIn("What should have stopped it (check too weak)", s2["text"])
        self.assertIn("a.py:3", s2["text"])
        self.assertIn("Press for how this step happens", s2["label"])

    def test_escape_closes_the_account_first_then_the_flow(self):
        self.assertEqual(self.r["esc1"], {"card": False, "expanded": "false", "active": True, "focus": True})
        self.assertTrue(self.r["reopened"])
        self.assertEqual(self.r["overview"]["ov"], "true")
        self.assertFalse(self.r["overview"]["mline"])
        self.assertEqual(self.r["overview"]["overviews"], ["why", "overview"])
        self.assertTrue(self.r["flowTo"]["card"])
        self.assertTrue(self.r["stopped"])

    def test_the_viewer_never_says_loop(self):
        for src in (VIEWER, VIEWER.with_name("viewer.css")):
            self.assertNotRegex(src.read_text(), r"(?i)loop")


NOTE_HARNESS = r"""
global.window = {};
global.document = { readyState: 'complete', querySelectorAll: function () { return []; },
  createElement: function () { return { getContext: function () { return { font: '', measureText: function (t) { return { width: t.length * 7 }; } }; } }; } };
require(process.argv[process.argv.length - 1]);
var all = JSON.parse(require('fs').readFileSync(0, 'utf8')), res = {};
var TEXTS = ['no admin check here', 'checks signed-in only'];
Object.keys(all).forEach(function (name) {
  var g = all[name], out = {};
  ['LR', 'TB'].forEach(function (dir) {
    ['full', 'numbers'].forEach(function (labels) {
      var L = window.SMV.layout(g, { dir: dir, labels: labels }), notes = [];
      var ns = {};
      g.edges.forEach(function (e) { if (e.n) { ns[e.n] = 1; } });
      Object.keys(ns).forEach(function (n) {
        TEXTS.forEach(function (t) {
          var w = t.length * 7 + 2 * window.SMV.NOTE.pad, r = window.SMV.notePlace(L, +n, w, window.SMV.NOTE.h);
          notes.push({ n: +n, text: t, r: r });
        });
      });
      out[dir + '/' + labels] = notes;
    });
  });
  res[name] = out;
});
process.stdout.write(JSON.stringify(res));
"""


@unittest.skipUnless(NODE, "needs node to lay out the drawings")
class NoteBesideTheLine(unittest.TestCase):
    """The note ("no admin check here") in every real drawing, beside every path, both ways and with words or numbers:
    in clear space, beside its own line, on the canvas, or not drawn at all."""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "tests/fixtures/viewer_drawings.json").read_text())
        cls.lays = vg.lay_out(cls.data)
        done = subprocess.run([NODE, "-e", NOTE_HARNESS, str(VIEWER)], input=json.dumps(cls.data), capture_output=True,
                              text=True, timeout=600)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.notes = json.loads(done.stdout)

    @staticmethod
    def own(line_id, n):
        m = re.match(r"path ([\d+]+)", line_id)
        return bool(m) and n in {int(x) for x in m.group(1).split("+")}

    def test_a_note_never_overlaps_anything_and_sits_beside_its_own_line(self):
        placed = total = 0
        for name, modes in self.notes.items():
            for mode, notes in modes.items():
                geo = self.lays[name][mode]
                for nt in notes:
                    total += 1
                    r = nt["r"]
                    if not r:
                        continue
                    placed += 1
                    where = f"{name} {mode} path {nt['n']} {nt['text']!r}"
                    self.assertTrue(r["x"] >= 0 and r["y"] >= 0 and r["x"] + r["w"] <= geo["w"] and r["y"] + r["h"] <= geo["h"], where)
                    for s in geo["shapes"]:
                        self.assertGreaterEqual(vg.dist_shape_rect(s, r), vg.CLEAR, f"{where}: {s['id']}")
                    for w in geo["words"]:
                        self.assertGreaterEqual(vg.rect_gap(w, r), vg.CLEAR, f"{where}: {w['id']}")
                    near = []
                    for ln in geo["lines"]:
                        for p, q in zip(ln["pts"], ln["pts"][1:]):
                            d = vg.seg_rect(p, q, r)
                            self.assertGreaterEqual(d, vg.CLEAR, f"{where}: {ln['id']}")
                            if self.own(ln["id"], nt["n"]):
                                near.append(d)
                    self.assertTrue(near and min(near) <= vg.OWN_REACH, f"{where}: not beside its own line")
        self.assertGreater(placed, total * 0.5, "most paths have room for a note; where none has, the step bar says it")


if __name__ == "__main__":
    unittest.main()
