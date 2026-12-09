"""Feature planning: draft states before any code exists, and work-back plans to unmet capabilities.

A planned fragment (statemap.planned/1, in `<OUT>/planned/<id>.json`) holds draft machines,
states and transitions marked `planned: true`, for one mission capability. It is an
overlay: the real model is never changed. To check a design, this module merges the plan
over a copy of the real model, tags every element it adds with the plan id, and runs the
same checks. What the plan adds to the findings is a **design finding**: category `design`,
kept in `model["plans"]`, shown in its own report section, and never verified, listed in
tasks.md or sent to a fixer.

The work-back plan:

1. `workback_targets` finds each capability that is `missing` or `partial` and, with a
   backward search over the model's transition graph (no model call), the real states
   nearest its `reach` goal that the code already reaches: the anchors.
2. A strong-tier subagent drafts only the missing hops, working back from the goal to the
   anchor, as a planned fragment.
3. `plan_layout` orders the plan into milestones by distance from real code: a planned
   state is one step further than the state the plan reaches it from, and a transition sits
   in the milestone of the further of its two ends. Each milestone is checked with every
   earlier one applied, and must pass before the next counts as planned (`ready`, then
   `blocked` or `waiting`). Confidence falls with distance: high one step from real code,
   medium two, low beyond.
4. `S plan status` shows each milestone, the capabilities it moves to met, and which planned
   elements the code now carries (`landed`) or carries differently (`drift`).

Plans are proposals until a person runs `statemap plan accept <id>`, which also freezes the
milestone numbers so they do not shift as code lands.
"""

from __future__ import annotations

import copy
import json
import re
from collections import deque
from pathlib import Path
from typing import Any

from . import mission
from .checks import (
    _successors,
    expanded,
    experience_bindings,
    finding,
    initial_states,
    proven_rank,
    run_checks,
    states_of,
)
from .model import build_events, event_key, lift_architecture
from .util import SCHEMA_DIR, StatemapError, bundle_paths, now_iso, read_json, warn, write_json

PLANNED_DIR = "planned"
CONFIDENCE = ("high", "medium", "low")
SEVERITIES = ["critical", "high", "medium", "low", "info"]
ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
# What a copy of the model needs for the checks to run on it; findings and verdicts stay behind.
BASE_KEYS = ("schema", "bundle", "repo", "privilege_order", "experience_settings", "coverage", "file_hashes",
             "components", "machines", "links", "refs", "secrets_seen", "problems", "refs_unresolved",
             "mission", "expectations")


# ---------- reading plans ----------

def plan_dir(out: Path) -> Path:
    return out / PLANNED_DIR


def plan_paths(out: Path) -> list[Path]:
    d = plan_dir(out)
    return sorted(d.glob("*.json")) if d.is_dir() else []


def read_plan(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    from .validate import check_planned
    try:
        doc = read_json(path)
    except (OSError, ValueError) as exc:
        return None, [f"cannot read it as JSON: {exc}"]
    errors = check_planned(doc)
    if not errors and doc["id"] != path.stem:
        errors.append(f"id {doc['id']!r} must match the file name ({path.stem}.json)")
    return (doc if not errors else None), errors


def load_plans(out: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    plans, bad = [], []
    for path in plan_paths(out):
        doc, errors = read_plan(path)
        if errors:
            warn(f"{PLANNED_DIR}/{path.name}: not used: " + "; ".join(errors[:3]))
            bad.append({"file": path.name, "errors": errors[:8]})
        else:
            plans.append(doc)
    return plans, bad


def proposed_mission(out: Path) -> dict[str, Any] | None:
    path = out / mission.MISSION_PROPOSED
    if not path.exists():
        return None
    try:
        doc = read_json(path)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _real(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["id"]: m for m in model.get("machines", []) if not m.get("generated")}


def _plan_has(plan: dict[str, Any], ref: str) -> bool:
    m_id, sep, x = mission._parse(ref)
    for pm in plan["machines"]:
        if pm["id"] != m_id:
            continue
        if sep == "@" and any(s["id"] == x for s in pm["states"]):
            return True
        if sep == "#" and any(t["id"] == x for t in pm["transitions"]):
            return True
    return False


def model_errors(plan: dict[str, Any], model: dict[str, Any], accepted: dict[str, Any] | None,
                 proposed: dict[str, Any] | None) -> list[str]:
    """A plan against the model and the mission: what it names must be there."""
    errors: list[str] = []
    real = _real(model)
    for pm in plan["machines"]:
        rm = real.get(pm["id"])
        where = f"machine {pm['id']}"
        if pm.get("extends") and rm is None:
            errors.append(f"{where}: extends a machine that is not in the model (see `statemap machines`)")
            continue
        if pm.get("extends"):
            known = {s["id"] for s in pm["states"]} | set(states_of(rm))
            for t in pm["transitions"]:
                for key in ("from", "to", "failure_to"):
                    v = t.get(key)
                    if v and v != "*" and v not in known:
                        errors.append(f"{where} transition {t['id']}: {key} {v!r} is neither planned nor in the model")
    frozen = plan.get("milestones") or {}
    for ref in plan.get("removes", []):
        if not mission.ref_exists(model, ref) and f"-{ref}" not in frozen:
            errors.append(f"removes {ref}, which is not in the model")
    goal = plan["goal"]
    if not (mission.ref_exists(model, goal) or _plan_has(plan, goal)):
        errors.append(f"goal {goal} is neither in the model nor in the plan")
    if plan.get("anchor"):
        m_id, sep, x = mission._parse(plan["anchor"])
        if sep != "@" or m_id not in real or x not in states_of(real[m_id]):
            errors.append(f"anchor {plan['anchor']} must be a real state (machine@state) in the model")
    elif plan["kind"] == "workback":
        errors.append("a work-back plan needs an anchor: the real state it builds from (`statemap plan workback` lists them)")
    caps: dict[str, dict] = {}
    invs: set[str] = set()
    exp_ids: set[str] = set()
    from .validate import experience_items
    for ms in (accepted, proposed):
        for c in (ms or {}).get("capabilities", []):
            caps.setdefault(c["id"], c)
        invs |= {i["id"] for i in (ms or {}).get("invariants", [])}
        exp_ids |= {item["id"] for _s, item in experience_items(ms)}
    if plan["capability"] not in caps:
        errors.append(f"capability {plan['capability']!r} is not in the mission (`statemap plan feature` proposes one)")
    for c in plan.get("constraints", []):
        if c["invariant"] not in invs:
            errors.append(f"constraint names {c['invariant']!r}, which is not an invariant in the mission")
    for x in plan.get("keeps_experience", []):
        if x not in exp_ids:
            errors.append(f"keeps_experience names {x!r}, which is not an experience item in the mission")
    return errors


# ---------- the real graph: what the code reaches, and the backward search ----------

def _machine_depths(m: dict[str, Any]) -> dict[str, int]:
    """Steps from the machine's initial states, inside the machine."""
    start = initial_states(m)
    depth = {s: 0 for s in start}
    queue = deque(start)
    adj: dict[str, list[str]] = {}
    for frm, t in expanded(m):
        adj.setdefault(frm, []).append(t["to"])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, []):
            if nxt not in depth:
                depth[nxt] = depth[cur] + 1
                queue.append(nxt)
    return depth


def reached_states(model: dict[str, Any]) -> dict[tuple[str, str], int]:
    """Real states some path from an entry point gets to -> steps from the machine's start.

    A state counts when a traversed transition moves into it, or when it is the initial
    state an entry transition starts from. An entry from any other state does not make that
    state reached (a restore route does not show anything ever archives).
    """
    index, succ = _successors(model)
    starts = mission._starts(model, index, None)
    seen = set(starts)
    queue = deque(starts)
    while queue:
        node = queue.popleft()
        for nxt in succ.get(node, []):
            if nxt in index and nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    depths = {m["id"]: _machine_depths(m) for m in model.get("machines", []) if not m.get("generated")}
    reached: dict[tuple[str, str], int] = {}
    for node in seen:
        m, t = index[node]
        if m.get("generated"):
            continue
        for s in (t["to"], t.get("failure_to")):
            if s:
                reached[(m["id"], s)] = depths.get(m["id"], {}).get(s, 0)
        if node in starts and t["from"] in initial_states(m):
            reached[(m["id"], t["from"])] = 0
    return reached


def _tokens(text: str) -> set[str]:
    words = re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "").lower())
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words if len(w) > 2}


