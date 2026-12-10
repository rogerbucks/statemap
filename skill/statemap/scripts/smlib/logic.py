"""Condition logic: reasoning over a `guard_expr` tree.

A condition is a tree:

- a comparison with a literal   `{"var": "total", "op": ">", "value": 100}`
- a comparison of two variables `{"var": "used", "op": "<", "var2": "limit"}`
- an opaque call `{"call": "is_admin(user)"}`: a function call or side effect, written in the code's own words;
  it is an unknown true/false value, so the rest of the tree can still be reasoned about
- `{"all": [...]}` (AND), `{"any": [...]}` (OR), `{"not": node}` (NOT), nested as deep as needed
- a bare list, the old flat form: it means `all`

A comparison may also carry `"int": true`: the variable (both variables, for a two-variable comparison) is a whole
number: a count, a length, an integer type. Then `n > 0 and n < 1` is impossible and examples are whole numbers.

Every answer is one of three: yes, no, or "couldn't decide". A result is "couldn't decide" when the tree is too big to
expand (`CAP`), or a comparison is outside what this module can reason about (an order test on text, a list test
against a non-list, a two-variable comparison no example could be found for). Callers must treat "couldn't decide" as
unknown, never as "no overlap". "No" is only said when it is proved.

Like the comparisons with literals, two-variable comparisons assume every value can be ordered and none is NaN (a
variable is never different from itself).
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

CAP = 256  # most OR-of-ANDs branches kept when a condition is expanded
MAX_DEPTH = 24
SEARCH_BUDGET = 40000  # most assignments tried when looking for an example of a two-variable comparison
OPS = ("==", "!=", "<", "<=", ">", ">=", "in", "not in")
NEG_OP = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<", "in": "not in", "not in": "in"}
SAT, UNSAT, UNKNOWN = "sat", "unsat", "unknown"
TERM_KEYS = {"var", "op", "value", "var2", "int"}
_NO = object()  # "this variable needs no example value"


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


def term_names(expr: Any) -> set[str]:
    """Every variable a condition tree mentions, on either side of a comparison."""
    return {n for t in leaves(expr) for n in (t.get("var"), t.get("var2")) if isinstance(n, str)}


def tree_errors(expr: Any, where: str = "guard_expr", depth: int = 0) -> list[str]:
    """Shape problems in a condition tree (the schema only says it is a list or an object)."""
    if depth > MAX_DEPTH:
        return [f"{where}: nested deeper than {MAX_DEPTH}"]
    if isinstance(expr, list):
        return [e for i, x in enumerate(expr) for e in tree_errors(x, f"{where}[{i}]", depth + 1)]
    if not isinstance(expr, dict):
        return [f"{where}: a condition is a list or an object, not {type(expr).__name__}"]
    keys = set(expr)
    if "op" in keys or "var" in keys:
        out = []
        if keys - TERM_KEYS:
            out.append(f"{where}: a comparison has only var, op, value or var2, and int; not {sorted(keys - TERM_KEYS)}")
        if "value" in keys and "var2" in keys:
            out.append(f"{where}: give value (a literal) or var2 (another variable), not both")
        elif "value" not in keys and "var2" not in keys:
            out.append(f"{where}: a comparison needs value (a literal) or var2 (another variable)")
        if not isinstance(expr.get("var"), str) or not expr.get("var"):
            out.append(f"{where}: var must be a non-empty string")
        if expr.get("op") not in OPS:
            out.append(f"{where}: op {expr.get('op')!r} is not one of {list(OPS)}")
        elif "var2" in keys and expr["op"] in ("in", "not in"):
            out.append(f"{where}: {expr['op']!r} compares with a list value, not with var2")
        elif expr["op"] in ("in", "not in") and "value" in keys and not isinstance(expr["value"], list):
            out.append(f"{where}: {expr['op']!r} needs a list value")
        if "var2" in keys and (not isinstance(expr["var2"], str) or not expr["var2"]):
            out.append(f"{where}: var2 must be a non-empty string")
        if "int" in keys and not isinstance(expr["int"], bool):
            out.append(f"{where}: int must be true or false")
        if "value" in keys:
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
    return [f"{where}: not a condition (use var/op/value, var/op/var2, call, all, any or not): {sorted(keys)}"]


_NAMEY = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)+$")  # order.owner_id, Status.PAID


def tree_warnings(expr: Any, names: set[str] | None = None, where: str = "guard_expr") -> list[str]:
    """A comparison whose literal looks like the name of a variable or constant: it would be read as that text."""
    names = names if names is not None else term_names(expr)
    out = []
    for t in leaves(expr):
        vals = t.get("value")
        for v in (vals if isinstance(vals, list) else [vals]):
            if isinstance(v, str) and (_NAMEY.match(v) or v in names):
                out.append(f"{where}: {t.get('var')} {t.get('op')} {v!r} compares with the text {v!r}; if {v} is another "
                           "variable, write the comparison with var2, and if it is a constant, as a call")
    return out


# ---------- quick contradictions (before any expanding) ----------

def _plain(t: dict[str, Any]) -> dict[str, Any]:
    return {k: t[k] for k in ("var", "op", "value", "var2") if k in t}


def _judgeable(t: dict[str, Any]) -> bool:
    """A comparison whose opposite is exactly its negation: equality, a list test, or an order test between numbers
    (an order test on text, or on a value that may not be a number, may be false both ways)."""
    op = t.get("op")
    if op in ("==", "!="):
        return True
    if op in ("in", "not in"):
        return isinstance(t.get("value"), list)
    return op in NEG_OP and ("var2" in t or _num(t.get("value")) is not None)


def _negated(n: Any) -> Any:
    if isinstance(n, list):
        n = {"all": n}
    if is_term(n):
        if not _judgeable(n):
            return {"not": _plain(n)}
        return {**_plain(n), "op": NEG_OP[n["op"]]}
    if isinstance(n, dict) and set(n) == {"not"}:
        return n["not"]
    return {"not": n}


def _key(n: Any) -> str:
    if isinstance(n, list):
        n = {"all": n}
    if is_term(n):
        n = _plain(n)
    return json.dumps(n, sort_keys=True, default=str)


def quick_unsat(expr: Any, depth: int = 0) -> bool:
    """True when the tree is impossible for a plain reason that needs no expanding: a condition together with its own
    negation, the same call required both true and false, an empty OR. False means only 'not seen here'."""
    if depth > MAX_DEPTH:
        return False
    if isinstance(expr, list):
        expr = {"all": expr}
    if not isinstance(expr, dict):
        return False
    if "all" in expr and isinstance(expr["all"], list):
        kids = expr["all"]
        if any(quick_unsat(k, depth + 1) for k in kids):
            return True
        seen = {_key(k) for k in kids}
        return any(_key(_negated(k)) in seen for k in kids)
    if "any" in expr and isinstance(expr["any"], list):
        return all(quick_unsat(k, depth + 1) for k in expr["any"])  # an empty OR has no way to be true
    if "not" in expr:
        inner = expr["not"]
        if isinstance(inner, list):
            inner = {"all": inner}
        if isinstance(inner, dict) and isinstance(inner.get("all"), list):
            return quick_unsat({"any": [_negated(k) for k in inner["all"]]}, depth + 1)
        if isinstance(inner, dict) and isinstance(inner.get("any"), list):
            return quick_unsat({"all": [_negated(k) for k in inner["any"]]}, depth + 1)
        if isinstance(inner, dict) and set(inner) == {"not"}:
            return quick_unsat(inner["not"], depth + 1)
    return False


# ---------- expanding to OR-of-ANDs ----------

Branch = tuple  # (terms: list[dict], calls: dict[str, bool])


def dnf(expr: Any, neg: bool = False, depth: int = 0) -> list[Branch]:
    """The condition as a list of branches; it is true when any branch is. Raises TooBig past CAP."""
    if depth > MAX_DEPTH:
        raise TooBig
    if isinstance(expr, list):
        expr = {"all": expr}
    if is_term(expr):
        return [([{**expr, "op": NEG_OP[expr["op"]] if neg else expr["op"]}], {})]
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


# ---------- one variable against literals ----------

def _num(v: Any) -> float | int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v  # kept exact: a float would lose the last digits of a very large whole number
    return v if isinstance(v, float) and math.isfinite(v) else None  # NaN and infinity are not numbers to reason about


def _whole(n: float) -> bool:
    return n == math.floor(n)


def _shown(n: float) -> Any:
    return int(n) if _whole(n) else n


def _pick_number(lo: float | None, lo_s: bool, hi: float | None, hi_s: bool, neq: list[Any]) -> float | None:
    try:
        return _pick_number_exact(lo, lo_s, hi, hi_s, neq)
    except OverflowError:
        return None  # a bound too large for a decimal number: not decided here


def _pick_number_exact(lo: float | None, lo_s: bool, hi: float | None, hi_s: bool, neq: list[Any]) -> float | None:
    anchors = [a for a in (lo, hi) if a is not None] + [0.0]
    if lo is not None and hi is not None:
        anchors.append((lo + hi) / 2)
    cands: list[float] = []
    for a in anchors:
        for d in (0, 1, -1, 0.5, -0.5, 2, -2, 10, -10):
            cands.append(a + d)
    cands.sort(key=lambda c: (c != math.floor(c), abs(c - (lo if lo is not None else (hi if hi is not None else 0)))))
    banned = [n for n in (_num(x) for x in neq) if n is not None]
    for c in cands:
        if lo is not None and (c < lo or (c == lo and lo_s)):
            continue
        if hi is not None and (c > hi or (c == hi and hi_s)):
            continue
        if c in banned:
            continue
        return c
    return None


def _pick_whole(lo: float | None, hi: float | None, neq: list[Any]) -> float | None:
    """A whole number in [lo, hi] (ends already whole, either may be open) that is not in neq; None when there is none."""
    banned = {n for n in (_num(x) for x in neq) if n is not None}
    if lo is not None:
        n, step = lo, 1
    elif hi is not None:
        n, step = hi, -1
    else:
        n, step = 0.0, 1
    for _ in range(len(banned) + 2):
        if (hi is not None and n > hi) or (lo is not None and n < lo):
            return None
        if n not in banned:
            return n
        n += step
    return None


def _solve_var(ts: list[dict[str, Any]], is_int: bool) -> tuple[str, Any]:
    """Could one variable satisfy all its comparisons with literals? (verdict, an example value or _NO)."""
    eq: list[Any] = []
    neq: list[Any] = []
    allowed: list[list[Any]] = []
    lo = hi = None
    lo_s = hi_s = False
    unsure = False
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
    mixed = any(isinstance(x, bool) for x in flat) and (is_int or any(_num(x) is not None for x in flat))
    if mixed:
        unsure = True  # true/false mixed with numbers: Python reads True as 1, other languages do not
    if any(isinstance(x, float) and not math.isfinite(x) for x in flat):
        unsure = True
    if is_int:  # whole numbers: the ends move in to the nearest whole number, so n > 0 and n < 1 has no answer
        if lo is not None:
            lo, lo_s = (math.floor(lo) + 1 if lo_s else math.ceil(lo)), False
        if hi is not None:
            hi, hi_s = (math.ceil(hi) - 1 if hi_s else math.floor(hi)), False
    if any(e != eq[0] for e in eq[1:]):
        return UNSAT, _NO
    if lo is not None and hi is not None and (lo > hi or (lo == hi and (lo_s or hi_s))):
        return UNSAT, _NO
    candidates = [eq[0]] if eq else None
    for a in allowed:
        candidates = list(a) if candidates is None else [c for c in candidates if c in a]
    if candidates is not None:
        good: Any = _NO  # _NO, not None: null is a real value a variable can take
        survivor_unjudged = False
        for c in candidates:
            if c in neq:
                continue  # excluded for a plain reason, whatever else is unsure
            n = _num(c)
            if n is None:
                if lo is None and hi is None and not is_int:
                    good = c
                    break
                survivor_unjudged = True  # text compared with a number: not decided here
                continue
            if is_int and not _whole(n):
                continue
            if lo is not None and (n < lo or (n == lo and lo_s)):
                continue
            if hi is not None and (n > hi or (n == hi and hi_s)):
                continue
            good = c
            break
        if good is _NO:
            return (UNKNOWN if survivor_unjudged or mixed else UNSAT), _NO
        return (UNKNOWN, _NO) if unsure else (SAT, good)
    if lo is not None or hi is not None or is_int:
        if is_int:
            pick = _pick_whole(lo, hi, neq)
            if pick is None:
                return (UNKNOWN if unsure or mixed else UNSAT), _NO  # every whole number in range is ruled out
        else:
            pick = _pick_number(lo, lo_s, hi, hi_s, neq)
            if pick is None:
                if lo is not None and lo == hi and lo in [n for n in (_num(x) for x in neq) if n is not None]:
                    return UNSAT, _NO  # only one value fits and it is ruled out
                return UNKNOWN, _NO
        if unsure:
            return UNKNOWN, _NO
        return SAT, _shown(pick)
    if unsure:
        return UNKNOWN, _NO
    if neq:
        return SAT, {"except": neq}
    return SAT, _NO


# ---------- two variables against each other ----------

_ALL = frozenset("<=>")
_REL = {"==": frozenset("="), "!=": frozenset("<>"), "<": frozenset("<"), "<=": frozenset("<="), ">": frozenset(">"), ">=": frozenset(">=")}
_FLIP = {"<": ">", ">": "<", "=": "="}
_COMP = {("<", "<"): "<", ("<", "="): "<", ("<", ">"): "<=>", ("=", "<"): "<", ("=", "="): "=", ("=", ">"): ">",
         (">", "<"): "<=>", (">", "="): ">", (">", ">"): ">"}


def _flip(s: frozenset) -> frozenset:
    return frozenset(_FLIP[x] for x in s)


def _compose(a: frozenset, b: frozenset) -> frozenset:
    return frozenset(c for x in a for y in b for c in _COMP[(x, y)])


def _rel_unsat(rel: list[dict[str, Any]]) -> bool:
    """Proved impossible from how the variables compare with each other alone (a < b, b < c, c < a; a == b and a != b).
    Variables are taken to be in one order, as numbers or text of one kind are."""
    names = sorted({v for t in rel for v in (t["var"], t["var2"])})
    if len(names) > 12:
        return False
    idx = {n: i for i, n in enumerate(names)}
    size = len(names)
    r = [[_ALL] * size for _ in range(size)]
    for i in range(size):
        r[i][i] = frozenset("=")
    for t in rel:
        i, j = idx[t["var"]], idx[t["var2"]]
        r[i][j] &= _REL[t["op"]]
        r[j][i] &= _flip(_REL[t["op"]])
        if not r[i][j] or not r[j][i]:
            return True
    changed = True
    while changed:
        changed = False
        for k in range(size):
            for i in range(size):
                for j in range(size):
                    new = r[i][j] & _compose(r[i][k], r[k][j])
                    if new != r[i][j]:
                        if not new:
                            return True
                        r[i][j], r[j][i] = new, _flip(new)
                        changed = True
    return False


def _holds(op: str, a: Any, b: Any) -> bool:
    try:
        if op == "==":
            return bool(a == b)
        if op == "!=":
            return bool(a != b)
        if op == "<":
            return bool(a < b)
        if op == "<=":
            return bool(a <= b)
        if op == ">":
            return bool(a > b)
        if op == ">=":
            return bool(a >= b)
        if op == "in":
            return a in b
        return a not in b
    except TypeError:
        return False  # not comparable: never counted as true


def _search_rel(rel: list[dict[str, Any]], by_var: dict[str, list[dict[str, Any]]], is_int: set[str],
                terms: list[dict[str, Any]], budget: list[int]) -> dict[str, Any] | None:
    """Look for values that satisfy every comparison on the variables in `rel`. Only an example that is checked against
    every comparison is returned, so a yes from here is a proved yes. `budget` is the steps left for the whole condition."""
    names = sorted({v for t in rel for v in (t["var"], t["var2"])})
    rank = dict.fromkeys(names, 0)  # lower variables first, so a chain a < b < c is filled in from the bottom up
    for _ in names:
        for t in rel:
            low, high = (t["var"], t["var2"]) if t["op"] in ("<", "<=") else (t["var2"], t["var"]) if t["op"] in (">", ">=") else (None, None)
            if low is not None and rank[high] <= rank[low] and rank[low] < len(names):
                rank[high] = rank[low] + 1
    names = sorted(names, key=lambda v: (rank[v], v))
    consts: list[Any] = []
    for t in terms:
        if "value" in t:
            consts += t["value"] if isinstance(t["value"], list) else [t["value"]]
    nums = sorted({n for n in (_num(c) for c in consts) if n is not None})[:8]
    texts = [c for c in dict.fromkeys(c for c in consts if isinstance(c, str))][:6]

    def pool(v: str) -> list[Any]:
        whole = v in is_int
        out: set[float] = set()
        for n in (nums or [0.0]) + [0.0]:
            span = max(3, len(names) + 1)  # room for a chain a < b < c ... of every variable
            for d in (list(range(-span, span + 1)) if whole else list(range(-span, span + 1)) + [0.5, -0.5]):
                x = n + d
                if not whole or _whole(x):
                    out.add(x)
        return [_shown(x) for x in sorted(out)] + ([] if whole else texts)

    pools = {v: pool(v) for v in names}
    by_pair: dict[str, list[dict[str, Any]]] = {v: [] for v in names}
    for t in rel:  # a comparison is checked as soon as the later of its two variables has a value
        later = max(names.index(t["var"]), names.index(t["var2"]))
        by_pair[names[later]].append(t)
    chosen: dict[str, Any] = {}

    def go(i: int) -> bool:
        if i == len(names):
            return True
        v = names[i]
        for c in pools[v]:
            budget[0] -= 1
            if budget[0] < 0:
                return False
            if not all(_holds(t["op"], c, t["value"]) for t in by_var.get(v, [])):
                continue
            chosen[v] = c
            if all(_holds(t["op"], chosen[t["var"]], chosen[t["var2"]]) for t in by_pair[v]) and go(i + 1):
                return True
            del chosen[v]
        return False

    return dict(chosen) if go(0) else None


def whole_vars(expr: Any) -> set[str]:
    """The variables the tree says are whole numbers (`int: true` on any comparison that mentions them). Being a whole
    number is a fact about the variable, so it holds in every branch, not only the branch that says it."""
    return {n for t in leaves(expr) if t.get("int") for n in (t.get("var"), t.get("var2")) if isinstance(n, str)}


def solve_branch(terms: list[dict[str, Any]], calls: dict[str, bool], whole: set[str] | None = None,
                 budget: list[int] | None = None) -> tuple[str, dict[str, Any]]:
    """Could this AND hold? ('sat', example) | ('unsat', {}) | ('unknown', {}). The example maps each name to a value.
    `whole` names more whole-number variables than this branch says (see whole_vars)."""
    if "\0clash" in calls:
        return UNSAT, {}
    witness: dict[str, Any] = {"\1" + name: val for name, val in calls.items()}  # "\1" marks a call, not a variable
    rel = []
    for t in terms:
        if "var2" in t:
            if t["var"] == t["var2"]:
                if t["op"] in ("!=", "<", ">"):
                    return UNSAT, {}  # a variable is never different from, or below, itself
                continue
            rel.append(t)
    lit = [t for t in terms if "var2" not in t]
    is_int = whole_vars(terms) | (whole or set())
    rel_vars = {v for t in rel for v in (t["var"], t["var2"])}
    by_var: dict[str, list[dict[str, Any]]] = {}
    for t in lit:
        by_var.setdefault(t["var"], []).append(t)
    unsure = False
    for var, ts in by_var.items():
        verdict, val = _solve_var(ts, var in is_int)
        if verdict == UNSAT:
            return UNSAT, {}
        if verdict == UNKNOWN:
            unsure = True
        elif val is not _NO and var not in rel_vars:
            witness[var] = val
    if rel:
        if _rel_unsat(rel):
            return UNSAT, {}
        values = None if unsure else _search_rel(rel, by_var, is_int, terms, budget if budget is not None else [SEARCH_BUDGET])
        has_bool = any(isinstance(c, bool) for t in lit for c in (t["value"] if isinstance(t["value"], list) else [t["value"]]))
        if values is None or has_bool:
            return UNKNOWN, {}  # no checked example found (or true/false beside numbers): not proved either way
        witness.update(values)
    if unsure:
        return UNKNOWN, {}
    return SAT, witness


def solve(expr: Any) -> tuple[str, dict[str, Any]]:
    """Can the whole condition be true? Same three answers, and an example when yes."""
    if quick_unsat(expr):
        return UNSAT, {}
    try:
        branches = dnf(expr)
    except TooBig:
        return UNKNOWN, {}
    undecided = False
    whole = whole_vars(expr)
    budget = [SEARCH_BUDGET]  # one budget for every branch, so a wide condition cannot take long
    for terms, calls in branches:
        verdict, wit = solve_branch(terms, calls, whole, budget)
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
            if "value" not in leaf:
                continue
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
