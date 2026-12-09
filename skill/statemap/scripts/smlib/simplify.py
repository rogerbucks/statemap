"""Simplification: what could be merged, removed or checked once instead of twice.

Two sources feed category `simplify`:

- **Checks over the model** (this module): states that behave identically, transitions
  that duplicate each other, machines that repeat another machine, and privilege checks
  that every path to them has already made. They are mechanical, so they stay low or info.
- **Proposals from the simplify pass** (statemap.simplify/1 records in `<OUT>/simplify/`):
  a strong-tier subagent reads one component and its tests and proposes removals and
  merges in code and tests. Each proposal becomes a finding, so a verifier checks it
  keeps behaviour before anyone acts on it, and the fix stage can carry it out.

Nothing here is a defect. A finding says "this can be smaller"; the verifier says whether
that is true without changing what the code does.

Fewer states is not always better. A state or transition that an experience item in the
mission is bound to (a signature moment, a confirmation the person relies on) is never
proposed for merging or removal: the model checks leave it out, and a proposal from the
pass that touches it is held as info, kept out of fix batches, until a person changes the
mission.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from .checks import (
    _successors,
    auth_rank,
    check,
    ev,
    expanded,
    experience_bindings,
    finding,
    initial_states,
    machines,
    proven_rank,
    states_of,
)
from .util import read_json, sha256_file, warn

SIMPLIFY_DIR = "simplify"
# Transition fields that make up its behaviour; ids, evidence and confidence do not.
BEHAVIOUR = ("event", "channel", "guard", "guard_expr", "auth", "action", "emits", "can_fail", "failure_to",
             "retries", "idempotent", "writes", "locked", "untrusted_input", "sink", "sanitises", "sanitised",
             "crosses_boundary", "propagates")
STATE_SHAPE = ("kind", "trust", "privilege", "requires", "has_timeout")
SEARCH_LIMIT = 20000


def _behaviour(t: dict[str, Any], frm: str, rename: dict[str, str] | None = None) -> str:
    """A transition's behaviour as a string; a move back to where it started is 'self'."""
    to = "self" if t["to"] == frm else (rename or {}).get(t["to"], t["to"])
    return json.dumps([to] + [t.get(k) for k in BEHAVIOUR], sort_keys=True, default=str)


@check("equivalent-states", "simplify")
def _equivalent_states(model):
    """Two states of one machine that leave the same way, for the same events, to the same
    places, and look the same (kind, trust, privilege): one could stand for both."""
    binds = experience_bindings(model)
    for m in machines(model, generated=False):
        st = states_of(m)
        out: dict[str, set[str]] = defaultdict(set)
        for frm, t in expanded(m):
            out[frm].add(_behaviour(t, frm))
        groups: dict[str, list[str]] = defaultdict(list)
        for sid, s in st.items():
            # One shared way out (both just "respond") is too common to mean anything.
            if len(out.get(sid, ())) < 2 or sid in initial_states(m):
                continue
            key = json.dumps([sorted(out[sid])] + [s.get(k) for k in STATE_SHAPE], default=str)
            groups[key].append(sid)
        for same in groups.values():
            same = sorted(s for s in same if f"{m['id']}@{s}" not in binds)
            if len(same) < 2:
                continue
            yield finding("equivalent-states", "simplify", "low",
                          f"States {', '.join(f'`{s}`' for s in same)} in `{m['id']}` behave the same: every way out of "
                          "each is identical. One state may do for all of them.",
                          machine=m["id"], subject=",".join(same), layer=m["layer"],
                          evidence=[e for s in same for e in ev(st[s])],
                          suggestion="Merge them if the difference carries no meaning (a status shown to users, an audit "
                                     "record); otherwise say what distinguishes them in the code.")


@check("duplicate-transition", "simplify")
def _duplicate_transitions(model):
    """Two transitions with different ids but the same start and the same behaviour."""
    binds = experience_bindings(model)
    for m in machines(model, generated=False):
        seen: dict[str, tuple[str, dict]] = {}
        reported: set[tuple[str, str]] = set()
        for frm, t in expanded(m):
            if t["from"] == "*":
                continue
            key = frm + "|" + _behaviour(t, frm)
            if key in seen and seen[key][1]["id"] != t["id"]:
                a = seen[key][1]
                pair = tuple(sorted((a["id"], t["id"])))
                if pair in reported or any(f"{m['id']}#{x}" in binds for x in pair):
                    continue
                reported.add(pair)
                yield finding("duplicate-transition", "simplify", "low",
                              f"`{pair[0]}` and `{pair[1]}` in `{m['id']}` do the same thing from `{frm}`: same event, "
                              "guard, checks and effects.",
                              machine=m["id"], subject="|".join(pair), layer=m["layer"], evidence=ev(a) + ev(t),
                              suggestion="Keep one handler and route both callers to it.")
            seen.setdefault(key, (frm, t))


