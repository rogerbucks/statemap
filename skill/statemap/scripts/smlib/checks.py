"""Stage 6a: deterministic checks over the stitched model.

Every check is a function taking the model and yielding findings. Findings are
candidates: a verifier subagent confirms or rejects each one against the code.
The catalogue with examples lives in references/checks.md; keep the two in step.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Any, Callable, Iterator

from .model import CROSS_CHANNELS, event_key
from .util import fingerprint

Finding = dict[str, Any]
CHECKS: list[tuple[str, str, Callable[[dict[str, Any]], Iterator[Finding]]]] = []

FAILURE_WORDS = re.compile(r"(?i)fail|error|reject|exception|abort|timeout|timed_out|denied|invalid|retry")
EXIT_WORDS = re.compile(r"(?i)timeout|expire|cancel|abort|deadline|give_?up|ttl")
DANGEROUS_SINKS = {"sql", "shell", "eval", "deserialise"}


def check(check_id: str, category: str):
    def deco(fn):
        CHECKS.append((check_id, category, fn))
        return fn
    return deco


def finding(check_id: str, category: str, severity: str, message: str, *, machine: str | None = None,
            subject: str = "", layer: str | None = None, evidence: list[dict] | None = None,
            suggestion: str = "", path: list[str] | None = None) -> Finding:
    f: Finding = {
        "id": fingerprint(check_id, machine or "", subject),
        "check": check_id, "category": category, "severity": severity,
        "layer": layer, "machine": machine, "subject": subject, "message": message,
        "evidence": (evidence or [])[:8], "status": "candidate",
    }
    if suggestion:
        f["suggestion"] = suggestion
    if path:
        f["path"] = path
    return f


# ---------- graph helpers ----------

def states_of(m: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in m["states"]}


def expanded(m: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(from-state, transition) pairs with '*' expanded to every non-final state."""
    states = states_of(m)
    pairs = []
    for t in m["transitions"]:
        if t["from"] == "*":
            pairs += [(sid, t) for sid, s in states.items() if s["kind"] not in ("terminal",) and sid != t["to"]]
        else:
            pairs.append((t["from"], t))
    return pairs


def initial_states(m: dict[str, Any]) -> set[str]:
    return set(m.get("initial", [])) | {s["id"] for s in m["states"] if s["kind"] == "initial"}


def reachable(m: dict[str, Any], start: set[str]) -> set[str]:
    adj: dict[str, set[str]] = defaultdict(set)
    for frm, t in expanded(m):
        adj[frm].add(t["to"])
        if t.get("failure_to"):
            adj[frm].add(t["failure_to"])
    seen, queue = set(start), deque(start)
    while queue:
        cur = queue.popleft()
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def can_reach(m: dict[str, Any], targets: set[str]) -> set[str]:
    radj: dict[str, set[str]] = defaultdict(set)
    for frm, t in expanded(m):
        radj[t["to"]].add(frm)
        if t.get("failure_to"):
            radj[t["failure_to"]].add(frm)
    seen, queue = set(targets), deque(targets)
    while queue:
        cur = queue.popleft()
        for prv in radj[cur]:
            if prv not in seen:
                seen.add(prv)
                queue.append(prv)
    return seen


def ev(node: dict[str, Any]) -> list[dict]:
    return list(node.get("evidence", []))


def machines(model: dict[str, Any], *, generated: bool = True) -> Iterator[dict[str, Any]]:
    for m in model["machines"]:
        if generated or not m.get("generated"):
            yield m


# ---------- guard reasoning ----------

def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def satisfiable(terms: list[dict[str, Any]]) -> bool:
    """Could an AND of simple guard terms be true? Sound for ==, !=, in, not in and numeric bounds."""
    by_var: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in terms:
        by_var[t["var"]].append(t)
    for ts in by_var.values():
        eq: list[Any] = []
        neq: list[Any] = []
        allowed: list[list[Any]] = []
        lo, lo_strict, hi, hi_strict = None, False, None, False
        for t in ts:
            op, val = t["op"], t["value"]
            if op == "==":
                eq.append(val)
            elif op == "!=":
                neq.append(val)
            elif op == "in" and isinstance(val, list):
                allowed.append(val)
            elif op == "not in" and isinstance(val, list):
                neq.extend(val)
            elif op in ("<", "<=", ">", ">=") and _num(val) is not None:
                n = _num(val)
                if op in (">", ">="):
                    if lo is None or n > lo or (n == lo and op == ">"):
                        lo, lo_strict = n, op == ">"
                else:
                    if hi is None or n < hi or (n == hi and op == "<"):
                        hi, hi_strict = n, op == "<"
        if any(e != eq[0] for e in eq[1:]):
            return False
        if lo is not None and hi is not None and (lo > hi or (lo == hi and (lo_strict or hi_strict))):
            return False
        candidates = None
        if eq:
            candidates = [eq[0]]
        for a in allowed:
            candidates = list(a) if candidates is None else [c for c in candidates if c in a]
        if candidates is not None:
            def ok(c: Any) -> bool:
                if c in neq:
                    return False
                n = _num(c)
                if n is None:
                    return lo is None and hi is None
                if lo is not None and (n < lo or (n == lo and lo_strict)):
                    return False
                if hi is not None and (n > hi or (n == hi and hi_strict)):
                    return False
                return True
            if not any(ok(c) for c in candidates):
                return False
    return True


