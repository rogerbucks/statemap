"""The fifth live run: deployment context, measured on both deployment fixtures without their gold fragments.

What was run. A model read each fixture the way a subagent would: from the briefs `statemap brief extract` writes, the
redacted copies of the deployment files under `<out>/deploy/`, the code, the deployment guide and the schema. It wrote
its own fragments (no gold fragment was in the output folder), `validate` refused what it refused, the model was
built, the checks run, and a verifier model read the config lines and the code lines of every finding and wrote a
verdict with `sides_read`. The recorded fragments and verdicts are in `tests/fixtures/live_run_5/<fixture>/`.

What this is and is not. The reader was one in-session model that had also written the gold fragments, not an
independent subagent, and each fixture was read once. Treat the recall as an upper bound for extraction and the
verification as a single reader's ruling. It is not a measure on any real repo: both fixtures are invented, and no
real repo or network was touched.

This file replays the recorded run through the deterministic half (validate, build, analyse, verdicts, eval), so a
change to the join, the checks or the validator that would have changed the recorded result fails here. It also
pins what the run found out, each as a regression test:

- extraction errors the validator caught (a quote copied from the redacted copy, a port that is not in the quote);
- a validator false positive the Terraform fixture met (`route_key` read as a secret name);
- a scoring gap (an expected file keyed by the gold ids cannot score a reader that names its own exposures);
- a reading choice that made extra findings (every route of a module meant for staff was read as needing admin).

If a fixture file changes, the recorded fragments go stale on purpose: re-run the live reading and re-record.
"""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run  # noqa: F401  (helpers puts the scripts on sys.path)
from smlib.util import read_json

FIXTURES = ROOT / "evals" / "fixtures"
RECORDED = Path(__file__).resolve().parent / "fixtures" / "live_run_5"

# The planted defects, as the reader named them (check, part of the subject) -> the verifier's ruling.
PLANTED = {
    "edge": {
        ("dx-exposed-privileged-route", "GET /admin/export"): "confirmed",
        ("dx-unmatched-exposure", "nginx-legacy"): "confirmed",
        ("dx-internal-published", "compose-prod-db"): "confirmed",
        ("dx-debug-in-prod", "APP_DEBUG@docker-compose.prod.yml"): "confirmed",
        ("dx-ops-endpoint-exposed", "GET /metrics"): "confirmed",
        ("dx-edge-auth-bypass", "GET /api/whoami"): "confirmed",
        ("dx-forwarded-identity-spoofable", "GET /api/whoami"): "confirmed",
        ("dx-tls-off", "nginx-listen-80"): "uncertain",  # a TLS end in front could settle it
    },
    "cluster": {
        ("dx-exposed-privileged-route", "GET /admin/export"): "confirmed",
        ("dx-internal-published", "k8s-svc-ledger-db"): "confirmed",
        ("dx-debug-in-prod", "LEDGER_DEBUG@charts/ledger/values-prod.yaml"): "confirmed",
        ("dx-ops-endpoint-exposed", "GET /admin/vars"): "confirmed",
        ("dx-tls-off", "tf-listener-plain"): "confirmed",
        ("dx-env-divergence", "helm-prod-ingress"): "uncertain",  # a chart's values are partly known: capped
        ("dx-env-divergence", "API_DOCS@charts/ledger/values-prod.yaml"): "uncertain",  # no code reads the key
        ("dx-unmatched-exposure", "chart-ingress-reports"): "uncertain",  # an unrendered template: a coverage note
    },
}
# Every other finding of the run, and what became of it.
OTHERS = {
    "edge": {("auth-bypass-path", "export_users"): "confirmed",  # the same hole the planted check names, from the code side
             ("secret-in-code", ".env.example:3"): "rejected", ("secret-in-code", ".env.example:4"): "rejected",
             ("dx-unmatched-exposure", "ingress-reports"): "uncertain"},
    "cluster": {("auth-bypass-path", "export_entries"): "confirmed", ("auth-bypass-path", "show_vars"): "confirmed",
                ("auth-bypass-path", "stats"): "rejected",  # Caddy basic auth is the only way in
                ("dx-exposed-privileged-route", "GET /admin/vars"): "confirmed"},  # every route of the staff module read as admin
}
# What each error of the run was, by the half of the tool it belongs to.
ERROR_CLASSES = {
    "extraction": [
        "caddy-stats quote copied from the redacted copy (`<redacted>`): refused by validate, then fixed",
        "two quotes with a port that is not in them (traefik, caddy): refused by validate, then fixed",
        "every /admin route read as needing the admin right: three extra auth-bypass-path findings and one extra "
        "dx-exposed-privileged-route, all but the Caddy-protected one confirmed true",
    ],
    "join": [],
    "verifier": [],
    "validator": ["`route_key` held to be a secret name: refused a Terraform gateway quote (fixed: a short allowlist)"],
    "scoring": ["expected files named gold exposure ids and machine ids: a live reader could not be scored (fixed: file and line selectors)"],
}