def _shape(m: dict[str, Any]) -> str | None:
    """A machine's structure with its state names replaced by their order of discovery, so
    two copies of the same logic under different names compare equal."""
    start = sorted(initial_states(m))
    if not start or len(m["transitions"]) < 3:
        return None
    by_from = defaultdict(list)
    for frm, t in expanded(m):
        by_from[frm].append(t)
    rename: dict[str, str] = {}
    queue = deque(start)
    for s in start:
        rename[s] = f"s{len(rename)}"
    while queue:
        cur = queue.popleft()
        for t in sorted(by_from[cur], key=lambda t: (str(t.get("event")), t["to"])):
            if t["to"] not in rename:
                rename[t["to"]] = f"s{len(rename)}"
                queue.append(t["to"])
    edges = sorted(rename.get(frm, "?") + ">" + _behaviour(t, frm, rename) for frm, t in expanded(m))
    return json.dumps([m["kind"], edges])


@check("duplicate-machine", "simplify")
def _duplicate_machines(model):
    """Machines with the same structure and behaviour in different places: copied logic."""
    groups: dict[str, list[dict]] = defaultdict(list)
    bound_machines = {ref.split("#")[0].split("@")[0] for ref in experience_bindings(model)}
    for m in machines(model, generated=False):
        if m["id"] in bound_machines:
            continue  # merging it would merge the states an experience item is bound to
        shape = _shape(m)
        if shape:
            groups[shape].append(m)
    for same in groups.values():
        if len(same) < 2:
            continue
        ids = sorted(m["id"] for m in same)
        yield finding("duplicate-machine", "simplify", "low",
                      f"Machines {', '.join(f'`{i}`' for i in ids)} have the same states and moves under different names: "
                      "the logic looks copied.",
                      machine=ids[0], subject="|".join(ids), layer=same[0]["layer"],
                      evidence=[e for m in same for t in m["transitions"][:2] for e in ev(t)],
                      suggestion="Share one implementation, parameterised by what differs.")


@check("repeated-auth-check", "simplify")
def _repeated_auth(model):
    """A privilege check that every path to it has already proven.

    Reported as info: checking again is sometimes deliberate (defence in depth, a handler
    that can also be called from elsewhere). The finding asks the question; the verifier
    and the person answer it.
    """
    index, succ = _successors(model)
    arrive: dict[tuple, int] = {}  # lowest privilege any path arrives with, before the node's own checks
    for node, (m, t) in index.items():
        if not t.get("entry") or m.get("generated"):
            continue
        arrive[node] = min(arrive.get(node, 99), 0)
        queue, seen = deque([(node, proven_rank(model, t.get("auth")))]), set()
        while queue and len(seen) < SEARCH_LIMIT:
            cur, proven = queue.popleft()
            if (cur, proven) in seen:
                continue
            seen.add((cur, proven))
            for nxt in succ.get(cur, []):
                if nxt not in index:
                    continue
                arrive[nxt] = min(arrive.get(nxt, 99), proven)
                queue.append((nxt, max(proven, proven_rank(model, index[nxt][1].get("auth")))))
    order = model.get("privilege_order", [])
    for node, rank_in in arrive.items():
        m, t = index[node]
        if t.get("entry") or not t.get("auth") or m.get("generated"):
            continue
        # Only named privileges: a second proof of identity (mfa after a password, a password
        # asked again before a delete) is a different control, not a repeat.
        if any(a not in order for a in t["auth"]):
            continue
        own = proven_rank(model, t["auth"])
        if own and rank_in >= own and all(auth_rank(model, a) <= rank_in for a in t["auth"]):
            held = order[rank_in] if rank_in < len(order) else str(rank_in)
            yield finding("repeated-auth-check", "simplify", "info",
                          f"`{t['id']}` in `{m['id']}` checks {', '.join(f'`{a}`' for a in t['auth'])}, but every path to it "
                          f"has already proven `{held}` or more.",
                          machine=m["id"], subject=t["id"], layer=m["layer"], evidence=ev(t),
                          suggestion="Drop the repeated check only if nothing else calls this code; keep it if it is "
                                     "deliberate defence in depth, and say so in a comment.")


# ---------- the simplify pass ----------

def load_proposals(out: Path) -> tuple[list[dict[str, Any]], set[str]]:
    """Valid simplify records from <OUT>/simplify/, each proposal tagged with its component,
    and the components whose record could not be used (their findings are held, not resolved)."""
    from .validate import check_simplify
    folder = out / SIMPLIFY_DIR
    props: list[dict[str, Any]] = []
    unusable: set[str] = set()
    if not folder.exists():
        return props, unusable
    for path in sorted(folder.glob("*.json")):
        try:
            rec = read_json(path)
        except (OSError, ValueError):
            warn(f"{path.name}: not JSON; skipped")
            unusable.add(path.stem)
            continue
        errors = check_simplify(rec)
        if errors:
            warn(f"{path.name}: skipped: " + "; ".join(errors[:3]))
            comp = rec.get("component") if isinstance(rec, dict) else None
            unusable.add(comp if isinstance(comp, str) else path.stem)  # a non-string component must not reach the model
            continue
        props += [dict(p, component=rec["component"], covers=rec.get("covers", {})) for p in rec["proposals"]]
    return props, unusable