def guards_overlap(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """'definite', 'likely' or None (cannot tell / disjoint)."""
    ga, gb = a.get("guard_expr"), b.get("guard_expr")
    if ga is not None and gb is not None:
        return "definite" if satisfiable(list(ga) + list(gb)) else None
    ta, tb = (a.get("guard") or "").strip(), (b.get("guard") or "").strip()
    if not ta and not tb and ga is None and gb is None:
        return "definite"
    if ta and ta == tb:
        return "definite"
    if (not ta and ga is None) or (not tb and gb is None):
        return "likely"
    return None


# ---------- missing states ----------

@check("no-initial-state", "missing-state")
def _no_initial(model):
    for m in machines(model, generated=False):
        if m["states"] and not initial_states(m):
            yield finding("no-initial-state", "missing-state", "medium",
                          f"`{m['id']}` has no initial state, so nothing in it can be shown to be reachable.",
                          machine=m["id"], layer=m["layer"], evidence=ev(m),
                          suggestion="Mark the state the machine starts in as initial.")


@check("unreachable-state", "missing-state")
def _unreachable(model):
    for m in machines(model, generated=False):
        start = initial_states(m)
        if not start:
            continue
        seen = reachable(m, start)
        for s in m["states"]:
            if s["id"] not in seen:
                yield finding("unreachable-state", "missing-state", "medium",
                              f"State `{s['id']}` in `{m['id']}` cannot be reached from {sorted(start)}: no transition leads to it.",
                              machine=m["id"], subject=s["id"], layer=m["layer"], evidence=ev(s),
                              suggestion="Add the missing transition into it, or remove the state if it is dead.")


@check("dead-end-state", "missing-state")
def _dead_end(model):
    for m in machines(model, generated=False):
        outgoing = {frm for frm, _ in expanded(m)}
        start = initial_states(m)
        live = reachable(m, start) if start else None
        for s in m["states"]:
            if s["kind"] in ("terminal", "error"):
                continue
            if live is not None and s["id"] not in live:
                continue  # reported as unreachable; a dead end nobody reaches is the same defect
            if s["id"] not in outgoing:
                yield finding("dead-end-state", "missing-state", "medium",
                              f"State `{s['id']}` in `{m['id']}` has no way out and is not marked terminal: anything that enters it is stuck.",
                              machine=m["id"], subject=s["id"], layer=m["layer"], evidence=ev(s),
                              suggestion="Add the exit transition, or mark it terminal if stopping there is intended.")


@check("wait-without-timeout", "missing-state")
def _wait_timeout(model):
    for m in machines(model):
        exits = defaultdict(list)
        for frm, t in expanded(m):
            exits[frm].append(t)
        for s in m["states"]:
            if s["kind"] != "wait" or s.get("has_timeout"):
                continue
            if any(EXIT_WORDS.search(t["event"]) for t in exits[s["id"]]):
                continue
            yield finding("wait-without-timeout", "missing-state", "low",
                          f"`{m['id']}` waits in `{s['id']}` with no timeout or cancel exit: if the awaited event never comes, it waits forever.",
                          machine=m["id"], subject=s["id"], layer=m["layer"], evidence=ev(s),
                          suggestion="Add a timeout or cancel transition out of the waiting state.")


@check("no-failure-state", "missing-state")
def _no_failure_state(model):
    for m in machines(model, generated=False):
        if m["kind"] not in ("saga", "job", "workflow", "entity", "component", "protocol"):
            continue
        failing = [t for t in m["transitions"] if t.get("can_fail") and not t.get("propagates")]
        if failing and not any(s["kind"] == "error" for s in m["states"]) and not any(t.get("failure_to") for t in failing):
            yield finding("no-failure-state", "missing-state", "medium",
                          f"`{m['id']}` has {len(failing)} transition(s) that can fail but no error or failed state to record it.",
                          machine=m["id"], layer=m["layer"], evidence=ev(failing[0]),
                          suggestion="Add an error state and route failures to it.")


# ---------- missing links ----------

@check("undeclared-state-ref", "missing-link")
def _undeclared_ref(model):
    for m in machines(model):
        known = set(states_of(m))
        for t in m["transitions"]:
            for end in (t["from"], t["to"], t.get("failure_to")):
                if end and end != "*" and end not in known:
                    yield finding("undeclared-state-ref", "missing-link", "medium",
                                  f"Transition `{t['id']}` in `{m['id']}` refers to state `{end}`, which no file declares.",
                                  machine=m["id"], subject=f"{t['id']}:{end}", layer=m["layer"], evidence=ev(t))


@check("orphan-emit", "missing-link")
def _orphan_emit(model):
    for key, e in model["events"].items():
        # A call with no modelled callee is a call into a helper that holds no state: normal.
        if e["emitters"] and not e["consumers"] and not key.startswith(("external:", "call:")):
            first = e["emitters"][0]
            yield finding("orphan-emit", "missing-link", "low",
                          f"Event `{key}` is emitted ({len(e['emitters'])}x) but nothing in the model consumes it.",
                          machine=first["machine"], subject=key, layer="code",
                          evidence=_transition_evidence(model, first),
                          suggestion="Add the consumer, or mark the event's channel external if it leaves the system.")


@check("orphan-consume", "missing-link")
def _orphan_consume(model):
    for key, e in model["events"].items():
        channel = key.split(":", 1)[0]
        if channel not in CROSS_CHANNELS or e["emitters"]:
            continue
        waiting = [c for c in e["consumers"] if not c["entry"]]
        if not waiting:
            continue
        first = waiting[0]
        # Calls are often made by name, through a dispatch table or from unreviewed code.
        sev = "low" if channel in ("http", "call") else "medium"
        what = "nothing in the model calls it" if channel == "call" else "nothing in the model emits it"
        yield finding("orphan-consume", "missing-link", sev,
                      f"`{first['machine']}` waits for `{key}`, but {what} and it is not marked as an entry point.",
                      machine=first["machine"], subject=key, layer="code",
                      evidence=_transition_evidence(model, first),
                      suggestion="Find the producer (it may be in an unreviewed file) or mark the transition entry: true.")


@check("unresolved-ref", "missing-link")
def _unresolved(model):
    for ref in model.get("refs_unresolved", []):
        sev = "low" if ref["kind"] in ("route", "event") else "info"
        yield finding("unresolved-ref", "missing-link", sev,
                      f"`{ref['file']}` refers to {ref['kind']} `{ref['symbol']}`, which was not found in the repo.",
                      subject=f"{ref['file']}:{ref['kind']}:{ref['symbol']}", evidence=ref.get("evidence", []))


@check("broken-link", "missing-link")
def _broken_link(model):
    for p in model.get("problems", []):
        if p["type"] in ("link-target-missing", "annotation-target-missing"):
            yield finding("broken-link", "missing-link", "medium",
                          f"{p.get('detail', '')}: target `{p['target']}` does not exist in the model (from {p['file']}).",
                          subject=f"{p['file']}:{p['target']}", evidence=p.get("evidence", []))


@check("declared-not-implemented", "missing-link")
def _declared_unimplemented(model):
    for m in machines(model, generated=False):
        declared = [t for t in m["transitions"] if "declared" in t["sources"]]
        observed = [t for t in m["transitions"] if "observed" in t["sources"]]
        if not declared or not observed:
            continue
        for t in declared:
            if "observed" not in t["sources"]:
                yield finding("declared-not-implemented", "missing-link", "medium",
                              f"`{m['id']}` declares `{t['from']} -> {t['to']}` on `{t['event']}`, but no code was seen making that move.",
                              machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                              suggestion="Implement the transition, or drop it from the declaration.")


@check("orphan-component", "missing-link")
def _orphan_component(model):
    arch = next((m for m in model["machines"] if m["id"] == "architecture:system"), None)
    if not arch:
        return
    seen = reachable(arch, {"outside"})
    for s in arch["states"]:
        if s["id"] not in seen:
            yield finding("orphan-component", "missing-link", "low",
                          f"Component `{s['id']}` has no entry point and no other component sends it anything: it is never used, or its trigger is missing from the model.",
                          machine=arch["id"], subject=s["id"], layer="architecture")


# ---------- paradoxes ----------

@check("nondeterministic-transition", "paradox")
def _nondeterministic(model):
    for m in machines(model):
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for frm, t in expanded(m):
            groups[(frm, event_key(t.get("channel"), t["event"]))].append(t)
        reported = set()
        for (frm, evk), ts in groups.items():
            for i, a in enumerate(ts):
                for b in ts[i + 1:]:
                    if a["to"] == b["to"]:
                        continue
                    pair = tuple(sorted((a["id"], b["id"])))
                    if pair in reported:
                        continue
                    level = guards_overlap(a, b)
                    if not level:
                        continue
                    if a.get("source") == b.get("source") == "inferred" and level != "definite":
                        continue
                    reported.add(pair)
                    # Two moves with no guard recorded on either usually means the extractor
                    # dropped an if/else, not that the code is ambiguous.
                    unknown = not (a.get("guard") or a.get("guard_expr") or b.get("guard") or b.get("guard_expr"))
                    sev = "low" if unknown or level == "likely" else "high"
                    yield finding("nondeterministic-transition", "paradox", sev,
                                  f"In `{m['id']}`, state `{frm}` on `{evk}` can go to both `{a['to']}` and `{b['to']}`: the guards ({a.get('guard') or 'none'} / {b.get('guard') or 'none'}) {'overlap' if level == 'definite' else 'may overlap'}.",
                                  machine=m["id"], subject=f"{pair[0]}|{pair[1]}", layer=m["layer"],
                                  evidence=ev(a) + ev(b),
                                  suggestion="Make the guards mutually exclusive, or order them explicitly.")


@check("unsatisfiable-guard", "paradox")
def _unsat_guard(model):
    for m in machines(model):
        for t in m["transitions"]:
            if t.get("guard_expr") and not satisfiable(t["guard_expr"]):
                yield finding("unsatisfiable-guard", "paradox", "medium",
                              f"The guard on `{t['id']}` in `{m['id']}` ({t.get('guard') or t['guard_expr']}) can never be true, so the transition never fires.",
                              machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t))


