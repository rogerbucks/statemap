"""What changed since the last scan: a snapshot per scan, the diff between two, and neighbour re-checks.

A snapshot is a small JSON file in <OUT>/history/, written by `statemap finish`. It holds what a
diff needs and nothing more: finding ids with their check, severity, status and subject, gap ids
and statuses, mission capability statuses, counts, a short hash of every file that had a fragment,
and the git commit of the reviewed repo. New sections go in as new keys (readers use .get), so a
later stage, such as planned states, can add its own without a schema change.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .checks import statuses
from .inventory import extractable, fragment_state, repo_commit
from .util import SEVERITY_ORDER, StatemapError, now_iso, read_json, sev_rank, write_json

SCHEMA = "statemap.snapshot/1"
OPEN = statuses("open")  # the lifecycle table in checks.py
GONE = ("resolved",)
SEVERITIES = SEVERITY_ORDER
HASH_LEN = 16
MAX_NEIGHBOURS = 40  # most findings one run sends back by neighbour; the rest wait for the next run


def history_dir(out: Path) -> Path:
    return out / "history"


def list_snapshots(out: Path) -> list[Path]:
    """Snapshot files, oldest first (their names are timestamps)."""
    d = history_dir(out)
    return sorted(d.glob("*.json")) if d.is_dir() else []


def load_snapshot(path: Path) -> dict[str, Any]:
    try:
        snap = read_json(path)
    except (OSError, ValueError) as exc:
        raise StatemapError(f"cannot read snapshot {path.name}: {exc}") from None
    if not isinstance(snap, dict) or snap.get("schema") != SCHEMA:
        raise StatemapError(f"{path.name} is not a statemap snapshot")
    snap.setdefault("id", path.stem)
    return snap


def latest_snapshot(out: Path) -> dict[str, Any] | None:
    for path in reversed(list_snapshots(out)):
        try:
            return load_snapshot(path)
        except StatemapError:
            continue
    return None


def _short(sha: str) -> str:
    return sha[:HASH_LEN]


def modelled_hashes(out: Path) -> dict[str, str]:
    """Short hash of every file whose fragment is current: the files the model really rests on."""
    inv_path = out / "inventory.json"
    if not inv_path.exists():
        return {}
    inv = read_json(inv_path)
    return {f["path"]: _short(f["sha256"]) for f in extractable(inv) if fragment_state(out, f) == "done"}


def make_snapshot(model: dict[str, Any], out: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    from .planning import snapshot_rows
    findings = {
        f["id"]: {k: f.get(k) for k in ("check", "severity", "status", "subject") if f.get(k) is not None}
        | {"title": f.get("message", "")[:140]}
        | ({"recheck": f["recheck"]["reason"]} if f.get("recheck") else {})
        for f in model.get("findings", [])
    }
    gaps = {g["id"]: {"status": g.get("status", "open"), "title": g.get("summary", "")[:140]} for g in model.get("gaps", [])}
    mission = {r["id"]: {"kind": r.get("kind"), "status": r.get("status"), "title": r.get("text", "")[:100]}
               for r in model.get("mission_status", [])}
    open_f = [f for f in model.get("findings", []) if f.get("status", "candidate") in OPEN]
    inv_scope = None
    inv_path = out / "inventory.json"
    if inv_path.exists():
        sc = read_json(inv_path).get("scope")
        if sc:
            inv_scope = {"since": sc["since"], "commit": sc["commit"], "files": len(sc["files"])}
    return {
        "schema": SCHEMA,
        "created": now_iso(),
        "commit": repo_commit(Path(cfg["repo"])),
        "scope": inv_scope,
        "counts": {
            "findings": dict(Counter(f.get("status", "candidate") for f in model.get("findings", []))),
            "open_by_severity": dict(Counter(f["severity"] for f in open_f)),
            "gaps": dict(Counter(g.get("status", "open") for g in model.get("gaps", []))),
            "machines": len(model.get("machines", [])),
            "events": len(model.get("events", {})),
            "files_modelled": 0,  # set below
        },
        "findings": findings,
        "gaps": gaps,
        "mission": mission,
        "plans": snapshot_rows(model),
        "files": {},
    }


def save_snapshot(model: dict[str, Any], out: Path, cfg: dict[str, Any]) -> Path:
    snap = make_snapshot(model, out, cfg)
    snap["files"] = modelled_hashes(out)
    snap["counts"]["files_modelled"] = len(snap["files"])
    d = history_dir(out)
    d.mkdir(exist_ok=True)
    # Seconds, then a two-digit counter, so names sort in scan order even within one second.
    stamp = re.sub(r"[^0-9A-Za-z]", "", snap["created"])[:15] or "snapshot"
    n = 0
    while True:
        path = d / f"{stamp}-{n:02d}.json"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # claim the name, owner-only; write_json replaces it
            break
        except FileExistsError:
            n += 1
    snap["id"] = path.stem
    try:
        write_json(path, snap)
    except BaseException:
        path.unlink(missing_ok=True)  # do not leave the empty claim behind
        raise
    keep = max(1, int(cfg.get("history_keep", 20)))
    old = list_snapshots(out)
    for p in old[:-keep]:
        try:
            p.unlink()
        except OSError:
            pass
    return path


def resolve_against(out: Path, against: str | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The latest snapshot, and the one to compare it with. `against` is "previous" (default) or a snapshot id."""
    paths = list_snapshots(out)
    if not paths:
        raise StatemapError("no snapshots yet: `statemap finish` saves one each scan")
    cur = load_snapshot(paths[-1])
    if against in (None, "previous"):
        return cur, (load_snapshot(paths[-2]) if len(paths) > 1 else None)
    name = Path(against).stem
    for p in paths[:-1]:
        if p.stem == name:
            return cur, load_snapshot(p)
    raise StatemapError(f"no snapshot {against!r} before the latest; `statemap diff` lists the ones kept")


