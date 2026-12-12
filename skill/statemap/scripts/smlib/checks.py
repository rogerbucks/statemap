"""Stage 6a: deterministic checks over the stitched model.

Every check is a function taking the model and yielding findings. Findings are
candidates: a verifier subagent confirms or rejects each one against the code.
The catalogue with examples lives in references/checks.md; keep the two in step.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Any, Callable, Iterator

from . import deploy, logic
from .model import CROSS_CHANNELS, event_key
from .util import StatemapError, fingerprint, sev_rank

Finding = dict[str, Any]
CHECKS: list[tuple[str, str, Callable[[dict[str, Any]], Iterator[Finding]]]] = []

FAILURE_WORDS = re.compile(r"(?i)fail|error|reject|exception|abort|timeout|timed_out|denied|invalid|retry")
EXIT_WORDS = re.compile(r"(?i)timeout|expire|cancel|abort|deadline|give_?up|ttl")
DANGEROUS_SINKS = {"sql", "shell", "eval", "deserialise"}


# ---------- the finding lifecycle: defined once, here ----------
#
# Every status a finding can hold, what each one means for the rest of the code, and the moves
# between them. cli.py, render.py, mission.py, delta.py and the docs read this table; none keeps
# its own list. A finding with no status is `candidate`.
#
#   real       a verifier confirmed it (confirmed, and still so while it is fixed again or waits for a person)
#   open       still counts as a defect to deal with (mission, delta and the task list use this)
#   shown      drawn on the diagrams and counted in the report (open, plus fixed until a re-run shows it gone)
#   locked     a new verdict is not applied: the fix loop owns it
#   fixable    `brief fix` picks it up
#   reviewable a pending fix review may be applied to it
#   done       hidden at the Working altitude (nothing left to do)
#   moves      the statuses it may move to
FIX_ROUND_CAP = 3  # a fix rejected this many times goes to a person (status needs_decision)

LIFECYCLE: dict[str, dict[str, Any]] = {
    "candidate":      {"real": False, "open": True,  "shown": True,  "locked": False, "fixable": False, "reviewable": False, "done": False,
                       "moves": ("confirmed", "rejected", "uncertain")},
    "confirmed":      {"real": True, "open": True,  "shown": True,  "locked": False, "fixable": True,  "reviewable": True,  "done": False,
                       "moves": ("confirmed", "rejected", "uncertain", "fixed", "needs_decision", "resolved", "candidate")},
    "uncertain":      {"real": False, "open": True,  "shown": True,  "locked": False, "fixable": False, "reviewable": False, "done": False,
                       "moves": ("confirmed", "rejected", "uncertain", "candidate")},
    "rejected":       {"real": False, "open": False, "shown": False, "locked": False, "fixable": False, "reviewable": False, "done": True,
                       "moves": ("confirmed", "rejected", "uncertain", "candidate")},
    "fixed":          {"real": False, "open": False, "shown": True,  "locked": True,  "fixable": False, "reviewable": True,  "done": False,
                       "moves": ("fixed", "confirmed", "needs_decision", "reopened", "resolved")},
    "reopened":       {"real": True, "open": True,  "shown": True,  "locked": True,  "fixable": True,  "reviewable": True,  "done": False,
                       "moves": ("fixed", "confirmed", "needs_decision", "resolved", "candidate")},
    "needs_decision": {"real": True, "open": True,  "shown": True,  "locked": True,  "fixable": False, "reviewable": False, "done": False,
                       "moves": ("confirmed", "resolved", "candidate")},
    "resolved":       {"real": False, "open": False, "shown": False, "locked": True,  "fixable": False, "reviewable": False, "done": True,
                       "moves": ("reopened", "resolved")},
}
# `fixed` means a fix record was applied; whether its review is still waiting is f["fix"]["review"] == "pending".
# A fix rejected by its reviewer goes back to `confirmed` until FIX_ROUND_CAP rejections, then `needs_decision`.
# A person lifts needs_decision with `statemap retry` (back to confirmed, one more round allowed).


def statuses(flag: str) -> tuple[str, ...]:
    """The statuses whose table row has this flag set, in table order."""
    return tuple(s for s, row in LIFECYCLE.items() if row[flag])


def lifecycle_row(status: str | None) -> dict[str, Any]:
    return LIFECYCLE[status or "candidate"]


def check_move(f: dict[str, Any], new: str) -> None:
    """Refuse a move the table does not allow, saying where the finding is and where it may go."""
    old = f.get("status") or "candidate"
    if old not in LIFECYCLE:
        raise StatemapError(f"{f.get('id', '?')} has unknown status {old!r}; known: {', '.join(LIFECYCLE)}")
    if new not in LIFECYCLE:
        raise StatemapError(f"{f.get('id', '?')}: {new!r} is not a finding status; known: {', '.join(LIFECYCLE)}")
    if new not in LIFECYCLE[old]["moves"]:
        raise StatemapError(f"{f.get('id', '?')} cannot move from {old} to {new}; from {old} it may go to: "
                            + ", ".join(LIFECYCLE[old]["moves"]))


def move(f: dict[str, Any], new: str) -> dict[str, Any]:
    """Set a finding's status through the table."""
    check_move(f, new)
    f["status"] = new
    return f