def expected_for(name):
    """The expected file a live reader is scored against: line selectors only where the reader names its own things.
    The gold run keeps the stricter file, which needs the subject and the lines both."""
    live = RECORDED / name / "expected.live.json"
    return live if live.exists() else FIXTURES / name / "expected.json"


def replay(name):
    out = Path(tempfile.mkdtemp(prefix=f"statemap-live5-{name}-"))
    assert run(out, "init", str(FIXTURES / name / "repo"), "--name", name, "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    shutil.copytree(RECORDED / name / "fragments", out / "fragments", dirs_exist_ok=True)
    assert run(out, "validate") == 0, "a recorded live fragment no longer validates"
    assert run(out, "build") == 0
    assert run(out, "analyse") == 0
    (out / "verdicts").mkdir()
    for v in (RECORDED / name / "verdicts").glob("*.json"):
        shutil.copy(v, out / "verdicts" / v.name)
    assert run(out, "verdicts") == 0
    return out, read_json(out / f"{name}.statemap.json")


def status_of(model, check, part):
    got = [f for f in model["findings"] if f["check"] == check and part in f["subject"]]
    assert len(got) == 1, (check, part, [f["subject"] for f in got])
    return got[0]["status"]


class LiveRun(unittest.TestCase):
    runs: dict = {}

    @classmethod
    def setUpClass(cls):
        for name in ("edge", "cluster"):
            cls.runs[name] = replay(name)

    @classmethod
    def tearDownClass(cls):
        for out, _ in cls.runs.values():
            shutil.rmtree(out, ignore_errors=True)

    def test_the_recorded_fragments_are_for_the_fixtures_as_they_are(self):
        for name in ("edge", "cluster"):
            for frag in (RECORDED / name / "fragments").glob("*.json"):
                data = read_json(frag)
                path = FIXTURES / name / "repo" / data["file"]
                self.assertEqual(data["sha256"], hashlib.sha256(path.read_bytes()).hexdigest(),
                                 f"{name}/{data['file']} changed: re-run the live reading and re-record it")

    def test_no_gold_fragment_was_used(self):
        for name in ("edge", "cluster"):
            for frag in (RECORDED / name / "fragments").glob("*.json"):
                self.assertNotIn("gold", read_json(frag)["extractor"])

    def test_every_planted_defect_was_raised(self):
        for name, (out, _model) in self.runs.items():
            self.assertEqual(run(out, "eval", str(expected_for(name))), 0, name)

    def test_every_planted_defect_was_raised_and_the_recall_is_computed_from_the_expected_files(self):
        raised = total = 0
        for name, planted in PLANTED.items():
            model = self.runs[name][1]
            exp = read_json(expected_for(name))
            # the hand-written list of what the reader named must be as long as the expected file's must_find
            self.assertEqual(len(planted), len(exp["must_find"]), name)
            for (check, part) in planted:
                self.assertNotEqual(status_of(model, check, part), "rejected", (name, check, part))
                raised += 1
            total += len(exp["must_find"])
        self.assertEqual(raised, total)
        # The first live run raised 22 of 23 planted defects (0.96).
        self.assertGreaterEqual(raised / total, 22 / 23)

    def test_what_the_verifier_confirmed_against_what_was_raised(self):
        confirmed = 0
        for name, planted in PLANTED.items():
            model = self.runs[name][1]
            for (check, part), want in planted.items():
                self.assertEqual(status_of(model, check, part), want, (name, check, part))
                confirmed += want == "confirmed"
        # 12 of 16 confirmed, 4 uncertain, 0 rejected. The first run confirmed 20 of 23 (0.87); the gap here is the
        # four the verifier could not settle from the repo, each for a reason that is the check's design.
        self.assertEqual(confirmed, 12)

    def test_the_other_findings_were_ruled_as_recorded(self):
        for name, others in OTHERS.items():
            model = self.runs[name][1]
            for (check, part), want in others.items():
                self.assertEqual(status_of(model, check, part), want, (name, check, part))
            seen = {(f["check"], f["subject"]) for f in model["findings"]}
            named = {(c, s) for (c, s) in seen if any(c == pc and p in s for (pc, p) in list(PLANTED[name]) + list(others))}
            self.assertEqual(sorted(seen - named), [], f"{name}: a finding nobody classed")

    def test_no_negative_control_became_a_finding_of_any_status_but_rejected(self):
        for name, (_out, model) in self.runs.items():
            exp = read_json(FIXTURES / name / "expected.json")
            for ctl in exp["must_not_find"]:
                for f in model["findings"]:
                    if f["check"] not in ctl["check"].split("|") or f["status"] == "rejected":
                        continue
                    sel = [bool(ctl.get("subject_contains")), bool(ctl.get("evidence_file"))]
                    hit = [
                        not sel[0] or any(k.lower() in (f["subject"] + " " + f["message"]).lower() for k in ctl["subject_contains"].split("|")),
                        not sel[1] or any(
                            ctl["evidence_file"] in (e.get("file") or "")
                            and (ctl.get("evidence_line") is None
                                 or e.get("line", 0) <= ctl["evidence_line"] <= (e.get("end_line") or e.get("line", 0)))
                            for e in f.get("evidence") or []),
                    ]
                    self.assertFalse(any(sel) and all(hit), (name, ctl, f["subject"], f["status"]))

    def test_the_join_made_every_expected_match_and_no_verifier_disagreed(self):
        for name, (_out, model) in self.runs.items():
            exp = read_json(FIXTURES / name / "expected.json")
            recs = model["exposure_join"]["exposures"]
            from smlib import cli
            for e in exp["reached"]:
                rec = cli._find_exposure(recs, e)
                self.assertIsNotNone(rec, (name, e))
                self.assertEqual({m["route"]: m["quality"] for m in rec["matches"]}.get(e["route"]), e["quality"], (name, e))
            for e in exp["not_reached"]:
                rec = cli._find_exposure(recs, e)
                self.assertIsNotNone(rec, (name, e))
                self.assertEqual(rec["matches"], [], (name, e))
            self.assertFalse([f for f in model["findings"] if f.get("disagreement")])

    def test_a_confirmed_deployment_finding_has_both_sides_and_the_cap_held(self):
        for name, (_out, model) in self.runs.items():
            for f in model["findings"]:
                if f["category"] == "deployment" and f["status"] == "confirmed":
                    self.assertEqual({e.get("side") for e in f["verdict_evidence"]} >= {"config", "code"}, True, (name, f["subject"]))
                    self.assertNotEqual(f.get("max_status"), "uncertain", (name, f["subject"]))

    def test_the_recorded_errors_are_classed_and_the_join_and_the_verifier_made_none(self):
        self.assertEqual(ERROR_CLASSES["join"], [])
        self.assertEqual(ERROR_CLASSES["verifier"], [])
        self.assertEqual(sorted(ERROR_CLASSES), ["extraction", "join", "scoring", "validator", "verifier"])

    def test_the_recorded_run_has_no_secret_value(self):
        from smlib import validate
        for path in RECORDED.rglob("*"):
            if path.is_file():
                self.assertEqual(validate.secret_hits(json.loads(path.read_text(encoding="utf-8"))), [], str(path))


if __name__ == "__main__":
    unittest.main()
