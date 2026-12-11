"""Check fragments and verdicts: schema, references inside each machine, evidence lines, secrets.

A fragment that fails here is refused by `build`, so a subagent's mistake is caught at
the file it made, not three stages later.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from . import logic
from .jsonschema_lite import validate as schema_validate
from .terms import term_key
from .util import SCHEMA_DIR, read_json, read_json_checked

_SCHEMAS: dict[str, dict] = {}

# Values that look like real secrets. A fragment records where a secret is, never what it is.
SECRET_PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:[^/\s@'\"]{3,}@"),
    re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey|SharedAccessSignature)=[A-Za-z0-9+/=]{16,}"),
    re.compile(r"(?i)\b\w*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth)\w*"
               r"\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"),
]

# Fields that hold hashes, not secrets.
_HASH_FIELDS = {"sha256", "covers", "verdict_hashes", "file_hashes"}
_TOKEN = re.compile(r"[A-Za-z0-9+/_=-]{32,}")


def _entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def high_entropy(s: str) -> str | None:
    """A long token of mixed letters and digits with more randomness than hex can carry."""
    for tok in _TOKEN.findall(s):
        if re.search(r"\d", tok) and re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok) and _entropy(tok) > 4.3:
            return tok
    return None


PASS_PREFIXES = ("_lift/", "_security/")


def _schema(name: str) -> dict:
    if name not in _SCHEMAS:
        _SCHEMAS[name] = read_json(SCHEMA_DIR / f"{name}.schema.json")
    return _SCHEMAS[name]


def _strings(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in _HASH_FIELDS:
                yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def secret_hits(node: Any) -> list[str]:
    hits = []
    for s in _strings(node):
        for rx in SECRET_PATTERNS:
            if rx.search(s):
                hits.append(rx.pattern[:40])
        if high_entropy(s):
            hits.append("high-entropy token")
    return hits


def _evidence_errors(evs: list[dict], files: dict[str, dict], where: str) -> list[str]:
    errors = []
    for ev in evs or []:
        info = files.get(ev["file"])
        if info is None:
            errors.append(f"{where}: evidence file {ev['file']!r} is not in the inventory")
            continue
        lines = info.get("lines")
        if lines and ev["line"] > lines:
            errors.append(f"{where}: evidence line {ev['line']} is past the end of {ev['file']} ({lines} lines)")
        if ev.get("end_line") and ev["end_line"] < ev["line"]:
            errors.append(f"{where}: end_line before line")
    return errors


def _squash(text: str) -> str:
    """Letters and digits only, lower case, and none of the little words a label adds: `when the build happens` -> `build`."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text)).lower())
    return "".join(w for w in words if w not in {"when", "if", "the", "a", "an", "is", "it", "happens", "has", "been", "after", "then", "to"})


def _restates(label: str, *names: Any) -> bool:
    """True when a plain label only says the code name again (any case, spaces or underscores)."""
    mine = _squash(label)
    return bool(mine) and any(n and _squash(n) == mine for n in names)