# ---------- the diff ----------

def _entry(fid: str, f: dict[str, Any]) -> dict[str, Any]:
    return {"id": fid, "check": f.get("check", ""), "severity": f.get("severity", "info"), "status": f.get("status", ""),
            "subject": f.get("subject", ""), "title": f.get("title", "")}


def _sorted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (sev_rank(r["severity"]), r["id"]))


def diff_snapshots(cur: dict[str, Any], prev: dict[str, Any]) -> dict[str, Any]:
    cf, pf = cur.get("findings", {}), prev.get("findings", {})
    new, resolved, reopened, sev_changed, still, rechecked = [], [], [], [], [], []
    for fid, f in cf.items():
        st, old = f.get("status", "candidate"), pf.get(fid)
        ost = old.get("status", "candidate") if old else None
        row = _entry(fid, f)
        if f.get("recheck"):
            rechecked.append(dict(row, reason=f["recheck"]))
        if st in GONE:
            if old and ost not in GONE:
                resolved.append(row)
        elif st in OPEN:
            if old is None or ost == "rejected":
                new.append(row)
            elif st == "reopened" and ost != "reopened" or ost in ("resolved", "fixed"):
                reopened.append(row)
            elif old.get("severity") != f.get("severity"):
                sev_changed.append(dict(row, was=old.get("severity", "")))
            elif not f.get("recheck"):
                still.append(row)
        # A severity change on a reopened or new finding is not repeated: it is already listed once.
    for fid, old in pf.items():
        if fid not in cf and old.get("status", "candidate") in OPEN:
            resolved.append(dict(_entry(fid, old), status="resolved"))
    cg, pg = cur.get("gaps", {}), prev.get("gaps", {})
    gaps_opened = [dict(id=i, **g) for i, g in cg.items() if g.get("status") == "open" and pg.get(i, {}).get("status") != "open"]
    gaps_closed = [dict(id=i, **g, now=cg.get(i, {}).get("status", "gone")) for i, g in pg.items()
                   if g.get("status") == "open" and cg.get(i, {}).get("status") != "open"]
    cm, pm = cur.get("mission", {}), prev.get("mission", {})
    mission = [dict(id=i, kind=m.get("kind"), title=m.get("title", ""), was=pm.get(i, {}).get("status", "not tracked"),
                    now=m.get("status")) for i, m in cm.items() if pm.get(i, {}).get("status") != m.get("status")]
    mission += [dict(id=i, kind=m.get("kind"), title=m.get("title", ""), was=m.get("status"), now="removed")
                for i, m in pm.items() if i not in cm]
    plans = plan_progress(cur.get("plans") or {}, prev.get("plans") or {})
    cfiles, pfiles = cur.get("files", {}), prev.get("files", {})
    extracted = sorted(p for p, h in cfiles.items() if pfiles.get(p) != h)
    reused = sorted(p for p, h in cfiles.items() if pfiles.get(p) == h)
    removed = sorted(p for p in pfiles if p not in cfiles)
    return {
        "from": prev.get("id"), "to": cur.get("id"),
        "from_created": prev.get("created"), "to_created": cur.get("created"),
        "from_commit": (prev.get("commit") or {}).get("head"), "to_commit": (cur.get("commit") or {}).get("head"),
        "scope": cur.get("scope"),
        "findings": {"new": _sorted(new), "resolved": _sorted(resolved), "reopened": _sorted(reopened),
                     "severity_changed": _sorted(sev_changed), "still_open": _sorted(still),
                     "rechecked": _sorted(rechecked)},
        "gaps": {"opened": gaps_opened, "closed": gaps_closed},
        "mission": mission,
        "plans": plans,
        "files": {"extracted": extracted, "reused": len(reused), "removed": removed},
    }


