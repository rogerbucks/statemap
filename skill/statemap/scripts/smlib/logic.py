"""Condition logic: reasoning over a `guard_expr` tree.

A condition is a tree:

- a comparison  `{"var": "total", "op": ">", "value": 100}`
- an opaque call `{"call": "is_admin(user)"}`: a function call or side effect, written in the code's own words;
  it is an unknown true/false value, so the rest of the tree can still be reasoned about
- `{"all": [...]}` (AND), `{"any": [...]}` (OR), `{"not": node}` (NOT), nested as deep as needed
- a bare list, the old flat form: it means `all`

Every answer is one of three: yes, no, or "couldn't decide". A result is "couldn't decide" when the tree is too big to
expand (`CAP`), or a comparison is outside what this module can reason about (an order test on text, a list test
against a non-list). Callers must treat "couldn't decide" as unknown, never as "no overlap".
"""

from __future__ import annotations

import math
from typing import Any

CAP = 256  # most OR-of-ANDs branches kept when a condition is expanded
MAX_DEPTH = 24
OPS = ("==", "!=", "<", "<=", ">", ">=", "in", "not in")
NEG_OP = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<", "in": "not in", "not in": "in"}
SAT, UNSAT, UNKNOWN = "sat", "unsat", "unknown"


class TooBig(Exception):
    """The condition expands to more than CAP branches."""


def is_term(n: Any) -> bool:
    return isinstance(n, dict) and "op" in n


def is_call(n: Any) -> bool:
    return isinstance(n, dict) and "call" in n


def leaves(expr: Any, depth: int = 0) -> list[dict[str, Any]]:
    """Every comparison in a condition tree, in order (calls are skipped)."""
    if expr is None or depth > MAX_DEPTH:
        return []
    if isinstance(expr, list):
        return [leaf for x in expr for leaf in leaves(x, depth + 1)]
    if is_term(expr):
        return [expr]
    if isinstance(expr, dict):
        kids = expr.get("all") or expr.get("any") or ([expr["not"]] if "not" in expr else [])
        return [leaf for x in kids for leaf in leaves(x, depth + 1)]
    return []


def tree_errors(expr: Any, where: str = "guard_expr", depth: int = 0) -> list[str]:
    """Shape problems in a condition tree (the schema only says it is a list or an object)."""
    if depth > MAX_DEPTH:
        return [f"{where}: nested deeper than {MAX_DEPTH}"]
    if isinstance(expr, list):
        return [e for i, x in enumerate(expr) for e in tree_errors(x, f"{where}[{i}]", depth + 1)]
    if not isinstance(expr, dict):
        return [f"{where}: a condition is a list or an object, not {type(expr).__name__}"]
    keys = set(expr)
    if keys >= {"var", "op", "value"} and keys <= {"var", "op", "value"}:
        out = []
        if not isinstance(expr["var"], str) or not expr["var"]:
            out.append(f"{where}: var must be a non-empty string")
        if expr["op"] not in OPS:
            out.append(f"{where}: op {expr['op']!r} is not one of {list(OPS)}")
        elif expr["op"] in ("in", "not in") and not isinstance(expr["value"], list):
            out.append(f"{where}: {expr['op']!r} needs a list value")
        vals = expr["value"] if isinstance(expr["value"], list) else [expr["value"]]
        if any(isinstance(v, float) and not math.isfinite(v) for v in vals):
            out.append(f"{where}: value must be a finite number, not NaN or infinity")
        return out
    if keys == {"call"}:
        return [] if isinstance(expr["call"], str) and expr["call"].strip() else [f"{where}: call must be the call as written in the code"]
    if keys == {"not"}:
        return tree_errors(expr["not"], f"{where}.not", depth + 1)
    for k in ("all", "any"):
        if keys == {k}:
            if not isinstance(expr[k], list):
                return [f"{where}: {k} must be a list"]
            return [e for i, x in enumerate(expr[k]) for e in tree_errors(x, f"{where}.{k}[{i}]", depth + 1)]
    return [f"{where}: not a condition (use var/op/value, call, all, any or not): {sorted(keys)}"]