@check("terminal-with-exit", "paradox")
def _terminal_exit(model):
    for m in machines(model):
        st = states_of(m)
        for t in m["transitions"]:
            s = st.get(t["from"])
            if s and s["kind"] == "terminal":
                yield finding("terminal-with-exit", "paradox", "medium",
                              f"`{t['from']}` in `{m['id']}` is marked terminal, yet `{t['id']}` leaves it for `{t['to']}`.",
                              machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(s)[:1] + ev(t))


@check("cannot-finish", "paradox")
def _cannot_finish(model):
    for m in machines(model, generated=False):
        if m.get("long_lived"):
            continue
        finals = {s["id"] for s in m["states"] if s["kind"] in ("terminal", "error")}
        start = initial_states(m)
        if not start:
            continue
        outgoing = {frm for frm, _ in expanded(m)}
        # Dead ends are reported on their own; this check is for loops with no exit.
        trapped = sorted(s for s in reachable(m, start) - can_reach(m, finals) if s in outgoing)
        if trapped:
            first = states_of(m).get(trapped[0], {})
            yield finding("cannot-finish", "paradox", "high",
                          f"From {', '.join('`' + s + '`' for s in trapped[:6])} in `{m['id']}` no path reaches a terminal or error state: a loop with no exit.",
                          machine=m["id"], subject=",".join(trapped), layer=m["layer"], evidence=ev(first),
                          suggestion="Add an exit (success, failure, timeout) to the loop, or mark the machine long_lived.")