def check_fragment(frag: Any, files: dict[str, dict] | None = None) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for one fragment. files maps path -> inventory entry."""
    errors = schema_validate(frag, _schema("fragment"))
    warnings: list[str] = []
    # A plain label that runs long is a style problem, not a broken fragment: it warns and the fragment is kept.
    warnings.extend(e for e in errors if re.search(r"\.label: is longer than \d+ characters", e))
    errors = [e for e in errors if e not in warnings]
    if errors:
        return errors, warnings
    is_pass = frag["file"].startswith(PASS_PREFIXES)
    if files is not None and not is_pass:
        info = files.get(frag["file"])
        if info is None:
            errors.append(f"file {frag['file']!r} is not in the inventory")
        elif frag.get("sha256") and info.get("sha256") != frag["sha256"]:
            warnings.append("sha256 does not match the inventory: the file changed since extraction (stale)")
        elif not frag.get("sha256"):
            errors.append("sha256 is required for a file fragment")
    if is_pass and files is not None:
        for path, sha in (frag.get("covers") or {}).items():
            info = files.get(path)
            if info is None:
                errors.append(f"covers names {path!r}, which is not in the inventory")
            elif info.get("sha256") != sha:
                warnings.append(f"covers: {path} changed since this pass ran (stale)")
        if not frag.get("covers"):
            warnings.append("pass fragment has no covers: it cannot go stale when its files change")
    if frag.get("skipped") and frag["machines"]:
        warnings.append("marked skipped but has machines")

    seen_ids: set[str] = set()
    for m in frag["machines"]:
        where = f"machine {m['id']}"
        if m["id"] in seen_ids:
            errors.append(f"{where}: duplicate machine id in one fragment")
        seen_ids.add(m["id"])
        states = [s["id"] for s in m["states"]]
        dupes = {s for s in states if states.count(s) > 1}
        if dupes:
            errors.append(f"{where}: duplicate state ids {sorted(dupes)}")
        known = set(states)
        for init in m.get("initial", []):
            if init not in known:
                errors.append(f"{where}: initial state {init!r} is not declared")
        tids: set[str] = set()
        for i, t in enumerate(m["transitions"]):
            tw = f"{where} transition {t.get('id') or i}"
            if t["from"] != "*" and t["from"] not in known:
                errors.append(f"{tw}: from-state {t['from']!r} is not declared in this machine")
            if t["to"] not in known:
                errors.append(f"{tw}: to-state {t['to']!r} is not declared in this machine")
            if t.get("failure_to") and t["failure_to"] not in known:
                errors.append(f"{tw}: failure_to {t['failure_to']!r} is not declared")
            if t.get("id"):
                if t["id"] in tids:
                    errors.append(f"{tw}: duplicate transition id")
                tids.add(t["id"])
            if not t["evidence"] and t["source"] != "inferred":
                errors.append(f"{tw}: declared or observed transitions need evidence")
            if files is not None:
                errors.extend(_evidence_errors(t["evidence"], files, tw))
            if t.get("guard_expr") is not None:
                errors.extend(f"{tw}: {e}" for e in logic.tree_errors(t["guard_expr"]))
            if t.get("label") and _restates(t["label"], t["event"], t.get("guard")):  # a new field: refused
                errors.append(f"{tw}: label {t['label']!r} only repeats the code name; say what it means in plain words")
        for s in m["states"]:
            # A stage's `label` existed before plain labels, so a restating one is not an error (that would make `build` skip
            # the whole fragment): the label is dropped, so the stage is worded from its id and marked auto-worded, and
            # everything else in the fragment is kept.
            if s.get("label") and _restates(s["label"], s["id"]):
                warnings.append(f"{where} state {s['id']}: label {s['label']!r} only repeats the code name, so it is dropped and "
                                "the stage is auto-worded; say what it means in plain words")
                del s["label"]
        unlabelled_s = sum(1 for s in m["states"] if not s.get("label"))
        unlabelled_t = sum(1 for t in m["transitions"] if not t.get("label"))
        if unlabelled_s or unlabelled_t:
            warnings.append(f"{where}: {unlabelled_s} stage(s) and {unlabelled_t} move(s) have no plain `label`; "
                            "the report words them automatically and marks them as auto-worded")
        if files is not None:
            for s in m["states"]:
                errors.extend(_evidence_errors(s.get("evidence", []), files, f"{where} state {s['id']}"))
    names = {n for m in frag["machines"] for t in m["transitions"] for n in logic.term_names(t.get("guard_expr"))}
    for m in frag["machines"]:
        for t in m["transitions"]:
            warnings.extend(f"machine {m['id']} transition {t.get('id')}: {w}" for w in logic.tree_warnings(t.get("guard_expr"), names))
    mids = {m["id"] for m in frag["machines"]}
    for ln in frag.get("label_notes", []):
        if re.split(r"[#@]", ln["target"], maxsplit=1)[0] not in mids:
            warnings.append(f"label_notes target {ln['target']!r} names a machine that is not in this fragment, so the note may never show")
    for a in frag.get("annotations", []):
        if not re.match(r"^[A-Za-z0-9_.:/-]+[#@][A-Za-z0-9_.:>*-]+$", a["target"]):
            errors.append(f"annotation target {a['target']!r} must be machine#transition or machine@state")
            continue
        errors.extend(annotation_errors(a))
    for link in frag.get("links", []):
        for end in (link["from"], link["to"]):
            if not re.match(r"^[A-Za-z0-9_.:/-]+(?:[#@][A-Za-z0-9_.:>*-]+)?$", end):
                errors.append(f"link end {end!r} must be machine, machine#transition or machine@state")
    if files is not None:
        for sec in frag.get("secrets_seen", []):
            errors.extend(_evidence_errors(sec["evidence"], files, "secrets_seen"))
    hits = secret_hits(frag)
    if hits:
        errors.append(f"fragment contains what looks like a secret value ({hits[0]}...): record its location in secrets_seen, never the value")
    return errors, warnings


def annotation_errors(a: dict[str, Any]) -> list[str]:
    """Type-check an annotation's set and remove against the state or transition schema."""
    root = _schema("fragment")
    kind = "state" if "@" in a["target"] and "#" not in a["target"] else "transition"
    props = root["$defs"][kind]["properties"]
    errors: list[str] = []
    if not a.get("set") and not a.get("remove"):
        errors.append(f"annotation {a['target']}: needs set or remove")
    for k, v in (a.get("set") or {}).items():
        if k in ("id", "from", "to", "evidence") or k not in props:
            errors.append(f"annotation {a['target']}: field {k!r} cannot be set on a {kind}")
            continue
        errors.extend(f"annotation {a['target']}: {e}" for e in schema_validate(v, props[k], root, f"set.{k}"))
    for k in a.get("remove") or []:
        if k in ("id", "from", "to", "event", "source", "confidence", "evidence", "kind") or k not in props:
            errors.append(f"annotation {a['target']}: field {k!r} cannot be removed from a {kind}")
    return errors