def _plan_line(p: dict[str, Any] | None) -> str:
    if not p:
        return "not planned"
    ms = ", ".join(f"m{n} {st}" for n, st in sorted(p.get("milestones", {}).items(), key=lambda kv: int(kv[0])))
    total = sum(p.get(k, 0) for k in ("pending", "landed", "drift"))
    return (f"{p.get('status', 'proposed')}; {ms or 'no milestones'}; {p.get('landed', 0)} of {total} landed"
            + (f", {p['drift']} drift" if p.get("drift") else "") + f"; {p.get('design', 0)} design finding(s)")


def plan_progress(cur: dict[str, Any], prev: dict[str, Any]) -> list[dict[str, Any]]:
    """Plans whose milestones, landed elements or design findings changed between two scans."""
    keys = ("status", "milestones", "pending", "landed", "drift", "design")
    rows = []
    for pid in sorted(set(cur) | set(prev)):
        a, b = prev.get(pid), cur.get(pid)
        if a and b and all(a.get(k) == b.get(k) for k in keys):
            continue
        rows.append({"id": pid, "was": _plan_line(a), "now": _plan_line(b) if b else "removed"})
    return rows


def current_diff(out: Path, against: str | None = None) -> dict[str, Any] | None:
    """The diff the report shows, or None when there is no snapshot. A first scan has `first: True`."""
    paths = list_snapshots(out)
    if not paths:
        return None
    cur, prev = resolve_against(out, against)
    if prev is None:
        return {"first": True, "to": cur.get("id"), "to_created": cur.get("created"), "scope": cur.get("scope"),
                "to_commit": (cur.get("commit") or {}).get("head"), "counts": cur.get("counts", {})}
    return diff_snapshots(cur, prev)


def cost_line(d: dict[str, Any]) -> str:
    f = d["files"]
    total = len(f["extracted"]) + f["reused"]
    return (f"{len(f['extracted'])} of {total} modelled files re-extracted, {f['reused']} reused"
            + (f"; {len(f['removed'])} dropped" if f["removed"] else ""))