def anchors(model: dict[str, Any], goal: str | None, text: str = "", limit: int = 5) -> dict[str, Any]:
    """The real states nearest a goal that the code already reaches.

    With a goal in the model: a backward search from the goal over the transition graph
    gives every state from which existing code would carry on to it (a landing), with the
    hops left. An anchor is a reached state; the best pairs are in the same machine as their
    landing, then the same component, with the fewest hops left and the anchor furthest
    along its machine. With no goal in the model: reached states ranked by words shared with
    the capability, then by how far along their machine they are.
    """
    reached = reached_states(model)
    real = _real(model)
    comp = {mid: m.get("component") for mid, m in real.items()}
    if goal and mission.ref_exists(model, goal):
        index, succ = _successors(model)
        pred: dict[tuple, list[tuple]] = {}
        for a, bs in succ.items():
            for b in bs:
                pred.setdefault(b, []).append(a)
        g_m, sep, g_x = mission._parse(goal)
        is_goal = mission._goal(goal)
        dist: dict[tuple, int] = {}
        towards: dict[tuple, tuple | None] = {}
        queue = deque()
        for node, (m, t) in index.items():
            if not m.get("generated") and is_goal(node, m, t):
                dist[node], towards[node] = 1, None
                queue.append(node)
        while queue:
            cur = queue.popleft()
            for p in pred.get(cur, []):
                if p in index and p not in dist and not index[p][0].get("generated"):
                    dist[p], towards[p] = dist[cur] + 1, cur
                    queue.append(p)
        landing: dict[tuple[str, str], tuple[int, list[str]]] = {}
        if sep == "@":
            landing[(g_m, g_x)] = (0, [])
        for node, d in sorted(dist.items(), key=lambda kv: kv[1]):
            m, t = index[node]
            if t["from"] == "*":
                continue
            path, cur = [], node
            while cur is not None:
                path.append(f"{cur[0]}#{cur[1]}")
                cur = towards[cur]
            key = (m["id"], t["from"])
            if key not in landing or d < landing[key][0]:
                landing[key] = (d, path)
        already = sorted(f"{a}@{b}" for a, b in landing if (a, b) in reached)
        if already:
            return {"goal": goal, "goal_in_model": True, "reachable": True, "anchors": [],
                    "note": "the code already reaches a state that leads to the goal (" + ", ".join(already[:3])
                            + "): what is missing is on that path (a privilege check, a test, a defect), so plan "
                              "`change: true` edits to its transitions rather than new hops"}
        rows = []
        for (am, ast), depth in reached.items():
            best = None
            for (lm, lst), (hops, path) in landing.items():
                gap = 0 if am == lm else 1 if comp.get(am) and comp.get(am) == comp.get(lm) else 2
                score = (gap, hops, -depth, lm, lst)
                if best is None or score < best[0]:
                    best = (score, lm, lst, hops, path, gap)
            if best:
                rows.append(best + ((am, ast),))
        rows.sort(key=lambda r: (r[0], r[-1]))
        out = []
        for _score, lm, lst, hops, path, gap, (am, ast) in rows[:limit]:
            out.append({"anchor": f"{am}@{ast}", "landing": f"{lm}@{lst}", "hops_after_landing": hops,
                        "existing_path": path, "estimated_missing_hops": 1 if gap == 0 else 2,
                        "confidence": CONFIDENCE[min(gap, 2)],
                        "why": ("same machine as the goal" if gap == 0 else "same component" if gap == 1
                                else "nearest reached state elsewhere")})
        return {"goal": goal, "goal_in_model": True, "reachable": False, "anchors": out,
                "note": "" if out else "the code reaches no state at all (no entry points?)"}
    words = _tokens(text) | (_tokens(goal) if goal else set())
    scored = []
    for (am, ast), depth in reached.items():
        overlap = len(words & (_tokens(am) | _tokens(ast)))
        scored.append(((-overlap, -depth, am, ast), overlap))
    scored.sort()
    out = [{"anchor": f"{am}@{ast}", "landing": None, "hops_after_landing": None, "existing_path": [],
            "estimated_missing_hops": None, "confidence": "low" if overlap == 0 else "medium",
            "why": (f"shares {overlap} word(s) with the capability" if overlap else "furthest along its machine")}
           for (_neg, _d, am, ast), overlap in scored[:limit]]
    return {"goal": goal, "goal_in_model": False, "reachable": False, "anchors": out,
            "note": "the goal is not in the model yet: the drafter designs it as well as the hops to it"}