# ---------- expanding to OR-of-ANDs ----------

Branch = tuple  # (terms: list[dict], calls: dict[str, bool])


def dnf(expr: Any, neg: bool = False, depth: int = 0) -> list[Branch]:
    """The condition as a list of branches; it is true when any branch is. Raises TooBig past CAP."""
    if depth > MAX_DEPTH:
        raise TooBig
    if isinstance(expr, list):
        expr = {"all": expr}
    if is_term(expr):
        op = NEG_OP[expr["op"]] if neg else expr["op"]
        return [([{"var": expr["var"], "op": op, "value": expr["value"]}], {})]
    if is_call(expr):
        return [([], {expr["call"].strip(): not neg})]
    if "not" in expr:
        return dnf(expr["not"], not neg, depth + 1)
    kind = "all" if "all" in expr else "any"
    if neg:
        kind = "any" if kind == "all" else "all"
    kids = expr["all"] if "all" in expr else expr["any"]
    if kind == "any":
        out: list[Branch] = []
        for k in kids:
            out += dnf(k, neg, depth + 1)
            if len(out) > CAP:
                raise TooBig
        return out
    out = [([], {})]
    for k in kids:
        sub = dnf(k, neg, depth + 1)
        merged: list[Branch] = []
        for terms, calls in out:
            for t2, c2 in sub:
                calls_m = dict(calls)
                clash = False
                for name, val in c2.items():
                    if calls_m.get(name, val) != val:
                        clash = True
                    calls_m[name] = val
                if clash:
                    merged.append((terms + t2, {**calls_m, "\0clash": True}))  # kept so the branch is seen as impossible
                else:
                    merged.append((terms + t2, calls_m))
        out = merged
        if len(out) > CAP:
            raise TooBig
    return out


# ---------- one AND of comparisons ----------

def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None  # NaN and infinity are not numbers to reason about


def _pick_number(lo: float | None, lo_s: bool, hi: float | None, hi_s: bool, neq: list[Any]) -> float | None:
    anchors = [a for a in (lo, hi) if a is not None] + [0.0]
    if lo is not None and hi is not None:
        anchors.append((lo + hi) / 2)
    cands: list[float] = []
    for a in anchors:
        for d in (0, 1, -1, 0.5, -0.5, 2, -2, 10, -10):
            cands.append(a + d)
    cands.sort(key=lambda c: (c != math.floor(c), abs(c - (lo if lo is not None else (hi if hi is not None else 0)))))
    for c in cands:
        if lo is not None and (c < lo or (c == lo and lo_s)):
            continue
        if hi is not None and (c > hi or (c == hi and hi_s)):
            continue
        if c in [n for n in (_num(x) for x in neq) if n is not None]:
            continue
        return c
    return None