def text_report(d: dict[str, Any] | None, limit: int = 12) -> list[str]:
    """The diff as plain lines, for `statemap diff` and tasks.md."""
    if d is None:
        return ["No scan recorded yet: `statemap finish` saves the first snapshot."]
    if d.get("first"):
        c = d["counts"].get("findings", {})
        return [f"First recorded scan ({d['to']}): nothing to compare with yet. "
                + (", ".join(f"{v} {k}" for k, v in sorted(c.items())) or "no findings") + "."]
    out = [f"Since {d['from']} ({d['from_created']}), now {d['to']}:"]
    if d.get("from_commit") or d.get("to_commit"):
        out.append(f"Commit {(d['from_commit'] or 'none')[:10]} -> {(d['to_commit'] or 'none')[:10]}")
    if d.get("scope"):
        s = d["scope"]
        out.append(f"Scoped review: only files changed since {s['since']} ({s['commit']}) were re-read; "
                   "the rest was reused from earlier scans, so absence from this list is not clearance.")
    out.append("Cost: " + cost_line(d))
    fl = d["findings"]
    for key, label in (("new", "New"), ("reopened", "Reopened"), ("resolved", "Resolved"),
                       ("severity_changed", "Severity changed"), ("rechecked", "Sent back to verification (neighbour of a changed machine)")):
        rows = fl[key]
        out.append(f"{label}: {len(rows)}")
        for r in rows[:limit]:
            extra = f" (was {r['was']})" if r.get("was") else (f" because {r['reason']}" if r.get("reason") else "")
            out.append(f"  - {r['severity']} {r['check']} {r['id']}: {r['title']}{extra}")
        if len(rows) > limit:
            out.append(f"  ... and {len(rows) - limit} more")
    out.append(f"Still open, unchanged: {len(fl['still_open'])}")
    g = d["gaps"]
    out.append(f"Gaps opened {len(g['opened'])}, closed {len(g['closed'])}")
    for r in g["opened"][:limit]:
        out.append(f"  - opened {r['id']}: {r.get('title', '')}")
    for r in g["closed"][:limit]:
        out.append(f"  - closed {r['id']} ({r['now']}): {r.get('title', '')}")
    out.append(f"Mission capabilities changed: {len(d['mission'])}")
    for r in d["mission"][:limit]:
        out.append(f"  - {r['kind']} {r['id']}: {r['was']} -> {r['now']}")
    if d.get("plans"):
        out.append(f"Planned features changed: {len(d['plans'])}")
        for r in d["plans"][:limit]:
            out.append(f"  - {r['id']}: {r['was']} -> {r['now']}")
    return out


# ---------- neighbour re-checks ----------

def changed_files(model: dict[str, Any], baseline: dict[str, str] | None) -> set[str]:
    """Files whose content differs from the last snapshot (or that it did not hold). None means unknown."""
    if baseline is None:
        return set()
    hashes = model.get("file_hashes") or {}
    changed = {p for p, h in hashes.items() if p in baseline and baseline[p] != _short(h)}
    # A file new to the model changes what its neighbours depend on as much as an edit does.
    changed |= {p for p in baseline if p not in hashes}
    changed |= {p for p in hashes if p not in baseline}
    return changed


def neighbour_reasons(model: dict[str, Any], findings: list[dict[str, Any]], changed: set[str]) -> dict[str, str]:
    """Finding id -> why it should be checked again, for findings in unchanged files that depend on a changed machine.

    A finding depends on a machine when it names it: the finding's own machine, an event it is
    about (the emitters and consumers of that event), a link target, or a machine on its path.
    Only those, so the set stays small and each entry can say why it is there.
    """
    if not changed:
        return {}
    touched = {m["id"]: sorted(set(m.get("files") or []) & changed) for m in model.get("machines", [])}
    touched = {k: v for k, v in touched.items() if v}
    if not touched:
        return {}
    events = model.get("events", {})
    problems = model.get("problems", [])
    reasons: dict[str, str] = {}
    for f in findings:
        own_files = {e.get("file") for e in (f.get("evidence") or []) + (f.get("verdict_evidence") or [])}
        if own_files & changed:
            continue  # its own evidence changed: the verdict is dropped anyway
        why = None
        subject = f.get("subject", "")
        ev = events.get(subject) if f["check"] in ("orphan-emit", "orphan-consume") else None
        if ev:
            for role, key in (("emitter", "emitters"), ("consumer", "consumers")):
                hit = next((e["machine"] for e in ev[key] if e["machine"] in touched), None)
                if hit:
                    why = f"event `{subject}` has its {role} in `{hit}`, whose file {touched[hit][0]} changed"
                    break
        if not why and f["check"] == "broken-link":
            for p in problems:
                if p.get("type") in ("link-target-missing", "annotation-target-missing") and subject == f"{p['file']}:{p['target']}":
                    target = re.split(r"[@#]", p["target"])[0]
                    if target in touched:
                        why = f"its link target `{target}` is in a changed file ({touched[target][0]})"
                    break
        if not why and f.get("path"):
            for ref in f["path"]:
                mid = re.split(r"[@#]", ref)[0]
                if mid in touched and mid != f.get("machine"):
                    why = f"`{mid}` on its path changed (file {touched[mid][0]})"
                    break
        if not why and f.get("machine") in touched and f["check"] in ("orphan-emit", "orphan-consume", "broken-link"):
            why = f"`{f['machine']}` is in a changed file ({touched[f['machine']][0]})"
        if why:
            reasons[f["id"]] = why
    return reasons
