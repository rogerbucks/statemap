#!/usr/bin/env python3
"""Write the gold fragment for the expenses fixture: a perfect extraction of one procedure.

Planted gaps in repo/policies/expenses.md, and the check that should find each:

- auto-approval under £50 reaches `approved` (needs a manager) with no manager: auth-bypass-path
- the five-day approval deadline has no step for when it passes: wait-without-timeout
- rejected claims are returned with no way to resubmit: dead-end-state
- a queried claim waits for an answer that no step receives: dead-end-state
- "up to £5,000 are paid" and "over £1,000 need the finance director" overlap: nondeterministic-transition
- Finance waits for a Payroll batch nothing in the procedures sends: orphan-consume

Run it after editing anything under repo/; the tests fail on stale hashes.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOC = "policies/expenses.md"


def E(line, end=None, section=None):
    e = {"file": DOC, "line": line}
    if end:
        e["end_line"] = end
    if section:
        e["section"] = section
    return [e]


def S(sid, kind="normal", ev=None, **kw):
    return {"id": sid, "kind": kind, **kw, "evidence": ev or []}


def T(tid, frm, to, event, ev, **kw):
    return {"id": tid, "from": frm, "to": to, "event": event, "source": "observed", "confidence": "high",
            "evidence": ev, **kw}


AMOUNT = "claim.amount"
claim = {
    "id": "policies.expenses:Claim", "layer": "workflow", "kind": "entity", "initial": ["draft"],
    "states": [
        S("draft", "initial", E(7, section="Submitting a claim")),
        S("awaiting_approval", "wait", E(8, section="Submitting a claim"), has_timeout=False),
        S("approved", "normal", E(12, section="Approval"), requires="manager"),
        S("returned", "normal", E(13, section="Approval")),
        S("queried", "wait", E(22, 23, "Questions about a claim")),
        S("awaiting_director", "normal", E(18, section="Large claims")),
        S("director_approved", "normal", E(18, section="Large claims"), requires="finance_director"),
        S("paid", "normal", E(27, section="Payment")),
        S("closed", "terminal", E(29, section="Payment")),
    ],
    "transitions": [
        T("submit", "draft", "awaiting_approval", "submit", E(7, 8, "Submitting a claim"), channel="ui", entry=True,
          auth=["employee"], guard="claim.amount >= 50", guard_expr=[{"var": AMOUNT, "op": ">=", "value": 50}]),
        T("auto_approve", "draft", "approved", "submit", E(14, section="Approval"), channel="ui", entry=True,
          auth=["employee"], guard="claim.amount < 50", guard_expr=[{"var": AMOUNT, "op": "<", "value": 50}]),
        T("approve", "awaiting_approval", "approved", "manager_approve", E(12, section="Approval"), auth=["manager"]),
        T("reject", "awaiting_approval", "returned", "manager_reject", E(12, 13, "Approval"), auth=["manager"]),
        T("query", "awaiting_approval", "queried", "manager_query", E(22, section="Questions about a claim"),
          auth=["manager"]),
        T("pay", "approved", "paid", "payment_run", E(27, section="Payment"),
          guard="claim.amount <= 5000", guard_expr=[{"var": AMOUNT, "op": "<=", "value": 5000}]),
        T("to_director", "approved", "awaiting_director", "payment_run", E(18, section="Large claims"),
          guard="claim.amount > 1000", guard_expr=[{"var": AMOUNT, "op": ">", "value": 1000}]),
        T("director_approve", "awaiting_director", "director_approved", "director_approve",
          E(18, section="Large claims"), auth=["finance_director"]),
        T("pay_large", "director_approved", "paid", "payment_run", E(27, section="Payment")),
        T("close", "paid", "closed", "close", E(29, section="Payment")),
    ],
}
payment_run = {
    "id": "policies.expenses:payment_run", "layer": "workflow", "kind": "workflow", "initial": ["scheduled"],
    "states": [
        S("scheduled", "initial", E(27, section="Payment")),
        S("waiting_for_batch", "wait", E(28, section="Payment")),
        S("paying", "normal", E(28, section="Payment")),
        S("done", "terminal", E(27, section="Payment")),
    ],
    "transitions": [
        T("start", "scheduled", "waiting_for_batch", "next_payment_run", E(27, section="Payment"), channel="cron",
          entry=True),
        T("batch_received", "waiting_for_batch", "paying", "payroll.monthly_batch", E(28, section="Payment"),
          channel="handoff"),
        T("pay_claims", "paying", "done", "pay_approved_claims", E(27, section="Payment")),
    ],
}


def main() -> None:
    path = HERE / "repo" / DOC
    frag = {
        "schema": "statemap.fragment/1", "file": DOC, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "language": "markdown", "extractor": "gold (hand-written)", "component": "root",
        "machines": [claim, payment_run],
        "notes": ["Must: claims over £1,000 are approved by the finance director before payment (line 18)."],
    }
    out = HERE / "gold" / "fragments"
    out.mkdir(parents=True, exist_ok=True)
    (out / "policies__expenses.md.json").write_text(json.dumps(frag, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