def solve_branch(terms: list[dict[str, Any]], calls: dict[str, bool]) -> tuple[str, dict[str, Any]]:
    """Could this AND hold? ('sat', example) | ('unsat', {}) | ('unknown', {}). The example maps each name to a value."""
    if "\0clash" in calls:
        return UNSAT, {}
    witness: dict[str, Any] = {"\1" + name: val for name, val in calls.items()}  # "\1" marks a call, not a variable
    unsure = False
    by_var: dict[str, list[dict[str, Any]]] = {}
    for t in terms:
        by_var.setdefault(t["var"], []).append(t)
    for var, ts in by_var.items():
        eq: list[Any] = []
        neq: list[Any] = []
        allowed: list[list[Any]] = []
        lo = hi = None
        lo_s = hi_s = False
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
                        lo, lo_s = n, op == ">"
                elif hi is None or n < hi or (n == hi and op == "<"):
                    hi, hi_s = n, op == "<"
            else:
                unsure = True  # an order test on text, or a list test against a non-list
        flat = [t["value"] for t in ts] + [x for t in ts if isinstance(t["value"], list) for x in t["value"]]
        if any(isinstance(x, bool) for x in flat) and any(_num(x) is not None for x in flat):
            unsure = True  # true/false mixed with numbers: Python reads True as 1, other languages do not
        if any(isinstance(x, float) and not math.isfinite(x) for x in flat):
            unsure = True
        if any(e != eq[0] for e in eq[1:]):
            return UNSAT, {}
        if lo is not None and hi is not None and (lo > hi or (lo == hi and (lo_s or hi_s))):
            return UNSAT, {}
        candidates = [eq[0]] if eq else None
        for a in allowed:
            candidates = list(a) if candidates is None else [c for c in candidates if c in a]
        if candidates is not None:
            good = None
            for c in candidates:
                if c in neq:
                    continue
                n = _num(c)
                if n is None:
                    if lo is None and hi is None:
                        good = c
                        break
                    unsure = True  # text compared with a number: not decided here
                    continue
                if lo is not None and (n < lo or (n == lo and lo_s)):
                    continue
                if hi is not None and (n > hi or (n == hi and hi_s)):
                    continue
                good = c
                break
            if good is None and not unsure:
                return UNSAT, {}
            if good is not None:
                witness[var] = good
        elif lo is not None or hi is not None:
            pick = _pick_number(lo, lo_s, hi, hi_s, neq)
            if pick is None:
                unsure = True
            else:
                witness[var] = int(pick) if pick == math.floor(pick) else pick
        elif neq:
            witness[var] = {"except": neq}
    if unsure:
        return UNKNOWN, {}
    return SAT, witness


def solve(expr: Any) -> tuple[str, dict[str, Any]]:
    """Can the whole condition be true? Same three answers, and an example when yes."""
    try:
        branches = dnf(expr)
    except TooBig:
        return UNKNOWN, {}
    undecided = False
    for terms, calls in branches:
        verdict, wit = solve_branch(terms, calls)
        if verdict == SAT:
            return SAT, wit
        if verdict == UNKNOWN:
            undecided = True
    return (UNKNOWN if undecided else UNSAT), {}


def satisfiable(expr: Any) -> bool:
    """False only when the condition is proved impossible."""
    return solve(expr)[0] != UNSAT


def both(a: Any, b: Any) -> dict[str, Any]:
    """The condition 'a and b' for two moves' conditions."""
    return {"all": [a, b]}


def none_of(exprs: list[Any]) -> dict[str, Any]:
    """The condition 'none of these is true': what is left when every listed move's condition fails."""
    return {"not": {"any": list(exprs)}}


def open_ended(exprs: list[Any], wit: dict[str, Any]) -> bool:
    """True when the example only escapes the written conditions at the far end of a number line: a count below the lowest
    number mentioned, say. Those ends are usually closed off outside the code we can see (a count is never negative), so a
    completeness note built on them would be noise."""
    consts: dict[str, list[float]] = {}
    for e in exprs:
        for leaf in leaves(e):
            vals = leaf["value"] if isinstance(leaf["value"], list) else [leaf["value"]]
            for v in vals:
                if _num(v) is not None:
                    consts.setdefault(leaf["var"], []).append(_num(v))
    for var, val in wit.items():
        n = _num(val)
        if n is not None and var in consts and (n < min(consts[var]) or n > max(consts[var])):
            return True
    return False


def example_text(wit: dict[str, Any]) -> str:
    """A worked example in plain words: 'total = 150 and region = EU'."""
    parts = []
    for name, val in wit.items():
        if name.startswith("\0"):
            continue
        if name.startswith("\1"):
            parts.append(f"{name[1:]} is {'true' if val else 'false'}")
        elif isinstance(val, dict) and "except" in val:
            parts.append(f"{name} is anything but " + ", ".join(
                {True: "true", False: "false", None: "null"}.get(x, str(x)) if isinstance(x, (bool, type(None))) else str(x) for x in val["except"]))
        else:
            shown = {True: "true", False: "false", None: "null"}.get(val, val) if isinstance(val, (bool, type(None))) else val
            parts.append(f"{name} = {shown}")
    return " and ".join(parts)