def attach(model: dict[str, Any], out: Path) -> None:
    props, unusable = load_proposals(out)
    model["simplify_proposals"] = props
    model["simplify_unusable"] = sorted(unusable)


def file_hash(model: dict[str, Any], rel: str) -> str | None:
    """A file's hash from the inventory or, for one it does not hold (tests the config
    ignores, say), from the repo itself. None when it is gone or outside the repo."""
    h = model.get("file_hashes", {}).get(rel)
    if h or not model.get("repo"):
        return h
    try:
        root = Path(model["repo"]).resolve()
        p = (root / rel).resolve()
        if not p.is_relative_to(root) or not p.is_file():
            return None
        return sha256_file(p)
    except (OSError, ValueError, TypeError):
        return None  # unreadable counts as gone: the pass is then stale, never a crash


def stale_files(model: dict[str, Any], covers: dict[str, str]) -> list[str]:
    """Files a pass read that have changed or gone since."""
    return [f for f, h in covers.items() if file_hash(model, f) != h]


SAVING_SEVERITY = [(200, "medium"), (30, "low")]
BIND_LINE_SLACK = 2


def protected_spans(model: dict[str, Any]) -> list[tuple[str, int, int, str, str]]:
    """(file, first line, last line, model ref, experience item) for every bound state and transition."""
    binds = experience_bindings(model)
    if not binds:
        return []
    spans = []
    for m in model["machines"]:
        for s in m["states"]:
            item = binds.get(f"{m['id']}@{s['id']}")
            spans += [(e["file"], e["line"], e.get("end_line") or e["line"], f"{m['id']}@{s['id']}", item)
                      for e in ev(s)] if item else []
        for t in m["transitions"]:
            item = binds.get(f"{m['id']}#{t['id']}")
            spans += [(e["file"], e["line"], e.get("end_line") or e["line"], f"{m['id']}#{t['id']}", item)
                      for e in ev(t)] if item else []
    return spans


def protected_by(spans: list[tuple[str, int, int, str, str]], evidence: list[dict]) -> tuple[str, str] | None:
    """The bound model element and experience item a proposal's evidence points into, if any."""
    for e in evidence:
        for file, lo, hi, ref, item in spans:
            if e["file"] == file and lo - BIND_LINE_SLACK <= e.get("line", 0) <= hi + BIND_LINE_SLACK:
                return ref, item
    return None


@check("simplify-proposal", "simplify")
def _proposals(model):
    used: dict[str, int] = {}
    spans = protected_spans(model)
    for p in model.get("simplify_proposals", []):
        stale = stale_files(model, p.get("covers", {}))
        saving = p.get("lines_saved", 0)
        sev = next((s for limit, s in SAVING_SEVERITY if saving >= limit), "info")
        if not p.get("evidence"):
            warn(f"simplify proposal {p.get('summary', '?')!r} has no evidence; skipped")
            continue
        first = p["evidence"][0]
        # The id comes from where the proposal points, not from the words the model chose,
        # so a re-run of the pass keeps verdicts; two at one place are numbered.
        base = f"{p['component']}:{p['kind']}:{first['file']}:{first.get('line', 0)}"
        used[base] = used.get(base, 0) + 1
        subject = base if used[base] == 1 else f"{base}#{used[base]}"
        note = ("(Stale: " + ", ".join(stale[:3]) + " changed since the pass read it; run `statemap brief simplify "
                f"{p['component']}` again.) ") if stale else ""
        f = finding("simplify-proposal", "simplify", sev,
                    f"{note}[{p['kind']}] {p['summary']}" + (f" (about {saving} lines fewer)" if saving else ""),
                    subject=subject, layer="code", evidence=p["evidence"], suggestion=p["how"])
        f.update(risk=p.get("risk", "low"), keeps_behaviour=p["keeps_behaviour"], stale=bool(stale))
        held = protected_by(spans, p["evidence"])
        if held:
            ref, item = held
            f.update(severity="info", protected_by=item,
                     message=f"(Held: it touches `{ref}`, which experience item `{item}` is bound to.) " + f["message"],
                     suggestion=f"Do not remove or merge this while the mission's experience item `{item}` binds it. "
                                "If it is no longer wanted, change the mission first.")
        yield f


def pass_state(out: Path, model: dict[str, Any], component: str) -> str:
    """missing (or unusable), stale (a file it read has changed or gone) or done."""
    from .validate import check_simplify
    path = out / SIMPLIFY_DIR / f"{component}.json"
    if not path.exists():
        return "missing"
    try:
        rec = read_json(path)
    except (OSError, ValueError):
        return "missing"
    if check_simplify(rec):
        return "missing"
    return "stale" if stale_files(model, rec.get("covers", {})) else "done"