def workback_targets(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Every missing or partial capability with its goal and anchors."""
    if not model.get("mission"):
        return []
    exps = model.get("expectations", [])
    out = []
    for row in mission.evaluate(model):
        if row["kind"] != "capability" or row["status"] not in ("missing", "partial"):
            continue
        mine = [e for e in exps if e["for"] == row["id"]]
        goal = next((e["to"] for e in mine if e["kind"] == "reach" and e.get("to")), None)
        res = anchors(model, goal, row["text"])
        out.append({"capability": row["id"], "text": row["text"], "priority": row["priority"], "status": row["status"],
                    "reasons": row["reasons"], "path": row.get("path", []), **res})
    return out


# ---------- milestones ----------

def _key(kind: str, machine: str, eid: str) -> str:
    return f"-{eid}" if kind == "removal" else f"{machine}@{eid}" if kind == "state" else f"{machine}#{eid}"


def _same_move(real_t: dict[str, Any], plan_t: dict[str, Any]) -> bool:
    """A real transition the code may carry a planned one as: the same id, or the same
    from, to and event (a different event between the same states is a different route)."""
    if real_t.get("planned"):
        return False
    return real_t["id"] == plan_t["id"] or (
        real_t["from"] == plan_t["from"] and real_t["to"] == plan_t["to"]
        and real_t.get("event") == plan_t.get("event"))


def _without_plan(model: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """The model with what the code already carries of this plan taken out, so milestone
    numbers stay put as the plan lands: they measure distance from the code before it."""
    machines = copy.deepcopy([m for m in model.get("machines", []) if not m.get("generated")])
    by_id = {m["id"]: m for m in machines}
    for pm in plan["machines"]:
        m = by_id.get(pm["id"])
        if m is None:
            continue
        if pm.get("planned"):
            machines.remove(m)
            continue
        for t in pm["transitions"]:
            if not t.get("change"):
                m["transitions"] = [x for x in m["transitions"] if not _same_move(x, t)]
        for st in pm["states"]:
            _remove(machines, f"{pm['id']}@{st['id']}")
    return dict(model, machines=machines, events=build_events(machines))


def _levels(plan: dict[str, Any], model: dict[str, Any], reached: dict[tuple[str, str], int]) -> dict[tuple, int]:
    """Distance of every state from real code through the plan: reached states 0, then one more per planned hop."""
    real = _real(model)
    INF = 1 << 30
    level: dict[tuple[str, str], int] = {n: 0 for n in reached}
    edges: list[tuple[tuple, tuple, int]] = []
    emitters: dict[str, list[tuple[str, str]]] = {}
    for m in real.values():
        for frm, t in expanded(m):
            for e in t.get("emits", []):
                emitters.setdefault(event_key(e.get("channel", "signal"), e["event"]), []).append((m["id"], frm))
    for pm in plan["machines"]:
        for t in pm["transitions"]:
            for e in t.get("emits", []):
                emitters.setdefault(event_key(e.get("channel", "signal"), e["event"]), []).append((pm["id"], t["from"]))
    # Real hops carry a level on unchanged: a real state the plan reaches passes it to its real successors.
    for m in real.values():
        for frm, t in expanded(m):
            for to in (t["to"], t.get("failure_to")):
                if to:
                    edges.append(((m["id"], frm), (m["id"], to), 0))
            for e in t.get("emits", []):
                for pm in plan["machines"]:
                    for pt in pm["transitions"]:
                        if event_key(pt.get("channel", "internal"), pt["event"]) == event_key(
                                e.get("channel", "signal"), e["event"]) and pt["from"] != "*":
                            edges.append(((m["id"], frm), (pm["id"], pt["from"]), 0))
    for pm in plan["machines"]:
        mid, rm = pm["id"], real.get(pm["id"])
        kinds = {s["id"]: s["kind"] for s in (rm or {}).get("states", [])} | {s["id"]: s["kind"] for s in pm["states"]}
        if rm is None:
            inits = set(pm.get("initial", [])) | {s["id"] for s in pm["states"] if s["kind"] == "initial"}
            for s in inits:
                outs = [t for t in pm["transitions"] if t["from"] in (s, "*")]
                if any(t.get("entry") for t in outs):
                    level.setdefault((mid, s), 0)
                for t in outs:
                    for src in emitters.get(event_key(t.get("channel", "internal"), t["event"]), []):
                        edges.append((src, (mid, s), 0))
        for t in pm["transitions"]:
            froms = [t["from"]] if t["from"] != "*" else sorted(x for x, k in kinds.items() if k != "terminal" and x != t["to"])
            for f in froms:
                for to in (t["to"], t.get("failure_to")):
                    if to:
                        edges.append(((mid, f), (mid, to), 1))
    for _ in range(len(edges) + 1):
        changed = False
        for a, b, w in edges:
            if a in level and level[a] + w < level.get(b, INF):
                level[b] = level[a] + w
                changed = True
        if not changed:
            break
    return level


def _distance(e: dict[str, Any], level: dict[tuple, int]) -> int | None:
    """An element's distance from real code: a state's own level, a transition's further end."""
    INF = 1 << 30
    mid, spec = e["machine"], e["spec"]
    if e["kind"] == "removal":
        return 1
    if e["kind"] == "state":
        lv = level.get((mid, e["id"]))
        return None if lv is None else max(1, lv)
    lf = min((level.get((mid, f), INF) for f in e["froms"]), default=INF)
    lt = max(level.get((mid, x), INF) for x in (spec["to"], spec.get("failure_to")) if x)
    return None if INF in (lf, lt) else max(1, lf, lt)


def plan_layout(plan: dict[str, Any], model: dict[str, Any],
                reached: dict[tuple[str, str], int] | None = None) -> dict[str, Any]:
    """Each planned element with its milestone and confidence.

    Milestones come from the distance to the code as it was before the plan (its landed parts
    taken out), so they do not shift as it lands; confidence from the distance to the code as
    it is now, so it rises as the plan lands. Frozen numbers (set by accept) win.
    """
    reached = reached_states(model) if reached is None else reached
    before = _without_plan(model, plan)
    lv_before = _levels(plan, before, reached_states(before))
    lv_now = _levels(plan, model, reached)
    kinds_of = {}
    for pm in plan["machines"]:
        rm = _real(model).get(pm["id"])
        kinds_of[pm["id"]] = {s["id"]: s["kind"] for s in (rm or {}).get("states", [])} | \
            {s["id"]: s["kind"] for s in pm["states"]}
    elements: list[dict[str, Any]] = []
    for pm in plan["machines"]:
        for s in pm["states"]:
            elements.append({"kind": "state", "machine": pm["id"], "id": s["id"], "spec": s})
        kinds = kinds_of[pm["id"]]
        for t in pm["transitions"]:
            froms = [t["from"]] if t["from"] != "*" else sorted(x for x, k in kinds.items() if k != "terminal" and x != t["to"])
            elements.append({"kind": "transition", "machine": pm["id"], "id": t["id"], "spec": t, "froms": froms,
                             "change": bool(t.get("change"))})
    for ref in plan.get("removes", []):
        elements.append({"kind": "removal", "machine": mission._parse(ref)[0], "id": ref, "spec": {}})
    for e in elements:
        e["raw"] = _distance(e, lv_before)
        e["level"] = _distance(e, lv_now)
    frozen = plan.get("milestones") or {}
    ranks = sorted({e["raw"] for e in elements if e["raw"] is not None})
    number = {r: i + 1 for i, r in enumerate(ranks)}
    count = max(len(ranks), max(frozen.values(), default=0), 1)
    for e in elements:
        e["ref"] = _key(e["kind"], e["machine"], e["id"])
        e.pop("froms", None)
        e["orphan"] = e["raw"] is None and e["level"] is None
        e["milestone"] = frozen.get(e["ref"]) or (number[e["raw"]] if e["raw"] is not None else count)
        dist = e["level"] if e["level"] is not None else 3
        e["confidence"] = CONFIDENCE[min(max(dist, 1), 3) - 1]
    count = max([e["milestone"] for e in elements] or [1])
    return {"elements": elements, "milestones": count}


# ---------- landed and drift ----------

# Fields compared as the code must carry them. guard and action are free text the extractor
# words its own way, so they are not compared.
_MOVE_FIELDS = ("from", "to", "event", "channel", "failure_to", "can_fail", "entry", "retries")


def _emit_keys(t: dict[str, Any]) -> set[str]:
    return {event_key(e.get("channel", "signal"), e["event"]) for e in t.get("emits", [])}


def _move_diffs(plan_t: dict[str, Any], real_t: dict[str, Any], model: dict[str, Any],
                change: bool = False) -> list[str]:
    """How the code's transition differs from the plan's, for every field the plan sets."""
    diffs = []
    for key in _MOVE_FIELDS:
        if key in plan_t and plan_t.get(key) != real_t.get(key):
            diffs.append(f"{key} is `{real_t.get(key)}` in the code, `{plan_t.get(key)}` in the plan")
    missing = _emit_keys(plan_t) - _emit_keys(real_t)
    if missing:
        diffs.append("the code does not emit " + ", ".join(sorted(missing)))
    if "auth" in plan_t:
        have, want = proven_rank(model, real_t.get("auth")), proven_rank(model, plan_t.get("auth"))
        if have < want or (change and have != want):
            diffs.append(f"the code checks {real_t.get('auth') or 'nothing'}, the plan {plan_t.get('auth') or 'nothing'}")
    return diffs


def element_status(e: dict[str, Any], model: dict[str, Any]) -> tuple[str, str]:
    """pending (not in the code yet), landed (the code carries it as planned) or drift (differently)."""
    if e["kind"] == "removal":
        return ("pending", "") if mission.ref_exists(model, e["id"]) else ("landed", "removed from the code")
    rm = _real(model).get(e["machine"])
    if rm is None:
        return "pending", ""
    if e["kind"] == "state":
        s = states_of(rm).get(e["id"])
        if s is None:
            return "pending", ""
        if s["kind"] != e["spec"]["kind"]:
            return "drift", f"the code has it as {s['kind']}, the plan as {e['spec']['kind']}"
        return "landed", ""
    t = e["spec"]
    by_id = {x["id"]: x for x in rm["transitions"]}
    if e.get("change"):
        if t["id"] not in by_id:
            return "drift", "the transition it changes is no longer in the code"
        diffs = _move_diffs(t, by_id[t["id"]], model, change=True)
        return ("pending", "; ".join(diffs)) if diffs else ("landed", "")
    if t["id"] in by_id:
        diffs = _move_diffs(t, by_id[t["id"]], model)
        return ("drift", "; ".join(diffs)) if diffs else ("landed", "")
    same = [x for x in rm["transitions"] if _same_move(x, t)]
    if same:
        diffs = _move_diffs(t, same[0], model)
        return ("drift", f"as `{same[0]['id']}`: " + "; ".join(diffs)) if diffs else ("landed", f"as `{same[0]['id']}`")
    return "pending", ""


# ---------- the overlay ----------

def _component_of(plan: dict[str, Any], pm: dict[str, Any], real: dict[str, dict]) -> str:
    if pm.get("component"):
        return pm["component"]
    if plan.get("anchor"):
        am = real.get(mission._parse(plan["anchor"])[0])
        if am:
            return am.get("component") or "planned"
    return "planned"


def _remove(machines: list[dict[str, Any]], ref: str) -> None:
    m_id, sep, x = mission._parse(ref)
    m = next((mm for mm in machines if mm["id"] == m_id), None)
    if m is None:
        return
    if sep == "#":
        m["transitions"] = [t for t in m["transitions"] if t["id"] != x]
        return
    m["states"] = [s for s in m["states"] if s["id"] != x]
    m["initial"] = [s for s in m.get("initial", []) if s != x]
    m["transitions"] = [t for t in m["transitions"] if x not in (t["from"], t["to"])]
    for t in m["transitions"]:
        if t.get("failure_to") == x:
            t.pop("failure_to")


def overlay(model: dict[str, Any], items: list[tuple[dict, dict, int]],
            proposed: dict[str, Any] | None = None) -> dict[str, Any]:
    """A copy of the real model with each plan applied up to a milestone (0: none of it).

    Elements the code already carries (landed or drifted) are left as the code has them: the
    code wins. Everything added carries `planned: <plan id>`, its milestone and confidence.
    The mission gets the plan's capability (from mission.proposed.json if it is not accepted
    yet) and, where the capability has no reach binding, a provisional one to the plan's goal.
    """
    ov = {k: copy.deepcopy(model[k]) for k in BASE_KEYS if k in model}
    real = _real(model)
    machines = [m for m in ov.get("machines", []) if not m.get("generated")]
    by_id = {m["id"]: m for m in machines}
    for plan, layout, upto in items:
        pid = plan["id"]
        at = {e["ref"]: e for e in layout["elements"]}
        if upto >= 1:
            for ref in plan.get("removes", []):
                if at[f"-{ref}"]["milestone"] <= upto:
                    _remove(machines, ref)
        for pm in plan["machines"]:
            mine = [e for e in layout["elements"] if e["machine"] == pm["id"] and e["kind"] != "removal"
                    and e["milestone"] <= upto]
            if not mine:
                continue
            m = by_id.get(pm["id"])
            fresh = m is None
            if fresh:
                m = {"id": pm["id"], "layer": pm.get("layer", "workflow"), "kind": pm.get("kind", "workflow"),
                     "name": pm.get("name", pm["id"]), "component": _component_of(plan, pm, real), "initial": [],
                     "long_lived": False, "states": [], "transitions": [], "files": [], "evidence": [], "planned": pid}
                machines.append(m)
                by_id[m["id"]] = m
            have = states_of(m)
            for s in pm["states"]:
                e = at[f"{pm['id']}@{s['id']}"]
                if e["milestone"] <= upto and s["id"] not in have:
                    m["states"].append(dict(s, planned=pid, milestone=e["milestone"], evidence=[]))
            if fresh:
                ids = {s["id"] for s in m["states"]}
                m["initial"] = [s for s in pm.get("initial", []) if s in ids]
            by_t = {t["id"]: i for i, t in enumerate(m["transitions"])}
            for t in pm["transitions"]:
                e = at[f"{pm['id']}#{t['id']}"]
                if e["milestone"] > upto:
                    continue
                nt = {k: v for k, v in t.items() if k not in ("planned", "change", "why")}
                nt.update(planned=pid, milestone=e["milestone"], confidence=e["confidence"], evidence=[],
                          sources=["planned"])
                if t.get("change") and t["id"] in by_t:
                    old = m["transitions"][by_t[t["id"]]]
                    m["transitions"][by_t[t["id"]]] = dict(old, **{k: v for k, v in nt.items() if k not in ("evidence", "sources")},
                                                           sources=old.get("sources", []) + ["planned"])
                    continue
                if t["id"] in by_t or any(_same_move(x, t) for x in m["transitions"]):
                    continue  # the code carries it already (landed or drift): the code wins
                states = states_of(m)
                if all(x in states or x == "*" for x in (t["from"], t["to"])):
                    m["transitions"].append(nt)
                    by_t[t["id"]] = len(m["transitions"]) - 1
    comps = ov.setdefault("components", {})
    for m in machines:
        c = comps.setdefault(m["component"], {"files": [], "machines": []})
        if m["id"] not in c.setdefault("machines", []):
            c["machines"].append(m["id"])
    ov["machines"] = machines
    ov["events"] = build_events(machines)
    arch = lift_architecture(machines, ov["events"], comps)
    if len(arch["states"]) > 1:
        ov["machines"] = machines + [arch]
    _overlay_mission(ov, items, proposed)
    return ov


def _overlay_mission(ov: dict[str, Any], items: list[tuple[dict, dict, int]], proposed: dict[str, Any] | None) -> None:
    if not items:
        return
    ms = copy.deepcopy(ov.get("mission")) or {"schema": "statemap.mission/1", "capabilities": [], "invariants": []}
    caps = {c["id"]: c for c in ms.setdefault("capabilities", [])}
    exps = list(ov.get("expectations", []))
    for plan, _layout, _upto in items:
        cid = plan["capability"]
        if cid not in caps:
            src = next((c for c in (proposed or {}).get("capabilities", []) if c["id"] == cid), None)
            cap = copy.deepcopy(src) if src else {"id": cid, "text": plan.get("summary") or cid, "priority": "must"}
            ms["capabilities"].append(cap)
            caps[cid] = cap
        # A planned capability has no tests yet: met here means the design reaches it.
        caps[cid].pop("evidence_of_done", None)
        mine = [e for e in exps if e["for"] == cid]
        if not any(e["kind"] in ("reach", "exists") for e in mine):
            exps = [e for e in exps if not (e["for"] == cid and e["kind"] == "absent")]
            exps.append({"id": f"plan-{plan['id']}"[:64], "for": cid, "kind": "reach", "to": plan["goal"]})
    ov["mission"] = ms
    ov["expectations"] = exps


# ---------- design checks ----------

def _checked(ov: dict[str, Any]) -> list[dict[str, Any]]:
    from . import delta, opportunities, simplify  # noqa: F401  (they register their checks)
    ov["findings"] = run_checks(ov)
    mission.adjust_findings(ov)
    return ov["findings"]


def _rows(ov: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in mission.evaluate(ov)} if ov.get("mission") else {}


def _reachable(model: dict[str, Any], ref: str) -> bool:
    if not mission.ref_exists(model, ref):
        return False
    index, succ = _successors(model)
    return mission._eval_reach(model, {"to": ref}, index, succ)["status"] != "missing"


def _design(f: dict[str, Any], pid: str, k: int) -> dict[str, Any]:
    d = dict(f, id="D-" + f["id"].split("-", 1)[-1], check_category=f["category"], category="design",
             source="design", status="design", plan=pid, milestone=k)
    return d


def _experience_guard(model: dict[str, Any], base: dict[str, Any], ov: dict[str, Any], plan: dict[str, Any],
                      layout: dict[str, Any], k: int) -> list[dict[str, Any]]:
    """A plan must not drop an experience item that has states bound to it."""
    out = []
    removed = {e["id"] for e in layout["elements"] if e["kind"] == "removal" and e["milestone"] <= k}
    changed = {e["ref"] for e in layout["elements"] if e.get("change") and e["milestone"] <= k}
    kept = set(plan.get("keeps_experience", []))
    for ref, item in sorted(experience_bindings(model).items()):
        why = None
        if ref in removed:
            why = "the plan removes it"
        elif ref in changed and item not in kept:
            why = "the plan changes it and does not say it keeps the item (keeps_experience)"
        elif mission.ref_exists(base, ref) and not mission.ref_exists(ov, ref):
            why = "it is not in the model once the plan is applied"
        elif _reachable(base, ref) and not _reachable(ov, ref):
            why = "no path reaches it once the plan is applied"
        if why:
            out.append(finding("plan-drops-experience", "design", "high",
                               f"Plan `{plan['id']}` drops experience item `{item}`, carried by `{ref}`: {why}.",
                               machine=mission._parse(ref)[0], subject=f"{plan['id']}:{item}:{ref}", layer="workflow",
                               suggestion="Keep what carries the item, or agree a change to the mission's experience "
                                          "block with the person first."))
    return out


def _holds_every_step(f: dict[str, Any]) -> bool:
    """Findings that block a milestone even if a later one clears them: each milestone ships on its own."""
    return f["check"] == "mission-invariant" or f.get("category") == "security"


def _new_findings(found: list[dict[str, Any]], base: list[dict[str, Any]], rows: dict[str, dict],
                  base_rows: dict[str, dict]) -> list[dict[str, Any]]:
    """What the plan adds: a finding the base copy lacks, one it makes more severe, or an
    invariant the base already breaks that the plan breaks in a further way."""
    before = {f["id"]: f for f in base}
    out = []
    for f in found:
        old = before.get(f["id"])
        if old is None or SEVERITIES.index(f["severity"]) < SEVERITIES.index(old["severity"]):
            out.append(f)
        elif f["check"] == "mission-invariant":
            inv = (f.get("subject") or "").split(":", 1)[-1]
            if set(rows.get(inv, {}).get("reasons", [])) - set(base_rows.get(inv, {}).get("reasons", [])):
                out.append(f)
    return out


def evaluate_plan(plan: dict[str, Any], model: dict[str, Any], reached: dict[tuple[str, str], int],
                  proposed: dict[str, Any] | None) -> dict[str, Any]:
    """Each milestone checked with the earlier ones applied; landed and drift; what each moves to met."""
    layout = plan_layout(plan, model, reached)
    pid, cid = plan["id"], plan["capability"]
    for e in layout["elements"]:
        e["status"], e["detail"] = element_status(e, model)
    base = overlay(model, [(plan, layout, 0)], proposed)
    base_found = _checked(base)
    prev = base_rows = _rows(base)
    design: dict[str, dict[str, Any]] = {}
    milestones = []
    blocked = False
    last = layout["milestones"]
    checked = {}
    for k in range(1, last + 1):
        ov = overlay(model, [(plan, layout, k)], proposed)
        checked[k] = (ov, _checked(ov), _rows(ov))
    final_ids = {f["id"] for f in checked[last][1]}
    for k in range(1, last + 1):
        ov, found, rows = checked[k]
        new = [f for f in _new_findings(found, base_found, rows, base_rows)
               if not (f["check"] == "mission-capability" and f.get("subject") == f"capability:{cid}")]
        # A milestone's planned states get their way onward in the next one, so what a later
        # milestone clears is interim, not a design fault. Invariants and security hold at every step.
        interim = [f for f in new if k < last and f["id"] not in final_ids and not _holds_every_step(f)]
        here = [_design(f, pid, k) for f in new if f not in interim]
        here += [_design(f, pid, k) for f in _experience_guard(model, base, ov, plan, layout, k)]
        if k == last:
            for e in layout["elements"]:
                if e["orphan"]:
                    here.append(_design(finding(
                        "plan-orphan", "design", "medium",
                        f"Planned `{e['ref']}` in plan `{pid}` is not connected to real code: no state the code reaches "
                        "leads to it through the plan.", machine=e["machine"], subject=f"{pid}:{e['ref']}",
                        layer="workflow", suggestion="Add the hop from a real state, or drop the element."), pid, k))
            r = rows.get(cid)
            if not r or r["status"] != "met":
                why = " ".join(r["reasons"]) if r else "it is not in the mission"
                here.append(_design(finding(
                    "plan-goal-unreached", "design", "high",
                    f"With every milestone of plan `{pid}` applied, capability `{cid}` is "
                    f"{r['status'] if r else 'not evaluated'}: {why}", subject=f"{pid}:{cid}", layer="workflow",
                    path=(r or {}).get("path"),
                    suggestion="Add the missing hop or privilege check to the plan, or change its goal."), pid, k))
        for f in here:
            if f["id"] not in design:
                design[f["id"]] = f
            design[f["id"]].setdefault("milestones", [])
            if k not in design[f["id"]]["milestones"]:
                design[f["id"]]["milestones"].append(k)
        mine = [e for e in layout["elements"] if e["milestone"] == k]
        found_ids = {f["id"] for f in found}
        base_ids = {f["id"] for f in base_found}
        if mine and all(e["status"] == "landed" for e in mine):
            status = "landed"
        elif blocked:
            status = "waiting"
        elif here:
            status, blocked = "blocked", True
        else:
            status = "ready"
        milestones.append({
            "n": k, "status": status,
            "confidence": max((e["confidence"] for e in mine), key=CONFIDENCE.index, default="high"),
            "elements": [e["ref"] for e in mine],
            "moves_to_met": sorted(c for c, r in rows.items() if r["kind"] == "capability" and r["status"] == "met"
                                   and prev.get(c, {}).get("status") != "met"),
            "falls_from_met": sorted(c for c, r in rows.items() if r["kind"] == "capability" and r["status"] != "met"
                                     and prev.get(c, {}).get("status") == "met"),
            "resolves": sorted(base_ids - found_ids),
            "design_findings": sorted(f["id"] for f in here),
            "interim": sorted(f"{f['check']}: {f.get('subject') or f.get('machine') or ''}".rstrip(": ") for f in interim),
        })
        prev = rows
    counts = {s: sum(1 for e in layout["elements"] if e["status"] == s) for s in ("pending", "landed", "drift")}
    elements = [{k: v for k, v in e.items() if k not in ("spec", "raw")} for e in layout["elements"]]
    return {
        "id": pid, "kind": plan["kind"], "capability": cid, "goal": plan["goal"], "anchor": plan.get("anchor"),
        "summary": plan.get("summary", ""), "status": plan.get("status", "proposed"), "accepted": plan.get("accepted"),
        "confidence": max((e["confidence"] for e in layout["elements"]), key=CONFIDENCE.index, default="high"),
        "milestones": milestones, "elements": elements, "counts": counts,
        "design_findings": sorted(design.values(), key=lambda f: (SEVERITIES.index(f["severity"]), f["id"])),
        "questions": plan.get("questions", []),
    }


def _clashes(plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two accepted plans that plan the same id differently: the overlay can apply only one."""
    seen: dict[str, tuple[str, Any]] = {}
    out = []
    for p in plans:
        for pm in p["machines"]:
            items = [(f"{pm['id']}@{s['id']}", s.get("kind")) for s in pm["states"]]
            items += [(f"{pm['id']}#{t['id']}", json.dumps({k: v for k, v in t.items() if k != "why"}, sort_keys=True))
                      for t in pm["transitions"]]
            for ref, shape in items:
                if ref in seen and seen[ref][0] != p["id"] and seen[ref][1] != shape:
                    out.append(finding(
                        "plan-clash", "design", "high",
                        f"Plans `{seen[ref][0]}` and `{p['id']}` both plan `{ref}`, differently: only one can be applied.",
                        machine=pm["id"], subject=f"{seen[ref][0]}+{p['id']}:{ref}", layer="workflow",
                        suggestion="Rename one, or make one plan build on the other's version."))
                seen.setdefault(ref, (p["id"], shape))
    return out


def evaluate_all(model: dict[str, Any], out: Path) -> dict[str, Any] | None:
    """Every usable plan, and the accepted ones together. None when there are no plan files."""
    if not plan_paths(out):
        return None
    plans, unusable = load_plans(out)
    proposed = proposed_mission(out)
    reached = reached_states(model)
    rows, usable = [], []
    for p in plans:
        errors = model_errors(p, model, model.get("mission"), proposed)
        if errors:
            warn(f"{PLANNED_DIR}/{p['id']}.json: not used: " + "; ".join(errors[:3]))
            unusable.append({"file": f"{p['id']}.json", "errors": errors[:8]})
            continue
        usable.append(p)
        rows.append(evaluate_plan(p, model, reached, proposed))
    combined: dict[str, Any] = {"plans": [], "design_findings": []}
    accepted = [p for p in usable if p.get("status") == "accepted"]
    if len(accepted) > 1:
        layouts = [(p, plan_layout(p, model, reached)) for p in accepted]
        base = overlay(model, [(p, lay, 0) for p, lay in layouts], proposed)
        base_ids = {f["id"] for f in _checked(base)}
        alone = {f["id"].split("-", 1)[-1] for r in rows for f in r["design_findings"]}
        served = {f"capability:{p['capability']}" for p in accepted}
        full = overlay(model, [(p, lay, lay["milestones"]) for p, lay in layouts], proposed)
        both = "+".join(p["id"] for p in accepted)
        combined = {"plans": [p["id"] for p in accepted], "design_findings": [
            _design(f, both, 0) for f in _clashes(accepted) + [
                f for f in _checked(full)
                if f["id"] not in base_ids and f["id"].split("-", 1)[-1] not in alone
                and not (f["check"] == "mission-capability" and f.get("subject") in served)]]}
    return {"evaluated": now_iso(), "plans": rows, "combined": combined, "unusable": unusable}


def refresh(model: dict[str, Any], out: Path) -> dict[str, Any] | None:
    """Evaluate the plans into model["plans"] (or drop a stale copy when there are none)."""
    res = evaluate_all(model, out)
    if res is None:
        model.pop("plans", None)
    else:
        model["plans"] = res
    return res


def write_overlay(model: dict[str, Any], out: Path, name: str) -> Path | None:
    """<name>.planned.statemap.json: the real model with every usable plan fully applied, for inspection."""
    plans, _bad = load_plans(out)
    proposed = proposed_mission(out)
    reached = reached_states(model)
    items = []
    for p in plans:
        if not model_errors(p, model, model.get("mission"), proposed):
            lay = plan_layout(p, model, reached)
            items.append((p, lay, lay["milestones"]))
    if not items:
        return None
    ov = overlay(model, items, proposed)
    ov.update(bundle_role="planned-overlay", generated=now_iso(), plans_applied=[p["id"] for p, _l, _k in items],
              note="Derived: the real model with every usable plan applied. Regenerated by `statemap build "
                   "--with-planned`; do not hand-edit.")
    path = out / f"{name}.planned.statemap.json"
    write_json(path, ov)
    return path


def snapshot_rows(model: dict[str, Any]) -> dict[str, Any]:
    """What a scan snapshot keeps of each plan, so `statemap diff` can show progress."""
    return {r["id"]: {"status": r["status"], "capability": r["capability"],
                      "milestones": {str(m["n"]): m["status"] for m in r["milestones"]},
                      **r["counts"], "design": len(r["design_findings"])}
            for r in (model.get("plans") or {}).get("plans", [])}


# ---------- commands ----------

def _mission_for_edit(out: Path) -> dict[str, Any]:
    names = [mission.MISSION_PROPOSED, mission.MISSION_FILE]
    prop, acc = out / mission.MISSION_PROPOSED, out / mission.MISSION_FILE
    if prop.exists() and acc.exists() and acc.stat().st_mtime > prop.stat().st_mtime:
        names.reverse()  # mission.json was edited after the last proposal: build on it, not on the stale copy
    for name in names:
        path = out / name
        if path.exists():
            try:
                doc = read_json(path)
            except (OSError, ValueError) as exc:
                raise StatemapError(f"{name} is not JSON: {exc}") from None
            doc.pop("accepted", None)
            return doc
    raise StatemapError("no mission to add the feature to: write mission.json, or `statemap mission derive` and accept it")


def add_feature(out: Path, cap_id: str, text: str, priority: str = "must", actor: str | None = None) -> Path:
    """Propose a planned capability: it goes into mission.proposed.json for the person's yes."""
    if not ID.fullmatch(cap_id or ""):
        raise StatemapError(f"feature id {cap_id!r} must be lower case letters, digits, _ . - (up to 64)")
    if not (text or "").strip():
        raise StatemapError('plan feature needs the capability in words: statemap plan feature <id> "<text>"')
    doc = _mission_for_edit(out)
    if any(c["id"] == cap_id for c in doc.get("capabilities", [])):
        raise StatemapError(f"the mission already has capability {cap_id!r}")
    cap: dict[str, Any] = {"id": cap_id, "text": text.strip(), "priority": priority, "planned": True}
    if actor:
        cap["actor"] = actor
    doc.setdefault("capabilities", []).append(cap)
    from .validate import check_mission
    errors = check_mission(doc)
    if errors:
        raise StatemapError("the mission with this feature would not be valid: " + "; ".join(errors[:3]))
    path = out / mission.MISSION_PROPOSED
    write_json(path, doc)
    return path


def _constraint_lines(ms: dict[str, Any] | None, exps: list[dict[str, Any]]) -> list[str]:
    lines = []
    for inv in (ms or {}).get("invariants", []):
        bound = [e for e in exps if e["for"] == inv["id"] and e["kind"] == "never"]
        how = "; ".join(f"never into `{e['to']}`" + (f" unless from {e['unless_from']}" if e.get("unless_from") else "")
                        + (f" unless proving `{e['unless_privilege']}`" if e.get("unless_privilege") else "")
                        for e in bound) or "not bound to the model yet"
        lines.append(f"- [{inv['id']}] {inv['text']} ({how})")
    return lines or ["- (the mission has no invariants)"]


def _experience_lines(ms: dict[str, Any] | None) -> list[str]:
    from .shard import experience_lines
    return experience_lines(ms or {}) or ["- (the mission has no experience block)"]


def _anchor_lines(res: dict[str, Any]) -> list[str]:
    lines = [f"Goal: `{res.get('goal') or '(not in the model: design it)'}`"]
    if res.get("note"):
        lines.append(f"Note: {res['note']}")
    for a in res.get("anchors", []):
        lines.append(f"- anchor `{a['anchor']}` ({a['why']}; confidence {a['confidence']})"
                     + (f" -> land on `{a['landing']}`, then {a['hops_after_landing']} existing hop(s): "
                        + (" -> ".join(f"`{p}`" for p in a["existing_path"]) or "none, the landing is the goal")
                        + f"; about {a['estimated_missing_hops']} hop(s) to draft" if a.get("landing") else ""))
    return lines


def _brief(out: Path, cfg: dict[str, Any], template: str, name: str, values: dict[str, str]) -> Path:
    from .shard import _cmd, _fill, _q, _template, _write_brief
    model = _model(out, cfg)
    inv = read_json(out / "inventory.json") if (out / "inventory.json").exists() else None
    dig = out / "mission-digest.md"
    dig.write_text(mission.digest(model, inv), encoding="utf-8")
    target = plan_dir(out) / f"{values['PLAN_ID']}.json"
    values = dict(values, REPO=str(cfg["repo"]), DIGEST=str(dig), SCHEMA=str(SCHEMA_DIR / "planned.schema.json"),
                  TARGET=str(target), VALIDATE=_cmd(out) + f" validate --planned {_q(target)}",
                  STATUS=_cmd(out) + " plan status", MACHINES=_cmd(out) + " machines")
    return _write_brief(out, name, _fill(_template(template), values))


def _model(out: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    src = bundle_paths(out, cfg["name"])["source"]
    if not src.exists():
        raise StatemapError("no model yet: run `statemap build` first")
    model = read_json(src)
    mission.attach(model, out)
    return model


def brief_feature(out: Path, cfg: dict[str, Any], cap_id: str, text: str) -> Path:
    from .shard import fence
    model = _model(out, cfg)
    ms = model.get("mission") or proposed_mission(out)
    res = anchors(model, None, text)
    return _brief(out, cfg, "plan-feature", f"plan-feature-{cap_id}.md", {
        "PLAN_ID": cap_id, "CAPABILITY": cap_id, "TEXT": fence(text),
        "ANCHORS": fence("\n".join(_anchor_lines(res))),
        "INVARIANTS": fence("\n".join(_constraint_lines(ms, model.get("expectations", [])))),
        "EXPERIENCE": fence("\n".join(_experience_lines(ms))),
    })


def brief_workback(out: Path, cfg: dict[str, Any], target: dict[str, Any]) -> Path:
    from .shard import fence
    model = _model(out, cfg)
    ms = model.get("mission")
    cid = target["capability"]
    return _brief(out, cfg, "plan-workback", f"plan-workback-{cid}.md", {
        "PLAN_ID": cid, "CAPABILITY": cid,
        "TEXT": fence(f"{target['text']} ({target['priority']}; now {target['status']})\n"
                      + "\n".join(f"- {r}" for r in target["reasons"])),
        "ANCHORS": fence("\n".join(_anchor_lines(target))),
        "INVARIANTS": fence("\n".join(_constraint_lines(ms, model.get("expectations", [])))),
        "EXPERIENCE": fence("\n".join(_experience_lines(ms))),
    })


def accept(out: Path, model: dict[str, Any], pid: str) -> dict[str, Any]:
    """A person's yes: status accepted, and the milestone numbers frozen."""
    path = plan_dir(out) / f"{pid}.json"
    if not ID.fullmatch(pid or "") or not path.exists():
        raise StatemapError(f"no plan {pid!r} in {PLANNED_DIR}/ (`statemap plan status` lists them)")
    doc, errors = read_plan(path)
    if errors:
        raise StatemapError(f"{path.name} has errors: " + "; ".join(errors[:3]))
    errors = model_errors(doc, model, model.get("mission"), proposed_mission(out))
    if errors:
        raise StatemapError(f"{path.name} does not fit the model or mission: " + "; ".join(errors[:3]))
    caps = {c["id"] for c in (model.get("mission") or {}).get("capabilities", [])}
    if doc["capability"] not in caps:
        raise StatemapError(f"capability {doc['capability']!r} is only proposed: show the person "
                            f"{mission.MISSION_PROPOSED} and run `statemap mission accept` first")
    layout = plan_layout(doc, model)
    doc["milestones"] = {e["ref"]: e["milestone"] for e in layout["elements"]}
    doc.update(status="accepted", accepted=now_iso())
    write_json(path, doc)
    return doc


def status_lines(res: dict[str, Any] | None) -> list[str]:
    if res is None:
        return ["no plans: `statemap plan workback` (unmet capabilities) or `statemap plan feature <id> \"<text>\"`"]
    lines = []
    for r in res["plans"]:
        tag = "accepted" if r["status"] == "accepted" else "PROPOSAL (needs a person's yes: statemap plan accept)"
        lines.append(f"plan {r['id']} ({r['kind']}, {tag}) for capability {r['capability']}: goal {r['goal']}"
                     + (f", anchor {r['anchor']}" if r.get("anchor") else "") + f"; confidence {r['confidence']}")
        if r["summary"]:
            lines.append(f"  {r['summary']}")
        for m in r["milestones"]:
            lines.append(f"  milestone {m['n']}: {m['status']:<8} confidence {m['confidence']:<6} "
                         f"moves to met: {', '.join(m['moves_to_met']) or '-'}"
                         + (f"; falls from met: {', '.join(m['falls_from_met'])}" if m["falls_from_met"] else "")
                         + (f"; resolves {len(m['resolves'])} finding(s)" if m["resolves"] else ""))
            for ref in m["elements"]:
                e = next(x for x in r["elements"] if x["ref"] == ref)
                lines.append(f"    {e['status']:<8} {ref}" + (f" ({e['detail']})" if e["detail"] else "")
                             + (" (not connected to real code)" if e["orphan"] else ""))
            for fid in m["design_findings"]:
                f = next(x for x in r["design_findings"] if x["id"] == fid)
                lines.append(f"    design {f['severity']} {f['check']} {fid}: {f['message']}")
        c = r["counts"]
        lines.append(f"  elements: {c['pending']} pending, {c['landed']} landed, {c['drift']} drift; "
                     f"design findings: {len(r['design_findings'])}")
        for q in r["questions"]:
            lines.append(f"  question: {q}")
    comb = res.get("combined") or {}
    if comb.get("plans"):
        lines.append(f"accepted plans together ({', '.join(comb['plans'])}): "
                     f"{len(comb['design_findings'])} design finding(s) none of them has alone")
        for f in comb["design_findings"]:
            lines.append(f"  design {f['severity']} {f['check']} {f['id']}: {f['message']}")
    for u in res.get("unusable", []):
        lines.append(f"not used: {PLANNED_DIR}/{u['file']}: " + "; ".join(u["errors"][:3]))
    return lines


def dispatch_lines(out: Path, cfg: dict[str, Any], model: dict[str, Any] | None) -> list[str]:
    """What `statemap plan` adds for this stage: proposals waiting for a yes, unmet capabilities with no plan."""
    if model is None:
        return []
    tier = cfg["models"].get("plan", "strong")
    lines = []
    plans, _bad = load_plans(out)
    waiting = [p["id"] for p in plans if p.get("status") != "accepted"]
    if waiting:
        lines.append(f"plans waiting for a person's yes: {', '.join(waiting)}  (statemap plan status, then plan accept <id>)")
    have = {p["capability"] for p in plans}
    if model.get("mission"):
        mission.attach(model, out)
        todo = [t["capability"] for t in workback_targets(model) if t["capability"] not in have]
        if todo:
            lines.append(f"work-back plan (optional; drafts the missing hops as planned states): {', '.join(todo)} on {tier}"
                         "  (statemap plan workback <capability>)")
    return lines


def status_json(res: dict[str, Any] | None) -> str:
    return json.dumps(res or {"plans": []}, indent=2, ensure_ascii=False)