@check("error-to-success", "error")
def _error_to_success(model):
    for m in machines(model, generated=False):
        st = states_of(m)
        for t in m["transitions"]:
            a, b = st.get(t["from"], {}), st.get(t["to"], {})
            if a.get("kind") != "error" or b.get("kind") != "terminal" or FAILURE_WORDS.search(t["to"]):
                continue
            emits = {event_key(e.get("channel", "signal"), e["event"]) for e in t.get("emits", [])}
            success = {event_key(e.get("channel", "signal"), e["event"])
                       for u in m["transitions"] if st.get(u["from"], {}).get("kind") != "error"
                       for e in u.get("emits", [])}
            same = sorted(emits & success)
            what = f"emits the same `{same[0]}` as the success path" if same else "ends in the same terminal state as success"
            yield finding("error-to-success", "error", "high" if same else "medium",
                          f"In `{m['id']}`, error state `{t['from']}` moves to `{t['to']}` and {what}: callers cannot tell a failure from a success.",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Give the failure its own terminal state and event, and let callers handle it.")


@check("undeclared-transition", "paradox")
def _undeclared_transition(model):
    for m in machines(model, generated=False):
        declared = [t for t in m["transitions"] if "declared" in t["sources"]]
        if not declared:
            continue
        for t in m["transitions"]:
            if "observed" in t["sources"] and "declared" not in t["sources"]:
                yield finding("undeclared-transition", "paradox", "high",
                              f"Code moves `{m['id']}` from `{t['from']}` to `{t['to']}` on `{t['event']}`, which its declared transitions do not allow: the layers disagree.",
                              machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                              suggestion="Either add the transition to the declaration or guard the code path.")


@check("state-kind-conflict", "paradox")
def _kind_conflict(model):
    for p in model.get("problems", []):
        if p["type"] == "state-kind-conflict":
            yield finding("state-kind-conflict", "paradox", "medium",
                          f"State `{p['state']}` of `{p['machine']}` is described differently in different files: {p['detail']}.",
                          machine=p["machine"], subject=p["state"], evidence=p.get("evidence", []))
        elif p["type"] == "machine-conflict":
            yield finding("machine-conflict", "paradox", "medium",
                          f"Machine `{p['machine']}`: {p['detail']}.", machine=p["machine"], subject=p["detail"])


# ---------- errors ----------

@check("unhandled-failure", "error")
def _unhandled_failure(model):
    for m in machines(model, generated=False):
        out_by_state = defaultdict(list)
        for frm, t in expanded(m):
            out_by_state[frm].append(t)
        for t in m["transitions"]:
            if not t.get("can_fail") or t.get("failure_to") or t.get("propagates"):
                continue
            # A failing step inside a plain function usually raises to its caller; that is
            # handling, not a gap. Flag it there only when nothing above can catch it.
            if m.get("kind") == "function" and not t.get("entry"):
                continue
            siblings = out_by_state[t["from"]]  # a failure exit from the state the work started in
            if any(s is not t and FAILURE_WORDS.search(s["event"]) for s in siblings):
                continue
            yield finding("unhandled-failure", "error", "medium",
                          f"`{t['id']}` in `{m['id']}` can fail ({t.get('action') or t['event']}), but no transition handles the failure.",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Add failure_to, or a failure transition from the same state.")


@check("retry-not-idempotent", "error")
def _retry_idempotent(model):
    for m in machines(model):
        for t in m["transitions"]:
            if not t.get("retries"):
                continue
            if t.get("idempotent") is False:
                sev, how = "high", "is not idempotent"
            elif "idempotent" not in t:
                sev, how = "low", "has no evidence of being idempotent"
            else:
                continue
            yield finding("retry-not-idempotent", "error", sev,
                          f"`{t['id']}` in `{m['id']}` is retried but {how}: a retry after a partial success repeats the side effect.",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Add an idempotency key or make the action safe to repeat.")


@check("unguarded-shared-write", "error")
def _shared_write(model):
    writers: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for m in machines(model):
        for t in m["transitions"]:
            for res in t.get("writes", []):
                writers[res].append((m, t))
    for res, ws in sorted(writers.items()):
        unlocked = [(m, t) for m, t in ws if not t.get("locked")]
        if not unlocked:
            continue
        machines_touching = {m["id"] for m, _ in ws}
        concurrent = any(t.get("concurrent") for _, t in unlocked)
        if len(machines_touching) < 2 and not concurrent:
            continue
        m0, t0 = unlocked[0]
        yield finding("unguarded-shared-write", "error", "medium",
                      f"`{res}` is written by {len(ws)} transition(s) in {len(machines_touching)} machine(s) without a lock: concurrent runs can overwrite each other.",
                      machine=m0["id"], subject=res, layer=m0["layer"],
                      evidence=[e for _, t in unlocked for e in ev(t)][:6],
                      suggestion="Add a lock, a version check or a single owner for the resource.")


# ---------- security ----------

def _rank(model: dict[str, Any], priv: str | None) -> int | None:
    order = model.get("privilege_order", [])
    return order.index(priv) if priv in order else None


# Checks that prove who the caller is: they count as the lowest authenticated rank (1).
IDENTITY_CHECKS = re.compile(r"(password|passwd|mfa|2fa|totp|otp|api[_-]?key|token|jwt|bearer|session|signature|hmac|login|authenticat|sso|oauth|saml|cert)", re.I)


def auth_rank(model: dict[str, Any], check: str) -> int:
    """Privilege a single check proves.

    A privilege name proves its own rank. A proof of identity (password, mfa, api_key,
    token...) proves rank 1, the lowest authenticated rank. Anything else (csrf,
    rate_limit, captcha) proves nothing about who the caller is: rank 0.
    """
    r = _rank(model, check)
    if r is not None:
        return r
    order = model.get("privilege_order", [])
    if IDENTITY_CHECKS.search(check or ""):
        return min(1, max(len(order) - 1, 0))
    return 0


def proven_rank(model: dict[str, Any], auth: list[str] | None) -> int:
    return max((auth_rank(model, a) for a in auth or []), default=0)


def auth_covers(model: dict[str, Any], auth: list[str] | None, target_rank: int) -> bool:
    """True when a transition's checks prove at least the target privilege."""
    return proven_rank(model, auth) >= target_rank


@check("privilege-escalation", "security")
def _escalation(model):
    for m in machines(model):
        st = states_of(m)
        for frm, t in expanded(m):
            a, b = st.get(frm, {}), st.get(t["to"], {})
            ra, rb = _rank(model, a.get("privilege")), _rank(model, b.get("privilege"))
            if ra is not None and rb is not None and rb > ra and not auth_covers(model, t.get("auth"), rb):
                how = f"only checks {', '.join(t['auth'])}" if t.get("auth") else "has no auth check"
                yield finding("privilege-escalation", "security", "critical",
                              f"`{t['id']}` in `{m['id']}` raises privilege from `{a['privilege']}` to `{b['privilege']}` but {how}.",
                              machine=m["id"], subject=f"{frm}:{t['id']}", layer=m["layer"], evidence=ev(t),
                              suggestion="Require authentication or authorisation on this transition.")


@check("unguarded-boundary", "security")
def _boundary(model):
    for m in machines(model):
        st = states_of(m)
        for frm, t in expanded(m):
            # A command line run by the operator on their own machine is their own trust zone.
            if t.get("auth") or (t.get("channel") == "cli" and not t.get("crosses_boundary")):
                continue
            a, b = st.get(frm, {}), st.get(t["to"], {})
            zones_differ = a.get("trust") and b.get("trust") and a["trust"] != b["trust"]
            if t.get("crosses_boundary") or zones_differ:
                why = "is marked as crossing a trust boundary" if t.get("crosses_boundary") else f"moves from trust zone `{a['trust']}` to `{b['trust']}`"
                yield finding("unguarded-boundary", "security", "high" if t.get("crosses_boundary") else "medium",
                              f"`{t['id']}` in `{m['id']}` {why} with no auth or validation guard.",
                              machine=m["id"], subject=f"{frm}:{t['id']}", layer=m["layer"], evidence=ev(t),
                              suggestion="Check identity and validate input where the boundary is crossed.")


def _successors(model: dict[str, Any]) -> tuple[dict, dict]:
    """Transition graph across machines: same-machine chaining plus emitted-event hops."""
    index: dict[tuple[str, str], tuple[dict, dict]] = {}
    for m in model["machines"]:
        for t in m["transitions"]:
            index[(m["id"], t["id"])] = (m, t)
    succ: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for m in model["machines"]:
        st = states_of(m)
        by_from = defaultdict(list)
        for frm, t in expanded(m):
            by_from[frm].append(t)
        for t in m["transitions"]:
            node = (m["id"], t["id"])
            nxt = by_from[t["to"]] if st.get(t["to"], {}).get("kind") != "terminal" else []
            succ[node] += [(m["id"], n["id"]) for n in nxt if n is not t]
            for e in t.get("emits", []):
                key = event_key(e.get("channel", "signal"), e["event"])
                for c in model["events"].get(key, {}).get("consumers", []):
                    succ[node].append((c["machine"], c["transition"]))
    return index, succ


def _bfs_path(start, succ, index, allow: Callable[[dict], bool], goal: Callable[[dict, dict], bool], limit: int = 5000):
    parents = {start: None}
    queue = deque([start])
    while queue and len(parents) < limit:
        cur = queue.popleft()
        m, t = index[cur]
        if goal(m, t):
            path = []
            while cur is not None:
                path.append(cur)
                cur = parents[cur]
            return list(reversed(path))
        for nxt in succ.get(cur, []):
            if nxt in parents or nxt not in index:
                continue
            if not allow(index[nxt][1]):
                continue
            parents[nxt] = cur
            queue.append(nxt)
    return None


@check("auth-bypass-path", "security")
def _auth_bypass(model):
    """From each entry point, follow transitions carrying the highest privilege proven so far;
    report a protected state reached with less than it requires."""
    index, succ = _successors(model)
    for (mid, tid), (m, t) in index.items():
        if not t.get("entry") or m.get("generated"):
            continue
        start = (mid, tid)
        first = proven_rank(model, t.get("auth"))
        parents: dict[tuple, tuple | None] = {(start, first): None}
        queue = deque([(start, first)])
        hit = None
        while queue and len(parents) < 5000:
            cur = queue.popleft()
            node, proven = cur
            mm, tt = index[node]
            req = states_of(mm).get(tt["to"], {}).get("requires")
            r = _rank(model, req)
            if r is not None and r > proven:
                hit = cur
                break
            for nxt in succ.get(node, []):
                if nxt not in index:
                    continue
                key = (nxt, max(proven, proven_rank(model, index[nxt][1].get("auth"))))
                if key not in parents:
                    parents[key] = cur
                    queue.append(key)
        if hit is None:
            continue
        path, cur = [], hit
        while cur is not None:
            path.append(cur)
            cur = parents[cur]
        path.reverse()
        nodes = [n for n, _ in path]
        end_m, end_t = index[nodes[-1]]
        req = states_of(end_m)[end_t["to"]]["requires"]
        order = model.get("privilege_order", [])
        held = order[hit[1]] if hit[1] < len(order) else str(hit[1])
        how = "none of which checks auth" if hit[1] == 0 and not any(index[n][1].get("auth") for n in nodes) else f"which prove at most `{held}`"
        yield finding("auth-bypass-path", "security", "critical",
                      f"Entry point `{t.get('channel', '')}:{t['event']}` reaches `{end_t['to']}` (requires `{req}`) in `{end_m['id']}` through {len(nodes)} transition(s), {how}.",
                      machine=end_m["id"], subject=f"{mid}#{tid}->{end_m['id']}@{end_t['to']}", layer="security",
                      evidence=[e for n in nodes for e in ev(index[n][1])][:8],
                      path=[f"{a}#{b}" for a, b in nodes],
                      suggestion="Check the required privilege at the entry point or on the transition into the protected state.")


@check("taint-to-sink", "security")
def _taint(model):
    index, succ = _successors(model)
    for (mid, tid), (_m, t) in index.items():
        if not t.get("untrusted_input") or t.get("sanitises"):
            continue
        path = _bfs_path((mid, tid), succ, index, allow=lambda x: not x.get("sanitises"),
                         goal=lambda mm, tt: bool(tt.get("sink")) and not tt.get("sanitised"))
        if path:
            end_m, end_t = index[path[-1]]
            sev = "critical" if end_t["sink"] in DANGEROUS_SINKS else "high"
            yield finding("taint-to-sink", "security", sev,
                          f"Untrusted input from `{t['event']}` ({mid}) reaches a `{end_t['sink']}` sink at `{end_t['id']}` ({end_m['id']}) with no sanitiser on the way.",
                          machine=end_m["id"], subject=f"{mid}#{tid}->{end_m['id']}#{end_t['id']}", layer="security",
                          evidence=[e for node in path for e in ev(index[node][1])][:8],
                          path=[f"{a}#{b}" for a, b in path],
                          suggestion="Validate or encode the input, or use a parameterised API for the sink.")


@check("secret-in-code", "security")
def _secrets(model):
    for sec in model.get("secrets_seen", []):
        e = sec["evidence"][0] if sec["evidence"] else {"file": "?", "line": 0}
        yield finding("secret-in-code", "security", "high",
                      f"A {sec['kind']} appears to be written into the code at {e['file']}:{e['line']} (value not recorded).",
                      subject=f"{e['file']}:{e['line']}", layer="security", evidence=sec["evidence"],
                      suggestion="Move it to a secret store, read it at run time, and rotate it.")


def _transition_evidence(model: dict[str, Any], ref: dict[str, Any]) -> list[dict]:
    """Evidence of one transition, from an index built once per model (orphan checks call this per event)."""
    index = model.get("_transition_index")
    if index is None or index[0] is not model["machines"]:
        index = (model["machines"], {(m["id"], t["id"]): t for m in model["machines"] for t in m["transitions"]})
        model["_transition_index"] = index
    t = index[1].get((ref["machine"], ref["transition"]))
    return ev(t) if t else []


def run_checks(model: dict[str, Any], only: set[str] | None = None) -> list[Finding]:
    found: dict[str, Finding] = {}
    for check_id, _cat, fn in CHECKS:
        if only and check_id not in only:
            continue
        for f in fn(model):
            found.setdefault(f["id"], f)
    model.pop("_transition_index", None)
    model.pop("_mission_eval", None)
    return sorted(found.values(), key=lambda f: (["critical", "high", "medium", "low", "info"].index(f["severity"]), f["check"], f["id"]))


VERDICT_KEYS = ("status", "verdict_reason", "verifier", "verdict_evidence", "verdict_records", "verdict_hashes", "verdict_severity", "fix")


def _code_changed(model: dict[str, Any], old: dict[str, Any]) -> bool:
    hashes = model.get("file_hashes") or {}
    return any(hashes.get(p) != sha for p, sha in (old.get("verdict_hashes") or {}).items())


GAP_LINE_SLACK = 10


def match_gaps(model: dict[str, Any]) -> None:
    """Mark a verifier-reported gap covered once a live finding points at the same code.

    Same file, a line within a few lines, and the same check when the gap names one. The
    gap stays open until then, so a miss cannot drop out of sight.
    """
    live = [f for f in model.get("findings", []) if f.get("status") != "rejected"]
    for g in model.get("gaps", []):
        if g.get("status") == "dismissed":
            continue
        g["status"] = "open"
        g.pop("covered_by", None)
        for f in live:
            if g.get("check") and g["check"] != f["check"]:
                continue
            if any(e["file"] == ge["file"] and abs(e.get("line", 0) - ge["line"]) <= GAP_LINE_SLACK
                   for e in (f.get("evidence") or []) + (f.get("verdict_evidence") or []) for ge in g["evidence"]):
                g["status"], g["covered_by"] = "covered", f["id"]
                break


def _source_unusable(model: dict[str, Any], f: Finding) -> bool:
    if f["check"].startswith("mission-"):
        return bool(model.get("mission_unavailable"))
    if f["check"] == "simplify-proposal":
        return f.get("subject", "").split(":")[0] in set(model.get("simplify_unusable", []))
    return False


def _source_withdrawn(model: dict[str, Any], f: Finding) -> bool:
    """A finding whose input a person removed, rather than one the code no longer has."""
    if f["check"].startswith("mission-"):
        ms = model.get("mission") or {}
        ids = {x["id"] for k in ("capabilities", "invariants") for x in ms.get(k, [])}
        parts = f.get("subject", "").split(":")
        return len(parts) < 2 or parts[1] not in ids
    if f["check"] == "simplify-proposal":
        comps = {p["component"] for p in model.get("simplify_proposals", [])}
        return f.get("subject", "").split(":")[0] not in comps
    return False


def analyse(model: dict[str, Any], only: set[str] | None = None) -> dict[str, int]:
    """Re-derive findings, carrying verdicts over by finding id. Returns counts.

    With `only`, findings from checks that did not run are kept exactly as they were. A
    verdict on code that has changed since is dropped and the finding goes back to
    candidate, so it is verified again.
    """
    from . import mission, simplify  # noqa: F401  (they register their checks; they import this module)
    previous = {f["id"]: f for f in model.get("findings", [])}
    fresh = run_checks(model, only)
    for f in fresh:
        old = previous.get(f["id"])
        if not old:
            continue
        if old.get("status") in ("fixed", "resolved") and f.get("stale"):
            # A simplification carried out changes the files its proposal read; until the pass
            # runs again nothing can say whether it is done, so it stays as it was.
            f.update({k: old[k] for k in VERDICT_KEYS if k in old})
            continue
        if old.get("status") in ("fixed", "resolved"):
            # The finding is still there after a fix: reopen it.
            f.update({k: old[k] for k in ("verdict_reason", "verifier", "verdict_evidence", "fix") if k in old})
            f["status"] = "reopened"
        elif old.get("status", "candidate") != "candidate":
            if old.get("status") in ("confirmed", "rejected", "uncertain") and _code_changed(model, old):
                f["previous_verdict"] = {"status": old["status"], "reason": old.get("verdict_reason", ""),
                                         "note": "the code changed since this verdict; verify again"}
                continue
            for k in VERDICT_KEYS:
                if k in old:
                    f[k] = old[k]
            if old.get("verdict_severity"):
                f["severity"] = old["verdict_severity"]
    fresh_ids = {f["id"] for f in fresh}
    for fid, old in previous.items():
        if fid in fresh_ids:
            continue
        if only and old["check"] not in only:
            fresh.append(old)  # its check did not run: leave it untouched
        elif _source_unusable(model, old):
            fresh.append(old)  # its mission or simplify record could not be read: hold it as it was
        elif _source_withdrawn(model, old):
            continue  # the person dropped that capability, invariant or simplify pass: not a fix
        elif old.get("status") in ("confirmed", "fixed", "reopened", "uncertain"):
            fresh.append(dict(old, status="resolved"))
    model["findings"] = fresh
    mission.adjust_findings(model)
    fresh = model["findings"]
    match_gaps(model)
    mission.trace(model)
    counts: dict[str, int] = defaultdict(int)
    for f in fresh:
        counts[f["status"]] += 1
    return dict(counts)