# Verifier-reported gaps have their own small table.
GAP_MOVES: dict[str, tuple[str, ...]] = {
    "open": ("open", "covered", "dismissed"),
    "covered": ("open", "covered", "dismissed"),
    "dismissed": ("open",),
}


def check_gap_move(g: dict[str, Any], new: str) -> None:
    old = g.get("status", "open")
    if new not in GAP_MOVES.get(old, ()):
        raise StatemapError(f"gap {g.get('id', '?')} cannot move from {old} to {new}"
                            + (f"; from {old} it may go to: {', '.join(GAP_MOVES[old])}" if old in GAP_MOVES else ""))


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


def satisfiable(expr: Any) -> bool:
    """Could this condition be true? False only when it is proved impossible. `expr` is a condition tree or the old
    flat list of comparisons (see logic.py)."""
    return logic.satisfiable(expr)


def guard_overlap_detail(a: dict[str, Any], b: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """('definite' | 'undecided' | 'likely' | None, example). 'undecided' means the tree was too big or used a comparison
    that cannot be decided here: it goes to a verifier, it is never read as 'no overlap'."""
    ga, gb = a.get("guard_expr"), b.get("guard_expr")
    if ga is not None and gb is not None:
        verdict, wit = logic.solve(logic.both(ga, gb))
        return {logic.SAT: "definite", logic.UNKNOWN: "undecided"}.get(verdict), wit
    if (ga is not None) != (gb is not None):
        other = b if ga is not None else a
        if (other.get("guard") or "").strip():
            return "undecided", {}  # one condition is a tree, the other only text: cannot be compared, so a verifier reads them
    return guards_overlap(a, b), {}


def guards_overlap(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """'definite', 'undecided', 'likely' or None (disjoint)."""
    ga, gb = a.get("guard_expr"), b.get("guard_expr")
    if ga is not None and gb is not None:
        return guard_overlap_detail(a, b)[0]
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
        waiting = [c for c in e["consumers"] if not c["entry"] and not c.get("registered")]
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
    # The generated system view is skipped: two components that both mention one outside event (a command and the
    # document that describes it) are a fan-out, not one entity moving to two states.
    for m in machines(model, generated=False):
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
                    level, example = guard_overlap_detail(a, b)
                    if not level:
                        continue
                    if a.get("sources") == b.get("sources") == ["inferred"] and level == "likely":  # undecided is never dropped
                        continue
                    reported.add(pair)
                    # Two moves with no guard recorded on either usually means the extractor
                    # dropped an if/else, not that the code is ambiguous.
                    unknown = not (a.get("guard") or a.get("guard_expr") or b.get("guard") or b.get("guard_expr"))
                    sev = "low" if unknown or level in ("likely", "undecided") else "high"
                    how = {"definite": "overlap", "undecided": "could not be shown to be exclusive (too large or too odd to decide here), so a verifier should read them"}.get(level, "may overlap")
                    eg = f" For example when {logic.example_text(example)}, both can happen." if example and level == "definite" else ""
                    yield finding("nondeterministic-transition", "paradox", sev,
                                  f"In `{m['id']}`, state `{frm}` on `{evk}` can go to both `{a['to']}` and `{b['to']}`: the guards ({a.get('guard') or 'none'} / {b.get('guard') or 'none'}) {how}.{eg}",
                                  machine=m["id"], subject=f"{pair[0]}|{pair[1]}", layer=m["layer"],
                                  evidence=ev(a) + ev(b),
                                  suggestion="Make the guards mutually exclusive, or order them explicitly.")


@check("uncovered-case", "paradox")
def _uncovered_case(model):
    """A completeness note: on one event, from one state, the guarded moves leave some case with no move at all."""
    for m in machines(model, generated=False):
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for frm, t in expanded(m):
            if frm != "*":
                groups[(frm, event_key(t.get("channel"), t["event"]))].append(t)
        for (frm, evk), ts in groups.items():
            if len(ts) < 2 or any(t.get("guard_expr") is None for t in ts):
                continue  # only when every move's condition is written as a tree, so the gap can be decided
            verdict, wit = logic.solve(logic.none_of([t["guard_expr"] for t in ts]))
            if verdict != logic.SAT or not wit or logic.open_ended([t["guard_expr"] for t in ts], wit):
                continue  # covered, not decidable, or only open at the far end of a number line: no note
            if any(isinstance(v, dict) and all(isinstance(x, (bool, type(None))) for x in v["except"]) for v in wit.values()):
                continue  # a yes/no switch with both answers handled: nothing to say
            eg = logic.example_text(wit)
            yield finding("uncovered-case", "paradox", "info",
                          f"In `{m['id']}`, state `{frm}` on `{evk}` has {len(ts)} guarded moves, but none applies when {eg}.",
                          machine=m["id"], subject=f"{frm}|{evk}", layer=m["layer"], evidence=[e for t in ts for e in ev(t)][:4],
                          suggestion="If something should happen in that case, add a move for it; if nothing should, say so with a self-loop or a comment.")


@check("unsatisfiable-guard", "paradox")
def _unsat_guard(model):
    for m in machines(model):
        for t in m["transitions"]:
            if t.get("guard_expr") and logic.solve(t["guard_expr"])[0] == logic.UNSAT:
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
                              f"`{t['id']}` in `{m['id']}` {why} with no auth or validation guard."
                              + (deploy.edge_cover_note(model, m["id"], t["id"]) if t.get("entry") else ""),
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


def note_cut_short(model: dict[str, Any], what: str) -> None:
    """Record that a bounded search stopped at its limit, so a missing path reads as unknown, not as none."""
    cut = model.setdefault("search_cut_short", [])
    if what not in cut:
        cut.append(what)


def _bfs_path(model, start, succ, index, allow: Callable[[dict], bool], goal: Callable[[dict, dict], bool], limit: int = 5000):
    parents = {start: None}
    queue = deque([start])
    while queue:
        if len(parents) >= limit:
            note_cut_short(model, f"path search from {start[0]}#{start[1]} (limit {limit})")
            break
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
        while queue:
            if len(parents) >= 5000:
                note_cut_short(model, f"auth-bypass search from {mid}#{tid} (limit 5000)")
                break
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
        path = _bfs_path(model, (mid, tid), succ, index, allow=lambda x: not x.get("sanitises"),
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


# ---------- experience: what the person using it meets ----------
#
# These checks look at the moments a person meets, not at whether the code conforms. They
# apply to machines that model a user interface: machines of kind `ui`, and any machine with
# a transition on channel `ui` (a workflow whose entry points are UI actions included).
# Words in state and event names carry much of the signal, so every finding here is a
# candidate a verifier checks against the screens and copy.

UI_CHANNEL = "ui"
LOADING_STEMS = ("load", "pending", "submitting", "saving", "sending", "processing", "busy", "spinner", "progress",
                 "uploading", "fetching", "working", "waiting")
SUCCESS_STEMS = ("success", "succeeded", "done", "confirmed", "confirmation", "saved", "sent", "complete", "thank",
                 "receipt", "created", "updated", "published", "posted", "paid", "ok")
NOTIFY_STEMS = ("notify", "notification", "toast", "flash", "snackbar", "banner", "alert", "email", "message")
FAILURE_STEMS = ("fail", "error", "reject", "exception", "abort", "timeout", "denied", "invalid", "problem", "retry")
LIST_STEMS = ("list", "index", "inbox", "feed", "result", "catalog", "cart", "basket", "table", "grid", "gallery",
              "history", "browse", "collection", "items", "search", "queue", "orders", "library")
EMPTY_STEMS = ("empty", "noresult", "nothing", "blank", "zero", "firstrun", "onboard", "none")
DESTRUCTIVE_STEMS = ("delete", "remove", "destroy", "discard", "purge", "wipe", "erase", "revoke", "terminate",
                     "deactivate", "unsubscribe", "irreversib", "cancel", "closeaccount")
CONFIRM_STEMS = ("confirm", "areyousure", "sure", "dialog", "modal", "prompt", "warn", "doublecheck")
UNDO_STEMS = ("undo", "restore", "undelete", "recover", "reinstate", "reopen", "revert", "rollback", "trash", "bin")
EMPTY_GUARD = re.compile(r"(?i)empty|\blen\b|length|count|size|==\s*0|\bnone\b|no[ _]?results|\bany\(")
DEFAULT_MAX_USER_STEPS = 6


def _tokens(*texts: Any) -> list[str]:
    """Lower-case words of ids and events: `confirmDelete` and `confirm_delete` give confirm, delete;
    the joined form (confirmdelete) is there too, so `are_you_sure` matches `areyousure`."""
    out: list[str] = []
    for text in texts:
        if not text:
            continue
        s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(text)).lower()
        words = [w for w in re.split(r"[^a-z0-9]+", s) if w]
        out += words
        if len(words) > 1:
            out.append("".join(words))
    return out


def _has(stems: tuple[str, ...], *texts: Any) -> bool:
    return any(w.startswith(stem) for w in _tokens(*texts) for stem in stems)


def ui_machines(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Machines the experience checks apply to."""
    return [m for m in machines(model, generated=False)
            if m["kind"] == "ui" or any(t.get("channel") == UI_CHANNEL for t in m["transitions"])]


def _user_step(t: dict[str, Any]) -> bool:
    return t.get("channel") == UI_CHANNEL


def _label(s: dict[str, Any] | None) -> tuple[str, str]:
    return ((s or {}).get("id", ""), (s or {}).get("label", ""))


def _is_loading(s: dict[str, Any] | None) -> bool:
    return bool(s) and (s["kind"] == "wait" or _has(LOADING_STEMS, *_label(s)))


def _is_failure_state(s: dict[str, Any] | None) -> bool:
    return bool(s) and (s["kind"] == "error" or _has(FAILURE_STEMS, *_label(s)))


def _outgoing(m: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for frm, t in expanded(m):
        out[frm].append(t)
    return out


def _downstream_fails(model: dict[str, Any], node: tuple[str, str], index: dict, succ: dict, limit: int = 500) -> bool:
    """Does work this step hands to another machine (an emitted event) lead to a step that can fail?"""
    own = node[0]
    queue = deque(n for n in succ.get(node, []) if n[0] != own and n in index)
    seen = set(queue)
    while queue:
        if len(seen) >= limit:
            note_cut_short(model, f"downstream-failure search from {node[0]}#{node[1]} (limit {limit})")
            break
        cur = queue.popleft()
        if index[cur][1].get("can_fail"):
            return True
        for nxt in succ.get(cur, []):
            if nxt in index and nxt not in seen and nxt[0] != own:
                seen.add(nxt)
                queue.append(nxt)
    return False


@check("ui-async-feedback", "experience")
def _ui_async_feedback(model):
    """A UI action that starts work elsewhere or can fail: does the person see it working,
    see it fail, and see it succeed?"""
    index, succ = _successors(model)
    for m in ui_machines(model):
        st, out = states_of(m), _outgoing(m)
        for t in m["transitions"]:
            if not _user_step(t):
                continue
            deep = _downstream_fails(model, (m["id"], t["id"]), index, succ)
            is_async = bool(t.get("crosses_boundary") or t.get("emits") or deep)
            can_fail = bool(t.get("can_fail") or deep)
            if not (is_async or can_fail):
                continue
            after = st.get(t["to"])
            # What the person sees next: the state the action lands in and, past a loading
            # state, the states it settles into.
            seen_next = [after] + ([st.get(n["to"]) for n in out.get(t["to"], [])] if _is_loading(after) else [])
            moves = out.get(t["to"], [])
            missing = []
            if is_async and not _is_loading(after):
                missing.append("loading state")
            if can_fail:
                shows_error = (bool(t.get("failure_to")) or _is_failure_state(after)
                               or any(_is_failure_state(st.get(n["to"])) or _has(FAILURE_STEMS, n.get("event"))
                                      or n.get("failure_to") for n in moves))
                if not shows_error:
                    missing.append("error feedback")
            # A new screen that is not a failure shows the result; staying put shows nothing.
            shows_success = (any(s is not None and not _is_failure_state(s) and not _is_loading(s)
                                 and (s["id"] != t["from"] or _has(SUCCESS_STEMS, *_label(s))) for s in seen_next)
                             or any(_has(NOTIFY_STEMS + SUCCESS_STEMS, e.get("event")) for e in t.get("emits", []))
                             or any(_has(NOTIFY_STEMS + SUCCESS_STEMS, e.get("event"))
                                    for n in moves for e in n.get("emits", [])))
            if not shows_success:
                missing.append("success confirmation")
            if not missing:
                continue
            why = ("hands work to another part of the system" if is_async else "") + (
                " and " if is_async and can_fail else "") + ("can fail" if can_fail else "")
            yield finding("ui-async-feedback", "experience", "medium" if "error feedback" in missing else "low",
                          f"The UI action `{t['id']}` in `{m['id']}` {why}, but the model shows no "
                          + (", ".join(missing[:-1]) + " or " if len(missing) > 1 else "") + missing[-1]
                          + f" after it (it lands in `{t['to']}`).",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Show the person what is happening: a busy state while it works, a message with "
                                     "a way to retry when it fails, and a clear sign when it is done.")


@check("ui-no-empty-state", "experience")
def _ui_empty_state(model):
    """A list or collection view with no state or guard for when there is nothing in it."""
    for m in ui_machines(model):
        st = states_of(m)
        has_empty_state = any(_has(EMPTY_STEMS, *_label(s)) or _tokens(s["id"])[:1] == ["no"] for s in st.values())
        if has_empty_state:
            continue
        entered_by_user = {t["to"] for t in m["transitions"] if _user_step(t)}
        for sid, s in st.items():
            if s["kind"] in ("terminal", "error", "wait"):
                continue
            if m["kind"] != "ui" and sid not in entered_by_user:
                continue  # the model shows screens only in ui machines and after a user step
            if not _has(LIST_STEMS, *_label(s)):
                continue
            touching = [t for t in m["transitions"] if sid in (t["to"], t["from"])]
            if any(EMPTY_GUARD.search(t.get("guard") or "") or any(
                    g.get("value") in (0, [], "", None) or _has(EMPTY_STEMS + ("count", "len", "size"), g.get("var"))
                    for g in logic.leaves(t.get("guard_expr"))) for t in touching):
                continue
            yield finding("ui-no-empty-state", "experience", "low",
                          f"`{sid}` in `{m['id']}` looks like a list or collection view, but nothing in the model shows "
                          "what the person sees when it is empty.",
                          machine=m["id"], subject=sid, layer=m["layer"], evidence=ev(s),
                          suggestion="Add an empty state that says what goes here and offers the first action.")


@check("ui-dead-end-screen", "experience")
def _ui_dead_end(model):
    """A screen the person cannot leave: every way out is the system's, not theirs."""
    for m in ui_machines(model):
        if m["kind"] != "ui":
            continue
        out = _outgoing(m)
        for sid, s in states_of(m).items():
            if s["kind"] in ("terminal", "wait") or s.get("has_timeout") or _is_loading(s):
                continue
            exits = out.get(sid, [])
            if any(_user_step(t) for t in exits):
                continue
            if not exits and s["kind"] != "error":
                continue  # dead-end-state reports it already
            what = "an error screen with no retry, back or close" if s["kind"] == "error" else \
                "only the system can move on from it"
            yield finding("ui-dead-end-screen", "experience", "medium" if s["kind"] == "error" else "low",
                          f"Screen `{sid}` in `{m['id']}` has no way out for the person using it: {what}.",
                          machine=m["id"], subject=sid, layer=m["layer"], evidence=ev(s),
                          suggestion="Give the person a way on: retry, back, close or a link home.")


@check("ui-destructive-unconfirmed", "experience")
def _ui_destructive(model):
    """A UI action that deletes, cancels or cannot be reversed, with no confirm step and no undo."""
    for m in ui_machines(model):
        st, out = states_of(m), _outgoing(m)
        for t in m["transitions"]:
            if not _user_step(t) or not _has(DESTRUCTIVE_STEMS, t["id"], t.get("event"), t.get("action")):
                continue
            frm = st.get(t["from"])
            if (_has(CONFIRM_STEMS, *_label(frm), *_label(st.get(t["to"])), t.get("event"), t.get("guard"))
                    or any(_has(CONFIRM_STEMS, a) for a in t.get("auth") or [])):
                continue  # the action is the answer to a confirm step, or opens one
            after = reachable(m, {t["to"]})
            if any(_has(UNDO_STEMS, n["id"], n.get("event")) for s in after for n in out.get(s, [])):
                continue
            yield finding("ui-destructive-unconfirmed", "experience", "medium",
                          f"The UI action `{t['id']}` in `{m['id']}` looks destructive (`{t.get('event', '')}`), "
                          "but it has no confirm step before it and no undo after it.",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Ask before it happens (say what will be lost), or let the person undo it for a "
                                     "while afterwards. Undo is usually kinder than a dialog.")


def _parse_ref(ref: str) -> tuple[str, str, str] | None:
    for sep in ("#", "@"):
        if sep in ref:
            m, x = ref.rsplit(sep, 1)
            return m, sep, x
    return None


def user_steps(model: dict[str, Any], starts: list[tuple[str, str]], goal_ref: str, index: dict, succ: dict,
               limit: int = 20000) -> tuple[int, list[tuple[str, str]]] | None:
    """Fewest user steps (UI transitions) from any start to the goal, and the path. A step the
    system takes on its own costs nothing; only what the person has to do counts."""
    parsed = _parse_ref(goal_ref)
    if not parsed:
        return None
    gm, sep, gx = parsed

    def goal(node):
        m, t = index[node]
        return node == (gm, gx) if sep == "#" else (m["id"] == gm and t["to"] == gx)

    cost: dict[tuple, int] = {}
    parent: dict[tuple, tuple | None] = {}
    dq: deque = deque()
    for s in starts:
        if s in index:
            c = 1 if _user_step(index[s][1]) else 0
            if c < cost.get(s, 1 << 30):
                cost[s], parent[s] = c, None
                (dq.appendleft if c == 0 else dq.append)(s)
    done: set = set()
    while dq:
        if len(done) >= limit:
            note_cut_short(model, f"user-steps search to {goal_ref} (limit {limit})")
            break
        cur = dq.popleft()
        if cur in done:
            continue
        done.add(cur)
        if goal(cur):
            path, c = [], cur
            while c is not None:
                path.append(c)
                c = parent[c]
            return cost[cur], list(reversed(path))
        for nxt in succ.get(cur, []):
            if nxt not in index or nxt in done:
                continue
            w = 1 if _user_step(index[nxt][1]) else 0
            if cost[cur] + w < cost.get(nxt, 1 << 30):
                cost[nxt], parent[nxt] = cost[cur] + w, cur
                (dq.appendleft if w == 0 else dq.append)(nxt)
    return None


@check("ui-friction", "experience")
def _ui_friction(model):
    """The fewest steps a person must take to reach each `must` capability of the mission."""
    mission = model.get("mission") or {}
    musts = {c["id"]: c for c in mission.get("capabilities", []) if c["priority"] == "must"}
    if not musts:
        return
    limit = int((model.get("experience_settings") or {}).get("max_user_steps", DEFAULT_MAX_USER_STEPS))
    index, succ = _successors(model)
    ui_starts = [n for n, (m, t) in index.items() if t.get("entry") and _user_step(t) and not m.get("generated")]
    for e in model.get("expectations", []):
        cap = musts.get(e["for"])
        if not cap or e["kind"] != "reach" or not e.get("to"):
            continue
        starts = [(p[0], p[2]) for p in map(_parse_ref, e.get("from") or []) if p] or ui_starts
        if not starts:
            continue
        res = user_steps(model, starts, e["to"], index, succ)
        if res is None or res[0] <= limit:
            continue
        steps, path = res
        refs = [f"{a}#{b}" for a, b in path]
        yield finding("ui-friction", "experience", "medium" if steps > 2 * limit else "low",
                      f"Reaching must-have capability `{cap['id']}` ({cap['text'].rstrip('.')}) takes at least {steps} "
                      f"user steps, past the limit of {limit} (config `experience.max_user_steps`).",
                      subject=f"capability:{cap['id']}", layer="workflow",
                      evidence=[x for a, b in path if _user_step(index[(a, b)][1]) for x in ev(index[(a, b)][1])],
                      path=refs,
                      suggestion="Remove steps: defaults, remembered choices, fewer screens, or doing the work in "
                                 "the background. Raise the limit in config if this many steps is right here.")


def experience_bindings(model: dict[str, Any]) -> dict[str, str]:
    """Model ids (m@s, m#t) an experience item in the accepted mission is bound to -> the item id."""
    from .validate import experience_items
    out: dict[str, str] = {}
    for _sec, item in experience_items(model.get("mission")):
        for ref in item.get("binds", []):
            out.setdefault(ref, item["id"])
    return out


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
    model["search_cut_short"] = []
    for check_id, _cat, fn in CHECKS:
        if only and check_id not in only:
            continue
        for f in fn(model):
            found.setdefault(f["id"], f)
    model.pop("_transition_index", None)
    model.pop("_mission_eval", None)
    return sorted(found.values(), key=lambda f: (sev_rank(f["severity"]), f["check"], f["id"]))


VERIFIED = ("confirmed", "rejected", "uncertain", "reopened", "needs_decision")  # statuses that hold a verdict code changes can stale

VERDICT_KEYS = ("status", "verdict_reason", "verifier", "verdict_evidence", "verdict_records", "verdict_hashes", "verdict_severity", "fix",
                "fix_rejections", "fix_rounds_extra", "fix_rounds", "found_severity", "verdict_plain", "verdict_impact",
                "verdict_label_notes", "verdict_terms", "verdict_mechanism")


def _keep_fix_count(f: dict[str, Any], old: dict[str, Any]) -> None:
    """A finding sent back to candidate keeps how many fixes were rejected, so only a person (`retry`) lifts the cap."""
    for k in ("fix_rejections", "fix_rounds_extra", "fix_rounds"):
        if k in old:
            f[k] = old[k]


def _keep_severity(f: dict[str, Any], old: dict[str, Any]) -> None:
    """A finding sent back to candidate remembers the most severe rating it has had, so a verifier's raised
    severity still counts when deciding who checks it again."""
    f["found_severity"] = min(old.get("found_severity") or old["severity"], old["severity"], f["severity"], key=sev_rank)


def _code_changed(model: dict[str, Any], old: dict[str, Any]) -> bool:
    hashes = model.get("file_hashes") or {}
    return any(hashes.get(p) != sha for p, sha in (old.get("verdict_hashes") or {}).items())


GAP_LINE_SLACK = 10


def worth_verifying(f: dict[str, Any], verify_min: str) -> bool:
    """Sent to verifiers: as severe as verify_min or worse (by the more severe of what the check said and what a
    verifier ruled), or already holding a verdict that is not a rejection, so a recheck is never skipped."""
    if (f.get("previous_verdict") or {}).get("status") not in (None, "rejected"):
        return True
    sev = min(f.get("found_severity") or f["severity"], f["severity"], key=sev_rank)
    return sev_rank(sev) <= sev_rank(verify_min)


def _covers_gaps(f: dict[str, Any], verify_min: str) -> bool:
    """Any finding that is not rejected covers a gap, except a candidate that will never go to verifiers."""
    st = f.get("status", "candidate")
    if st == "rejected":
        return False
    return st != "candidate" or worth_verifying(f, verify_min)


def match_gaps(model: dict[str, Any], verify_min: str = "medium") -> None:
    """Mark a verifier-reported gap covered once a live finding points at the same code.

    Same file, a line within a few lines, and the same check when the gap names one. The
    gap stays open until then, so a miss cannot drop out of sight. A candidate that will never
    be verified (below verify_min) does not count.
    """
    live = [f for f in model.get("findings", []) if _covers_gaps(f, verify_min)]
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
                check_gap_move(g, "covered")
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
    if f["check"] == "promoted-opportunity":
        return f.get("subject") not in {o["id"] for o in model.get("opportunities_promoted", [])}
    return False


def analyse(model: dict[str, Any], only: set[str] | None = None,
            baseline: dict[str, str] | None = None, verify_min: str = "medium") -> dict[str, int]:
    """Re-derive findings, carrying verdicts over by finding id. Returns counts.

    With `only`, findings from checks that did not run are kept exactly as they were. A
    verdict on code that has changed since is dropped and the finding goes back to
    candidate, so it is verified again.

    With `baseline` (short file hashes from the last snapshot), a finding in an unchanged file
    that depends on a machine in a changed file goes back to candidate too, with `recheck`
    saying why (see delta.neighbour_reasons).
    """
    from . import checks_deploy, delta, mission, opportunities, simplify  # noqa: F401  (they register their checks; they import this module)
    previous = {f["id"]: f for f in model.get("findings", [])}
    fresh = run_checks(model, only)
    changed = delta.changed_files(model, baseline)
    carried = {f["id"]: f for f in fresh if previous.get(f["id"], {}).get("status", "candidate") in VERIFIED}
    reasons = delta.neighbour_reasons(model, list(carried.values()), changed)
    if len(reasons) > delta.MAX_NEIGHBOURS:
        keep = sorted(reasons, key=lambda i: (sev_rank(carried[i]["severity"]), i))
        reasons = {i: reasons[i] for i in keep[:delta.MAX_NEIGHBOURS]}
    for f in fresh:
        old = previous.get(f["id"])
        if not old:
            continue
        if old.get("status", "candidate") == "candidate":
            # Still waiting for its verdict: keep why it is waiting.
            for k in ("recheck", "previous_verdict", "found_severity"):
                if k in old:
                    f[k] = old[k]
            continue
        if f["id"] in reasons:
            f["previous_verdict"] = {"status": old["status"], "reason": old.get("verdict_reason", ""),
                                     "note": "a machine this finding depends on changed; verify again"}
            _keep_severity(f, old)
            _keep_fix_count(f, old)
            f["recheck"] = {"reason": reasons[f["id"]]}
            continue
        if old.get("status") in ("fixed", "resolved") and f.get("stale"):
            # A simplification carried out changes the files its proposal read; until the pass
            # runs again nothing can say whether it is done, so it stays as it was.
            f.update({k: old[k] for k in VERDICT_KEYS if k in old})
            continue
        if old.get("status") in ("fixed", "resolved"):
            # The finding is still there after a fix: reopen it.
            f.update({k: old[k] for k in ("verdict_reason", "verifier", "verdict_evidence", "verdict_records", "fix",
                                          "fix_rejections", "fix_rounds_extra", "fix_rounds", "found_severity",
                                          "verdict_plain", "verdict_impact", "verdict_label_notes", "verdict_terms")
                                if k in old})
            # How it happens was read from the code before the fix changed it: the account goes back to the model's
            # own until a verifier or explainer reads it again.
            # The fix itself changed the code: judge later changes against the code as it is now.
            now = model.get("file_hashes") or {}
            f["verdict_hashes"] = {p: now[p] for p in (old.get("verdict_hashes") or {}) if p in now}
            f["status"] = old["status"]
            move(f, "reopened")
        elif old.get("status", "candidate") != "candidate":
            if old.get("status") in VERIFIED and _code_changed(model, old):
                f["previous_verdict"] = {"status": old["status"], "reason": old.get("verdict_reason", ""),
                                         "note": "the code changed since this verdict; verify again"}
                _keep_severity(f, old)
                _keep_fix_count(f, old)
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
        elif old.get("status") in statuses("real") + ("fixed",):  # only what a verifier confirmed can be resolved
            fresh.append(move(dict(old), "resolved"))
        elif old.get("status") == "resolved":
            fresh.append(old)  # stays on the list, so it can be reopened if the code brings it back
        # a candidate, an uncertain or a rejected finding nobody acted on just drops away
    model["findings"] = fresh
    mission.adjust_findings(model)
    fresh = model["findings"]
    match_gaps(model, verify_min)
    mission.trace(model)
    counts: dict[str, int] = defaultdict(int)
    for f in fresh:
        counts[f["status"]] += 1
    return dict(counts)
