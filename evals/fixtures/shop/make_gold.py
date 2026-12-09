#!/usr/bin/env python3
"""Write the gold fragments for the shop fixture: what a perfect extraction would produce.

The fragments are authored here as data so their sha256 values can be refreshed when the
fixture code changes. Run it after editing anything under repo/; the tests fail on stale hashes.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE / "repo"
OUT = HERE / "gold" / "fragments"


def E(file, line, end=None):
    e = {"file": file, "line": line}
    if end:
        e["end_line"] = end
    return [e]


def S(sid, kind="normal", ev=None, **kw):
    s = {"id": sid, "kind": kind}
    s.update(kw)
    if ev:
        s["evidence"] = ev
    return s


def T(tid, frm, to, event, ev, source="observed", **kw):
    t = {"id": tid, "from": frm, "to": to, "event": event, "source": source, "confidence": "high", "evidence": ev}
    t.update(kw)
    return t


M = "shop/orders/models.py"
SV = "shop/orders/service.py"
FR = "shop/fraud/rules.py"
WK = "shop/payments/worker.py"
TR = "shop/shipping/tracker.py"
RT = "shop/api/routes.py"
CF = "shop/config.py"
CL = "shop/reports/cli.py"
RQ = "shop/reports/request.py"
CO = "shop/reports/collect.py"
NS = "shop/reports/nightly.sh"
ORDER = "shop.orders:Order"
WRITES = ["db:orders"]

FRAGMENTS = {
    M: {
        "component": "orders",
        "machines": [{
            "id": ORDER, "layer": "workflow", "kind": "entity", "name": "Order lifecycle",
            "initial": ["draft"],
            "states": [
                S("draft", "initial", E(M, 6), declared=True),
                S("pending_payment", "normal", E(M, 7), declared=True),
                S("paid", "normal", E(M, 8), declared=True),
                S("shipped", "normal", E(M, 9), declared=True),
                S("delivered", "terminal", E(M, 10), declared=True),
                S("cancelled", "terminal", E(M, 11), declared=True),
                S("on_hold", "normal", E(M, 12), declared=True),
                S("archived", "normal", E(M, 13), declared=True),
            ],
            "transitions": [
                T("checkout", "draft", "pending_payment", "checkout", E(M, 17), "declared"),
                T("payment_succeeded", "pending_payment", "paid", "payment_succeeded", E(M, 18), "declared"),
                T("cancel", "pending_payment", "cancelled", "cancel", E(M, 19), "declared"),
                T("ship", "paid", "shipped", "ship", E(M, 20), "declared"),
                T("hold", "paid", "on_hold", "hold", E(M, 21), "declared"),
                T("deliver", "shipped", "delivered", "deliver", E(M, 22), "declared"),
            ],
        }],
    },
    SV: {
        "component": "orders",
        "refs": [{"symbol": "courier.book", "kind": "call", "evidence": E(SV, 34)}],
        "machines": [{
            "id": ORDER, "layer": "workflow", "kind": "entity",
            "states": [
                S("draft", "initial"), S("pending_payment"), S("paid"), S("shipped"),
                S("cancelled", "terminal"), S("on_hold"),
            ],
            "transitions": [
                T("checkout", "draft", "pending_payment", "service.checkout", E(SV, 14, 16), channel="call",
                  writes=WRITES,
                  emits=[{"event": "payment.requested", "channel": "queue"}]),
                T("payment_succeeded", "pending_payment", "paid", "payment.succeeded", E(SV, 19, 22),
                  channel="queue", writes=WRITES),
                T("cancel", "pending_payment", "cancelled", "cancel", E(SV, 25, 26), writes=WRITES),
                T("hold", "paid", "on_hold", "hold", E(SV, 29, 30), writes=WRITES),
                T("ship", "paid", "shipped", "ship", E(SV, 33, 35), writes=WRITES, can_fail=True,
                  action="courier.book(order)"),
                T("review_hold", "paid", "on_hold", "review", E(SV, 38, 41), channel="signal",
                  guard="order.total > 100", guard_expr=[{"var": "order.total", "op": ">", "value": 100}]),
                T("force_ship", "draft", "shipped", "force_ship", E(SV, 44, 48), writes=WRITES,
                  guard="order.status == DRAFT"),
            ],
        }],
    },
    FR: {
        "component": "fraud",
        "machines": [
            {
                "id": ORDER, "layer": "workflow", "kind": "entity",
                "states": [S("paid"), S("shipped")],
                "transitions": [
                    T("review_autoship", "paid", "shipped", "review", E(FR, 6, 9), channel="signal",
                      guard="order.total >= 50", guard_expr=[{"var": "order.total", "op": ">=", "value": 50}]),
                ],
            },
            {
                "id": "shop.fraud:score", "layer": "code", "kind": "function",
                "initial": ["new"],
                "states": [S("new", "initial", E(FR, 12)), S("low_risk", "terminal", E(FR, 15)),
                           S("high_risk", "terminal", E(FR, 17))],
                "transitions": [
                    T("score_low", "new", "low_risk", "score", E(FR, 14, 15), guard="risk < 0.3",
                      guard_expr=[{"var": "risk", "op": "<", "value": 0.3}]),
                    T("score_high", "new", "high_risk", "score", E(FR, 16, 17), guard="risk >= 0.3",
                      guard_expr=[{"var": "risk", "op": ">=", "value": 0.3}]),
                ],
            },
            {
                # Two rules whose OR hides an overlap: a flat list of comparisons cannot say "or", so only the
                # condition tree lets the check see that EU orders under 50 match both.
                "id": "shop.fraud:route", "layer": "code", "kind": "function",
                "initial": ["new"],
                "states": [S("new", "initial", E(FR, 20), label="an order waiting to be routed"),
                           S("manual_review", "terminal", E(FR, 22), label="sent to a person to check"),
                           S("fast_track", "terminal", E(FR, 24), label="let through quickly")],
                "transitions": [
                    T("to_manual_review", "new", "manual_review", "route", E(FR, 21, 22), label="if the order is big or from the EU",
                      guard='order.total > 100 or order.region == "EU"',
                      guard_expr={"any": [{"var": "order.total", "op": ">", "value": 100},
                                          {"var": "order.region", "op": "==", "value": "EU"}]}),
                    T("to_fast_track", "new", "fast_track", "route", E(FR, 23, 24), label="if it is a small order from the EU",
                      guard='order.region == "EU" and order.total < 50',
                      guard_expr={"all": [{"var": "order.region", "op": "==", "value": "EU"},
                                          {"var": "order.total", "op": "<", "value": 50}]}),
                ],
            },
        ],
    },
    WK: {
        "component": "payments",
        "machines": [
            {
                "id": "shop.payments:charge_job", "layer": "code", "kind": "job",
                "initial": ["idle"],
                "states": [S("idle", "initial", E(WK, 6)), S("charging", "normal", E(WK, 8)),
                           S("charged", "normal", E(WK, 11)), S("done", "terminal", E(WK, 14))],
                "transitions": [
                    T("receive", "idle", "charging", "payment.requested", E(WK, 6, 7), channel="queue"),
                    T("charge", "charging", "charged", "charge", E(WK, 8, 13), retries=True, idempotent=False,
                      can_fail=True, action="gateway.charge"),
                    T("publish", "charged", "done", "publish", E(WK, 14),
                      emits=[{"event": "payment.succeeded", "channel": "queue"}]),
                ],
            },
            {
                "id": "shop.payments:on_reserved", "layer": "code", "kind": "function",
                "initial": ["waiting"],
                "states": [S("waiting", "initial", E(WK, 17)), S("refunded", "terminal", E(WK, 19))],
                "transitions": [
                    T("reserved", "waiting", "refunded", "inventory.reserved", E(WK, 17, 19), channel="queue",
                      emits=[{"event": "payment.refunded", "channel": "queue"}]),
                ],
            },
        ],
    },
    TR: {
        "component": "shipping",
        "machines": [{
            "id": "shop.shipping:tracker", "layer": "code", "kind": "job",
            "initial": ["polling"],
            "states": [S("polling", "initial", E(TR, 8)), S("waiting", "wait", E(TR, 12)),
                       S("delivered", "terminal", E(TR, 15))],
            "transitions": [
                T("in_transit", "polling", "waiting", "in_transit", E(TR, 11, 12),
                  guard='status == "in_transit"', guard_expr=[{"var": "status", "op": "==", "value": "in_transit"}]),
                T("poll_again", "waiting", "polling", "timer", E(TR, 13, 14)),
            ],
        }],
    },
    RT: {
        "component": "api",
        "machines": [
            {
                "id": "shop.api:session", "layer": "security", "kind": "session", "long_lived": True,
                "initial": ["anonymous"],
                "states": [S("anonymous", "initial", privilege="anonymous"),
                           S("user", "normal", E(RT, 30), privilege="user"),
                           S("admin", "normal", E(RT, 37), privilege="admin")],
                "transitions": [
                    T("login", "anonymous", "user", "POST /login", E(RT, 27, 30), channel="http", entry=True,
                      auth=["password"]),
                    T("impersonate", "user", "admin", "POST /impersonate", E(RT, 34, 38), channel="http",
                      entry=True, auth=["user"]),
                ],
            },
            {
                "id": "shop.api:admin", "layer": "security", "kind": "other", "long_lived": True,
                "initial": ["outside"],
                "states": [S("outside", "initial"), S("exporting", "normal", E(RT, 17), requires="admin"),
                           S("bulk_cancelling", "normal", E(RT, 43), requires="admin")],
                "transitions": [
                    T("export", "outside", "exporting", "GET /admin/orders/export", E(RT, 16, 18), channel="http",
                      entry=True),
                    T("export_done", "exporting", "outside", "respond", E(RT, 18)),
                    T("bulk_cancel", "outside", "bulk_cancelling", "POST /admin/orders/bulk-cancel", E(RT, 42, 46),
                      channel="http", entry=True, writes=WRITES),
                    T("bulk_done", "bulk_cancelling", "outside", "respond", E(RT, 47)),
                ],
            },
            {
                "id": ORDER, "layer": "workflow", "kind": "entity",
                "states": [S("pending_payment"), S("cancelled", "terminal")],
                "transitions": [
                    T("bulk_cancel", "pending_payment", "cancelled", "bulk_cancel", E(RT, 44, 46)),
                ],
            },
            {
                "id": "shop.api:search", "layer": "code", "kind": "function",
                "initial": ["received"],
                "states": [S("received", "initial", E(RT, 21)), S("querying", "normal", E(RT, 23)),
                           S("done", "terminal", E(RT, 24))],
                "transitions": [
                    T("search_request", "received", "querying", "GET /search", E(RT, 21, 23), channel="http",
                      entry=True, untrusted_input=True),
                    T("raw_query", "querying", "done", "raw_sql", E(RT, 24), sink="sql"),
                ],
            },
            {
                "id": "shop.api:create_order", "layer": "code", "kind": "function",
                "initial": ["received"],
                "states": [S("received", "initial", E(RT, 7)), S("validated", "normal", E(RT, 10)),
                           S("created", "terminal", E(RT, 13))],
                "transitions": [
                    T("create_order_request", "received", "validated", "POST /orders", E(RT, 7, 10), channel="http",
                      entry=True, auth=["user"], untrusted_input=True, sanitises=True),
                    T("create_order_insert", "validated", "created", "insert", E(RT, 11, 12), sink="sql",
                      sanitised=True, writes=WRITES,
                      emits=[{"event": "service.checkout", "channel": "call"}]),
                ],
            },
        ],
    },
    CF: {
        "component": "config",
        "machines": [],
        "skipped": "settings only; no behaviour",
        "secrets_seen": [{"kind": "API key", "evidence": E(CF, 5)}],
    },
    # The patterns that once made false findings: calls through an alias, a bare import and
    # within one file; work handed to a tool outside the repo; a yes/no question; `set -e`.
    CL: {
        "component": "reports",
        "machines": [
            {
                "id": "shop.reports.cli:main", "layer": "code", "kind": "function",
                "initial": ["started"],
                "states": [S("started", "initial", E(CL, 10)), S("asking", "normal", E(CL, 14)),
                           S("fetched", "terminal", E(CL, 13)), S("requested", "terminal", E(CL, 15)),
                           S("declined", "terminal", E(CL, 16))],
                "transitions": [
                    T("fetch", "started", "fetched", "fetch", E(CL, 12, 13), channel="cli", entry=True,
                      guard='command == "fetch"', emits=[{"event": "collect.collect", "channel": "call"}]),
                    T("ask", "started", "asking", "request", E(CL, 14), channel="cli", entry=True,
                      guard='command != "fetch"', emits=[{"event": "cli.confirm", "channel": "call"}]),
                    T("accept", "asking", "requested", "user_accepts", E(CL, 14, 15), guard="answer is y",
                      emits=[{"event": "request.write_request", "channel": "call"}]),
                    T("decline", "asking", "declined", "user_declines", E(CL, 14, 16), guard="answer is not y"),
                ],
            },
            {
                "id": "shop.reports.cli:confirm", "layer": "code", "kind": "function",
                "initial": ["called"],
                "states": [S("called", "initial", E(CL, 6)), S("answered", "terminal", E(CL, 7))],
                "transitions": [
                    T("confirm", "called", "answered", "cli.confirm", E(CL, 6, 7), channel="call"),
                ],
            },
        ],
    },
    RQ: {
        "component": "reports",
        "machines": [{
            "id": "shop.reports.request:write_request", "layer": "code", "kind": "function",
            "initial": ["called"],
            "states": [S("called", "initial", E(RQ, 7)), S("handed_over", "terminal", E(RQ, 9))],
            "transitions": [
                T("write", "called", "handed_over", "request.write_request", E(RQ, 7, 9), channel="call",
                  can_fail=True, propagates=True, emits=[{"event": "spool/*.request", "channel": "external"}]),
            ],
        }],
    },
    CO: {
        "component": "reports",
        "machines": [{
            "id": "shop.reports.collect:collect", "layer": "code", "kind": "function",
            "initial": ["called"],
            "states": [S("called", "initial", E(CO, 5)), S("looking", "normal", E(CO, 6)),
                       S("read", "terminal", E(CO, 9)), S("not_ready", "terminal", E(CO, 8))],
            "transitions": [
                T("start", "called", "looking", "collect.collect", E(CO, 5, 6), channel="call"),
                T("read_sheet", "looking", "read", "spool/*.csv", E(CO, 9), channel="external", entry=True,
                  guard="sheet exists"),
                T("nothing_yet", "looking", "not_ready", "no_sheet", E(CO, 7, 8), guard="sheet does not exist"),
            ],
        }],
    },
    NS: {
        "component": "reports",
        "machines": [{
            "id": "shop.reports:nightly", "layer": "code", "kind": "job",
            "initial": ["started"],
            "states": [S("started", "initial", E(NS, 3)), S("fetched", "normal", E(NS, 4)),
                       S("archived", "terminal", E(NS, 5))],
            "transitions": [
                T("fetch", "started", "fetched", "nightly", E(NS, 4), channel="cron", entry=True,
                  can_fail=True, propagates=True),
                T("archive", "fetched", "archived", "copy_sheet", E(NS, 5), can_fail=True, propagates=True),
            ],
        }],
    },
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    for path in sorted(p for p in REPO.rglob("*") if p.suffix in (".py", ".sh")):
        rel = path.relative_to(REPO).as_posix()
        body = FRAGMENTS.get(rel, {"machines": [], "skipped": "empty package marker"})
        frag = {"schema": "statemap.fragment/1", "file": rel,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "language": "shell" if path.suffix == ".sh" else "python", "extractor": "gold (hand-written)"}
        frag.update(body)
        name = rel.replace("/", "__") + ".json"
        (OUT / name).write_text(json.dumps(frag, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(list(OUT.glob('*.json')))} gold fragments to {OUT}")


if __name__ == "__main__":
    main()