def check_verdict(v: Any, finding_ids: set[str] | None = None, files: dict[str, dict] | None = None) -> list[str]:
    errors = schema_validate(v, _schema("verdict"))
    if not errors and finding_ids is not None and v["finding"] not in finding_ids:
        errors.append(f"finding {v['finding']} is not in the current model (stale verdict)")
    if not errors and v["verdict"] == "confirmed" and not v.get("evidence"):
        errors.append("a confirmed verdict needs evidence lines")
    if not errors:
        errors.extend(_terms_errors(v.get("terms")))
    if not errors and v.get("mechanism") is not None:
        if v["verdict"] == "rejected":
            errors.append("mechanism: a ruled-out finding has no mechanism; say why it is a false alarm in plain instead")
        errors.extend(mechanism_errors(v["mechanism"], files))
    if secret_hits(v):
        errors.append("verdict contains what looks like a secret value")
    return errors


MECH_SENTENCES = (3, 6)  # the overall account: three to six sentences, as the briefs and the schema say


def mechanism_errors(mech: dict[str, Any], files: dict[str, dict] | None = None) -> list[str]:
    """How a finding comes about, as a verifier or explainer wrote it: a short overall account, each step once, a
    step that names a missing or weak check shows the lines it rests on, and those lines are in the inventory."""
    errors: list[str] = []
    lo, hi = MECH_SENTENCES
    n = len(mech.get("overall", []))
    if not lo <= n <= hi:
        errors.append(f"mechanism.overall: {lo} to {hi} plain sentences, one per item, got {n}")
    seen: set[int] = set()
    for i, s in enumerate(mech.get("steps", [])):
        where = f"mechanism.steps[{i}]"
        if s["step"] in seen:
            errors.append(f"{where}: step {s['step']} is explained twice")
        seen.add(s["step"])
        if s["gap"] != "none" and not s.get("evidence"):
            errors.append(f"{where}: a step with a {s['gap']} check needs the evidence lines it rests on")
        for key in ("happens", "lets", "stop"):
            if not s[key].strip():
                errors.append(f"{where}.{key}: is blank")
        if files is not None:
            errors.extend(_evidence_errors(s.get("evidence", []), files, where))
    return errors


