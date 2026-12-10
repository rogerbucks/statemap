"""The diverge lane: bold improvements, kept apart from the conformance findings.

The checks reward conformity, simplify pushes towards fewer states, and a mission derived
from the code describes what already exists. The opportunities pass pushes the other way:
a subagent on the strongest tier reads one component's model, the mission (with its
experience block) and the confirmed findings, and proposes new states and moments, less
friction, delight, and ideas proven in other products of the same kind.

Its records (statemap.opportunity/1, in `<OUT>/opportunities/<component>.json`) are ideas,
not defects:

- they show in the report in their own section, never among the findings;
- they never go into tasks.md or a fix brief;
- a person promotes one (`statemap opportunity promote <id>`) to make it a candidate
  finding with source `opportunity`. From there it is verified and fixed like any other.

A promoted opportunity is copied into `<OUT>/opportunities-promoted.json`, so a re-run of
the pass that words it differently does not lose it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .checks import check, finding
from .util import StatemapError, fingerprint, now_iso, read_json, warn, write_json

OPP_DIR = "opportunities"
PROMOTED_FILE = "opportunities-promoted.json"


def opp_id(component: str, kind: str, first: dict[str, Any], n: int) -> str:
    """From where the idea points, not the words chosen, so a re-run keeps ids where it can."""
    base = fingerprint("opportunity", component, kind, first.get("file", ""), str(first.get("line", 0)))[2:]
    return f"O-{base}" if n == 1 else f"O-{base}.{n}"


def load(out: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Every valid opportunity, tagged with its id and component; and the records that are unusable."""
    from .validate import check_opportunities
    folder = out / OPP_DIR
    opps: list[dict[str, Any]] = []
    bad: list[str] = []
    if not folder.exists():
        return opps, bad
    for path in sorted(folder.glob("*.json")):
        try:
            rec = read_json(path)
        except (OSError, ValueError):
            warn(f"{OPP_DIR}/{path.name}: not JSON; skipped")
            bad.append(path.stem)
            continue
        errors = check_opportunities(rec)
        if errors:
            warn(f"{OPP_DIR}/{path.name}: skipped: " + "; ".join(errors[:3]))
            bad.append(path.stem)
            continue
        used: dict[str, int] = {}
        for o in rec["opportunities"]:
            if not o.get("evidence"):
                warn(f"{OPP_DIR}/{path.name}: an opportunity with no evidence is skipped")
                continue
            key = f"{o['kind']}:{o['evidence'][0].get('file')}:{o['evidence'][0].get('line', 0)}"
            used[key] = used.get(key, 0) + 1
            opps.append(dict(o, id=opp_id(rec["component"], o["kind"], o["evidence"][0], used[key]),
                             component=rec["component"], covers=rec.get("covers", {})))
    return opps, bad


def promoted(out: Path, strict: bool = False) -> list[dict[str, Any]]:
    """The promoted opportunities. Reading for the report, a bad file is a warning; before a write
    (strict), it is an error, so a rewrite never drops the promotions already recorded."""
    path = out / PROMOTED_FILE
    if not path.exists():
        return []
    try:
        doc = read_json(path)
        if strict and not (isinstance(doc, dict) and "promoted" in doc):
            raise ValueError("no 'promoted' list")
        rows = doc.get("promoted", [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) and "id" in r for r in rows):
            raise ValueError("'promoted' is not a list of records with ids")
        return rows
    except (OSError, ValueError, AttributeError) as exc:
        if strict:
            raise StatemapError(f"{PROMOTED_FILE} is unreadable ({exc}); fix or restore it before promoting, "
                                "so the promotions it holds are not lost") from exc
        warn(f"{PROMOTED_FILE} is unreadable; promoted opportunities were not loaded")
        return []


def attach(model: dict[str, Any], out: Path) -> None:
    from .simplify import stale_files
    opps, bad = load(out)
    for o in opps:
        o["stale"] = bool(stale_files(model, o.get("covers", {})))
    model["opportunities"] = opps
    model["opportunities_unusable"] = bad
    model["opportunities_promoted"] = promoted(out)


def promote(out: Path, oid: str, note: str = "") -> dict[str, Any]:
    """Record a person's decision to treat an opportunity as work. Returns the copy kept."""
    opps, _ = load(out)
    match = next((o for o in opps if o["id"] == oid), None)
    if match is None:
        raise StatemapError(f"no opportunity {oid!r}: `statemap opportunity list` shows the ids")
    rows = promoted(out, strict=True)
    if any(r["id"] == oid for r in rows):
        raise StatemapError(f"{oid} is already promoted")
    keep = {k: v for k, v in match.items() if k != "covers"}
    keep.update(promoted_at=now_iso())
    if note:
        keep["note"] = note
    rows.append(keep)
    write_json(out / PROMOTED_FILE, {"schema": "statemap.promoted/1", "promoted": rows})
    return keep


EFFORT_SEVERITY = {"small": "low", "medium": "low", "large": "info"}


@check("promoted-opportunity", "experience")
def _promoted(model):
    """Only what a person promoted becomes a finding; the rest stays in its own section."""
    for o in model.get("opportunities_promoted", []):
        f = finding("promoted-opportunity", "experience", EFFORT_SEVERITY.get(o.get("effort"), "low"),
                    f"[{o['kind']}] {o['title']}: {o['idea']} Why: {o['rationale']} "
                    f"(effort {o['effort']}, risk {o['risk']}{'; ' + o['risk_note'] if o.get('risk_note') else ''})",
                    subject=o["id"], layer="workflow",
                    evidence=[e for e in o["evidence"] if e.get("line")], suggestion=o["idea"])
        f.update(source="opportunity", opportunity=o["id"])
        yield f


def pass_state(out: Path, model: dict[str, Any], component: str) -> str:
    """missing (or unusable), stale (a file it read has changed) or done."""
    from .simplify import stale_files
    from .validate import check_opportunities
    path = out / OPP_DIR / f"{component}.json"
    if not path.exists():
        return "missing"
    try:
        rec = read_json(path)
    except (OSError, ValueError):
        return "missing"
    if check_opportunities(rec):
        return "missing"
    return "stale" if stale_files(model, rec.get("covers", {})) else "done"
