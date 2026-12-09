#!/usr/bin/env python3
"""Score `statemap plan status --json` against expected.json. Usage: score_plans.py STATUS.json MODEL.json"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    status = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    model = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    plans = {p["id"]: p for p in status["plans"]}
    bad = []
    for pid, exp in expected["plans"].items():
        p = plans.get(pid)
        if p is None:
            bad.append(f"{pid}: not evaluated")
            continue
        ms = p["milestones"]
        checks = sorted({f["check"] for f in p["design_findings"]})
        if checks != sorted(exp["design_checks"]):
            bad.append(f"{pid}: design checks {checks}, expected {sorted(exp['design_checks'])}")
        if "milestones" in exp and len(ms) != exp["milestones"]:
            bad.append(f"{pid}: {len(ms)} milestone(s), expected {exp['milestones']}")
        if "statuses" in exp and [m["status"] for m in ms] != exp["statuses"]:
            bad.append(f"{pid}: milestone statuses {[m['status'] for m in ms]}, expected {exp['statuses']}")
        if "confidence" in exp and [m["confidence"] for m in ms] != exp["confidence"]:
            bad.append(f"{pid}: confidence {[m['confidence'] for m in ms]}, expected {exp['confidence']}")
        for n, caps in exp.get("moves_to_met", {}).items():
            for m in ms:
                got = m["moves_to_met"]
                want = caps if str(m["n"]) == n else []
                if sorted(got) != sorted(want):
                    bad.append(f"{pid}: milestone {m['n']} moves {got} to met, expected {want}")
        if "blocked_at" in exp:
            first = next((m["n"] for m in ms if m["status"] == "blocked"), None)
            if first != exp["blocked_at"]:
                bad.append(f"{pid}: first blocked milestone {first}, expected {exp['blocked_at']}")
    real = sorted(f["check"] for f in model["findings"])
    if real != sorted(expected["real_findings"]):
        bad.append(f"the real model's findings changed: {real}")
    if any(f["category"] == "design" for f in model["findings"]):
        bad.append("a design finding reached the real model's findings")
    for line in bad:
        print(f"FAIL  {line}")
    print("plans: " + ("all as expected" if not bad else f"{len(bad)} problem(s)"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