def check_explain(rec: Any, finding_ids: set[str] | None = None, files: dict[str, dict] | None = None,
                  ruled_out: set[str] | None = None) -> list[str]:
    """An explain record: how one finding comes about, read from the code. Never for a ruled-out finding."""
    errors = schema_validate(rec, _schema("explain"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and ruled_out and rec["finding"] in ruled_out:
        errors.append(f"finding {rec['finding']} is not one a verifier has kept (confirmed, uncertain, reopened or "
                      "needs a decision): only those get an explanation")
    if not errors:
        errors.extend(mechanism_errors(rec["mechanism"], files))
    if secret_hits(rec):
        errors.append("explain record contains what looks like a secret value")
    return errors


MAX_TERMS = 8


def _terms_errors(terms: Any) -> list[str]:
    """The checker's notes on the code's own words: at most MAX_TERMS, each term once, explained, never a secret."""
    if not terms:
        return []
    errors: list[str] = []
    if len(terms) > MAX_TERMS:
        errors.append(f"terms: at most {MAX_TERMS} words, got {len(terms)}: keep the ones a non-programmer would trip on")
    seen: set[str] = set()
    for i, t in enumerate(terms):
        key = term_key(t["term"])
        if key in seen:
            errors.append(f"terms[{i}]: {t['term']!r} is explained twice")
        seen.add(key)
        for field in ("term", "meaning", "here"):
            if not t[field].strip():
                errors.append(f"terms[{i}].{field}: is blank")
        if len(key.split()) > 4:
            errors.append(f"terms[{i}].term: must be one word or name, not a phrase")
        if "\n" in t["term"]:
            errors.append(f"terms[{i}].term: must be one word or name on one line")
    return errors


def check_fix(rec: Any, finding_ids: set[str] | None = None) -> list[str]:
    errors = schema_validate(rec, _schema("fix"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and rec["status"] == "needs_decision" and not rec.get("decision_needed"):
        errors.append("needs_decision records must say what decision is needed")
    if not errors and rec["status"] in ("fixed", "partial") and not rec.get("files_changed"):
        errors.append("a fixed or partial record must list files_changed")
    if secret_hits(rec):
        errors.append("fix record contains what looks like a secret value")
    return errors


def check_review(rec: Any, finding_ids: set[str] | None = None) -> list[str]:
    errors = schema_validate(rec, _schema("review"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and rec["verdict"] == "accepted":
        if not rec["fixes_defect"]:
            errors.append("an accepted review must find that the change fixes the defect (fixes_defect true)")
        if any(f["blocking"] for f in rec.get("fragility", [])):
            errors.append("an accepted review cannot list a blocking fragility issue: reject it instead")
    if secret_hits(rec):
        errors.append("review contains what looks like a secret value")
    return errors


MISSION_SECTIONS = ("limitations", "decision_order", "actors", "capabilities", "invariants", "non_goals", "context")


def check_mission(mission: Any, privilege_order: list[str] | None = None) -> list[str]:
    errors = schema_validate(mission, _schema("mission"))
    if errors:
        return errors
    seen: set[str] = set()
    for section in MISSION_SECTIONS:
        for item in mission.get(section, []):
            if item["id"] in seen:
                errors.append(f"{section}: id {item['id']!r} is used twice (ids are shared across the whole mission)")
            seen.add(item["id"])
    for section, item in experience_items(mission):
        if item["id"] in seen:
            errors.append(f"experience.{section}: id {item['id']!r} is used twice (ids are shared across the whole mission)")
        seen.add(item["id"])
        if mission.get("source") == "derived" and not item.get("evidence"):
            errors.append(f"experience.{section} {item['id']}: a derived experience item needs evidence (README, copy, "
                          "UI text, design docs); with none, ask it in questions instead")
    actors = {a["id"] for a in mission.get("actors", [])}
    for cap in mission.get("capabilities", []):
        if cap.get("actor") and cap["actor"] not in actors:
            errors.append(f"capability {cap['id']}: actor {cap['actor']!r} is not in actors")
    if privilege_order:
        for a in mission.get("actors", []):
            if a["privilege"] not in privilege_order:
                errors.append(f"actor {a['id']}: privilege {a['privilege']!r} is not in privilege_order {privilege_order}")
    if secret_hits(mission):
        errors.append("mission contains what looks like a secret value")
    return errors


EXPERIENCE_SECTIONS = ("audience", "qualities", "signature_moments", "delight", "anti_goals", "accessibility")


def experience_items(mission: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """(section, item) for every item in the mission's optional experience block."""
    block = (mission or {}).get("experience") or {}
    return [(sec, item) for sec in EXPERIENCE_SECTIONS for item in block.get(sec, [])]


def check_expectations(doc: Any, mission: dict[str, Any] | None, privilege_order: list[str] | None = None) -> list[str]:
    errors = schema_validate(doc, _schema("expectation"))
    if errors:
        return errors
    caps = {c["id"] for c in (mission or {}).get("capabilities", [])}
    invs = {i["id"] for i in (mission or {}).get("invariants", [])}
    seen: set[str] = set()
    for e in doc["expectations"]:
        where = f"expectation {e['id']}"
        if e["id"] in seen:
            errors.append(f"{where}: id used twice")
        seen.add(e["id"])
        if mission is not None and e["for"] not in caps | invs:
            errors.append(f"{where}: `for` {e['for']!r} is not a capability or invariant in the mission")
        if e["kind"] == "absent":
            if not e.get("reason"):
                errors.append(f"{where}: an absent expectation must say what was searched (reason)")
            continue
        if not e.get("to"):
            errors.append(f"{where}: a {e['kind']} expectation needs `to`")
        if e["kind"] == "never" and e["for"] in caps:
            errors.append(f"{where}: `never` binds invariants; capability {e['for']!r} needs reach, exists or absent")
        if e["kind"] in ("reach", "exists", "absent") and e["for"] in invs:
            errors.append(f"{where}: invariant {e['for']!r} is bound with `never`")
        if privilege_order:
            # A misspelt privilege would silently pass a reach and fail a never: refuse it.
            for key in ("require_privilege", "unless_privilege"):
                if e.get(key) and e[key] not in privilege_order:
                    errors.append(f"{where}: {key} {e[key]!r} is not in privilege_order {privilege_order}")
        if e["kind"] == "never" and e.get("to") and "@" not in e["to"] and e.get("unless_from"):
            errors.append(f"{where}: unless_from needs a machine@state target")
    if secret_hits(doc):
        errors.append("expectations contain what looks like a secret value")
    return errors


def check_simplify(rec: Any) -> list[str]:
    errors = schema_validate(rec, _schema("simplify"))
    if not errors:
        for i, p in enumerate(rec["proposals"]):
            if not p["keeps_behaviour"] and p.get("risk") != "high":
                errors.append(f"proposal {i}: a change that alters behaviour is a product decision: mark it risk high")
            for e in p["evidence"]:
                if e["file"] not in rec["covers"]:
                    errors.append(f"proposal {i}: evidence file {e['file']} is not in covers (add it with its sha256)")
    if secret_hits(rec):
        errors.append("simplify record contains what looks like a secret value")
    return errors


OPPORTUNITY_KINDS_NEED_REASON = ("borrowed-idea",)


def check_opportunities(rec: Any) -> list[str]:
    """An opportunities record: schema, evidence inside covers, and a source for a borrowed idea."""
    errors = schema_validate(rec, _schema("opportunity"))
    if not errors:
        covers = rec.get("covers") or {}
        for i, o in enumerate(rec["opportunities"]):
            for e in o["evidence"]:
                if e.get("file") and covers and e["file"] not in covers:
                    errors.append(f"opportunity {i}: evidence file {e['file']} is not in covers (read it, then list it)")
            if o["kind"] in OPPORTUNITY_KINDS_NEED_REASON and not o.get("inspired_by"):
                errors.append(f"opportunity {i}: a borrowed idea must say where it comes from (inspired_by)")
    if secret_hits(rec):
        errors.append("opportunities record contains what looks like a secret value")
    return errors


def inventory_files(out: Path) -> dict[str, dict] | None:
    path = out / "inventory.json"
    if not path.exists():
        return None
    return {f["path"]: f for f in read_json_checked(path, "re-run `statemap inventory`", ("files",))["files"]}


def validate_paths(out: Path, paths: list[Path]) -> tuple[int, list[str]]:
    """Validate fragment files; returns (error count, report lines)."""
    files = inventory_files(out)
    report: list[str] = []
    total = 0
    for path in paths:
        try:
            frag = read_json(path)
        except (OSError, ValueError) as exc:
            report.append(f"FAIL {path}: cannot read JSON: {exc}")
            total += 1
            continue
        errors, warnings = check_fragment(frag, files)
        total += len(errors)
        status = "FAIL" if errors else ("WARN" if warnings else "ok")
        report.append(f"{status} {path}")
        report.extend(f"  error: {e}" for e in errors)
        report.extend(f"  warning: {w}" for w in warnings)
    return total, report


def check_planned(doc: Any) -> list[str]:
    """A planned fragment on its own: schema, a machine marked new or extending, references
    inside new machines, unique ids, and no secret values. `planning.model_errors` checks it
    against the model and the mission."""
    errors = schema_validate(doc, _schema("planned"))
    if errors:
        return errors
    seen_m: set[str] = set()
    for m in doc["machines"]:
        where = f"machine {m['id']}"
        if m["id"] in seen_m:
            errors.append(f"{where}: listed twice (put all its planned states and transitions under one entry)")
        seen_m.add(m["id"])
        if bool(m.get("planned")) == bool(m.get("extends")):
            errors.append(f"{where}: mark it planned (a new machine) or extends (adds to a machine in the model), not both "
                          "or neither")
        if m.get("planned") and (not m.get("layer") or not m.get("kind")):
            errors.append(f"{where}: a new machine needs layer and kind")
        states = [s["id"] for s in m["states"]]
        dupes = sorted({s for s in states if states.count(s) > 1})
        if dupes:
            errors.append(f"{where}: duplicate state ids {dupes}")
        tids = [t["id"] for t in m["transitions"]]
        tdupes = sorted({t for t in tids if tids.count(t) > 1})
        if tdupes:
            errors.append(f"{where}: duplicate transition ids {tdupes}")
        if m.get("planned"):
            known = set(states)
            for init in m.get("initial", []):
                if init not in known:
                    errors.append(f"{where}: initial state {init!r} is not in its states")
            if not m.get("initial") and not any(s["kind"] == "initial" for s in m["states"]):
                errors.append(f"{where}: a new machine needs an initial state")
            for t in m["transitions"]:
                for key in ("from", "to", "failure_to"):
                    v = t.get(key)
                    if v and v != "*" and v not in known:
                        errors.append(f"{where} transition {t['id']}: {key} {v!r} is not in its states")
                if t.get("change"):
                    errors.append(f"{where} transition {t['id']}: change needs a machine in the model (extends)")
    if doc.get("status") == "accepted" and not doc.get("accepted"):
        errors.append("status accepted is set only by `statemap plan accept`")
    if secret_hits(doc):
        errors.append("planned fragment contains what looks like a secret value")
    return errors
