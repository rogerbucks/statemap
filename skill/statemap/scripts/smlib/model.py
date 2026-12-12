"""Stages 3 and 4: stitch fragments into one model, then lift the architecture layer.

Stitch merges machines that share an id across files, applies annotations from the
lift and security passes, and records every conflict as a problem rather than
choosing silently. Lift builds the event index and the architecture system machine.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import deploy
from .inventory import component_of
from .util import bundle_paths, now_iso, read_json, read_json_checked, warn
from .validate import PASS_PREFIXES, annotation_errors, check_fragment, inventory_files, inventory_repo

KIND_STRENGTH = ["normal", "wait", "initial", "error", "terminal"]
CROSS_CHANNELS = {"call", "http", "queue", "signal", "db", "handoff"}
ENTRY_CHANNELS = {"http", "cli", "cron", "ui", "external"}

DEPLOY_ARRAYS = ("exposures", "deploy_services", "deploy_settings")  # what a deployment file's fragment adds to the model

STATE_FIELDS = {"label", "declared", "trust", "privilege", "requires", "has_timeout", "kind"}
TRANSITION_FIELDS = {
    "guard", "guard_expr", "auth", "action", "emits", "entry", "can_fail", "failure_to", "retries",
    "idempotent", "writes", "locked", "concurrent", "untrusted_input", "sink", "sanitised",
    "sanitises", "crosses_boundary", "channel", "confidence", "propagates", "registered",
}


def transition_id(t: dict[str, Any]) -> str:
    if t.get("id"):
        return t["id"]
    raw = f"{t['from']}-{t['event']}->{t['to']}"
    return re.sub(r"[^A-Za-z0-9_.:>*-]", "_", raw)


def event_key(channel: str | None, event: str) -> str:
    return f"{channel or 'internal'}:{event}"


def _merge_evidence(a: list[dict], b: list[dict]) -> list[dict]:
    seen = {(e["file"], e["line"]) for e in a}
    return a + [e for e in b if (e["file"], e["line"]) not in seen]


def load_fragments(out: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    files = inventory_files(out)
    repo = inventory_repo(out)
    frags: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    frag_dir = out / "fragments"
    for path in sorted(frag_dir.glob("*.json")) if frag_dir.exists() else []:
        try:
            frag = read_json(path)
        except (OSError, ValueError) as exc:
            problems.append({"type": "fragment-unreadable", "file": path.name, "detail": str(exc)})
            warn(f"skipping unreadable fragment {path.name}: {exc}")
            continue
        info = (files or {}).get(frag.get("file", "")) if isinstance(frag, dict) else None
        if info and info.get("status") in ("ignored", "generated") and not str(frag["file"]).startswith(PASS_PREFIXES):
            continue  # no longer extractable (for example test data after an upgrade): not modelled, not stale
        errors, warnings = check_fragment(frag, files, repo)
        if errors:
            problems.append({"type": "fragment-invalid", "file": path.name, "detail": errors[:5]})
            warn(f"skipping invalid fragment {path.name}: {errors[0]}")
            continue
        if any("stale" in w for w in warnings):
            if frag["file"].startswith(PASS_PREFIXES):
                # A pass that read code which has since changed would overwrite fresh extraction with old judgement.
                problems.append({"type": "pass-stale", "file": frag["file"], "detail": [w for w in warnings if "stale" in w][:3]})
                warn(f"not applying stale pass {path.name}: re-run it")
                continue
            problems.append({"type": "fragment-stale", "file": frag["file"], "detail": "source changed since extraction"})
        frags.append(frag)
    return frags, problems


def stitch(frags: list[dict[str, Any]], problems: list[dict[str, Any]], comp_map: dict[str, str],
           root: str = "") -> dict[str, Any]:
    machines: dict[str, dict[str, Any]] = {}
    links: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    label_notes: list[dict[str, Any]] = []
    secrets: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    deploy: dict[str, list[dict[str, Any]]] = {k: [] for k in DEPLOY_ARRAYS}
    config_reads: list[dict[str, Any]] = []  # the keys the code reads, which a deployment setting is checked against
    components: dict[str, dict[str, Any]] = defaultdict(lambda: {"files": [], "machines": []})

    for frag in frags:
        is_pass = frag["file"].startswith(PASS_PREFIXES)
        comp = frag.get("component") or (frag["file"].split("/", 1)[1] if is_pass else component_of(frag["file"], comp_map, root))
        if not is_pass:
            components[comp]["files"].append(frag["file"])
        for m in frag["machines"]:
            m_comp = m.get("component") or comp
            cur = machines.get(m["id"])
            if cur is None:
                cur = {
                    "id": m["id"], "layer": m["layer"], "kind": m["kind"], "name": m.get("name", m["id"]),
                    "component": m_comp, "initial": [], "long_lived": bool(m.get("long_lived")),
                    "states": {}, "transitions": {}, "files": [], "evidence": [], "_votes": defaultdict(int),
                }
                if m.get("summary"):
                    cur["summary"] = m["summary"]
                machines[m["id"]] = cur
            else:
                for field in ("layer", "kind"):
                    if cur[field] != m[field]:
                        problems.append({
                            "type": "machine-conflict", "machine": m["id"],
                            "detail": f"{field} is {cur[field]!r} in one file and {m[field]!r} in {frag['file']}",
                        })
                cur["long_lived"] = cur["long_lived"] or bool(m.get("long_lived"))
            if m.get("summary") and not cur.get("summary"):
                cur["summary"] = m["summary"]
            if frag["file"] not in cur["files"]:
                cur["files"].append(frag["file"])
            # The machine belongs to the component that declares it, else the one that touches it most.
            declared = sum(1 for t in m["transitions"] if t["source"] in ("declared", "both"))
            cur["_votes"][m.get("component") or comp] += 1 + 2 * declared + len(m["transitions"])
            cur["evidence"] = _merge_evidence(cur["evidence"], m.get("evidence", []))
            for init in m.get("initial", []):
                if init not in cur["initial"]:
                    cur["initial"].append(init)
            for s in m["states"]:
                old = cur["states"].get(s["id"])
                if old is None:
                    cur["states"][s["id"]] = dict(s, evidence=list(s.get("evidence", [])))
                    continue
                if old["kind"] != s["kind"]:
                    problems.append({
                        "type": "state-kind-conflict", "machine": m["id"], "state": s["id"],
                        "detail": f"kind {old['kind']!r} vs {s['kind']!r} (in {frag['file']})",
                        "evidence": (old.get("evidence") or [])[:1] + (s.get("evidence") or [])[:1],
                    })
                    if KIND_STRENGTH.index(s["kind"]) > KIND_STRENGTH.index(old["kind"]):
                        old["kind"] = s["kind"]
                for k, v in s.items():
                    if k not in ("id", "kind", "evidence") and k not in old:
                        old[k] = v
                old["evidence"] = _merge_evidence(old.get("evidence", []), s.get("evidence", []))
            for t in m["transitions"]:
                tid = transition_id(t)
                old = cur["transitions"].get(tid)
                if old is None:
                    nt = dict(t, id=tid, sources=_sources_of(t))
                    nt.pop("source", None)
                    cur["transitions"][tid] = nt
                    continue
                t_sources = _sources_of(t)
                if "observed" in t_sources and "observed" not in old["sources"]:
                    # The code's own event name and channel win over a declaration's label.
                    old["event"] = t["event"]
                    if t.get("channel"):
                        old["channel"] = t["channel"]
                for src in t_sources:
                    if src not in old["sources"]:
                        old["sources"].append(src)
                _merge_transition(old, t, m["id"], tid, frag["file"], problems)
                if t.get("label") and not old.get("label"):
                    old["label"] = t["label"]
        for ln in frag.get("label_notes", []):
            label_notes.append(dict(ln, file=frag["file"]))
        for link in frag.get("links", []):
            links.append(dict(link, file=frag["file"]))
        for ref in frag.get("refs", []):
            refs.append(dict(ref, file=frag["file"]))
        for sec in frag.get("secrets_seen", []):
            secrets.append(sec)
        for ann in frag.get("annotations", []):
            annotations.append(dict(ann, file=frag["file"]))
        for key in DEPLOY_ARRAYS:
            for item in frag.get(key, []):
                deploy[key].append(dict(item, file=frag["file"]))
        for item in frag.get("config_reads", []):
            config_reads.append(dict(item, file=frag["file"]))

    for ann in annotations:
        _apply_annotation(machines, ann, problems)

    out_machines = []
    for mid in sorted(machines):
        m = machines[mid]
        votes = m.pop("_votes")
        if votes:
            m["component"] = max(sorted(votes), key=lambda c: votes[c])
        for s in m["states"].values():
            if s["kind"] == "initial" and s["id"] not in m["initial"]:
                m["initial"].append(s["id"])
        m["states"] = list(m["states"].values())
        m["transitions"] = list(m["transitions"].values())
        components[m["component"]]["machines"].append(mid)
        out_machines.append(m)
    return {
        "machines": out_machines, "links": links, "refs": refs, "label_notes": label_notes, "secrets_seen": secrets,
        "components": {k: dict(v) for k, v in sorted(components.items())},
        **{k: v for k, v in deploy.items() if v},
        **({"config_reads": config_reads} if config_reads else {}),
    }


# When two files describe one transition differently, keep the riskier reading so a check
# is never silenced by whichever file happened to be merged last.
RISK_TRUE_WINS = ("can_fail", "retries", "concurrent", "untrusted_input", "crosses_boundary", "entry", "registered")
SAFE_FALSE_WINS = ("idempotent", "locked", "sanitised", "sanitises", "propagates")
UNION_FIELDS = ("writes",)


def _merge_transition(old: dict[str, Any], t: dict[str, Any], mid: str, tid: str, file: str,
                      problems: list[dict[str, Any]]) -> None:
    for k, v in t.items():
        if k in ("id", "source", "evidence"):
            continue
        if k not in old:
            old[k] = v
        elif k in RISK_TRUE_WINS:
            old[k] = bool(old[k]) or bool(v)
        elif k in SAFE_FALSE_WINS:
            old[k] = bool(old[k]) and bool(v)
        elif k in UNION_FIELDS:
            old[k] = old[k] + [x for x in v if x not in old[k]]
        elif k == "emits":
            seen = {(e["event"], e.get("channel")) for e in old[k]}
            old[k] = old[k] + [e for e in v if (e["event"], e.get("channel")) not in seen]
        elif k == "auth" and sorted(old[k]) != sorted(v):
            both = [a for a in old[k] if a in v]
            problems.append({"type": "auth-conflict", "machine": mid, "transition": tid, "file": file,
                             "detail": f"auth {old[k]} vs {v}: keeping only what both agree on, {both}"})
            old[k] = both
    old["evidence"] = _merge_evidence(old["evidence"], t["evidence"])


def _apply_annotation(machines: dict[str, Any], ann: dict[str, Any], problems: list[dict[str, Any]]) -> None:
    target = ann["target"]
    sep = "#" if "#" in target else "@"
    mid, sub = target.split(sep, 1)
    m = machines.get(mid)
    if m is None:
        problems.append({"type": "annotation-target-missing", "target": target, "file": ann["file"], "detail": "no such machine"})
        return
    if sep == "@":
        node = m["states"].get(sub)
        allowed = STATE_FIELDS
    else:
        node = m["transitions"].get(sub)
        allowed = TRANSITION_FIELDS
    if node is None:
        problems.append({"type": "annotation-target-missing", "target": target, "file": ann["file"],
                         "detail": f"no such {'state' if sep == '@' else 'transition'}"})
        return
    errors = annotation_errors(ann)
    if errors:
        problems.append({"type": "annotation-refused", "target": target, "file": ann["file"], "detail": errors[:3]})
        return
    # A pass reviews the whole transition, so its values replace the extractor's.
    for k, v in (ann.get("set") or {}).items():
        if k in allowed:
            node[k] = v
    for k in ann.get("remove") or []:
        if k in allowed:
            node.pop(k, None)
    if ann.get("evidence"):
        node["evidence"] = _merge_evidence(node.get("evidence", []), ann["evidence"])


def build_events(machines: list[dict[str, Any]]) -> dict[str, dict[str, list]]:
    events: dict[str, dict[str, list]] = defaultdict(lambda: {"emitters": [], "consumers": []})
    for m in machines:
        for t in m["transitions"]:
            for e in t.get("emits", []):
                events[event_key(e.get("channel", "signal"), e["event"])]["emitters"].append(
                    {"machine": m["id"], "transition": t["id"], "component": m["component"]})
            ch = t.get("channel", "internal")
            if ch != "internal":
                events[event_key(ch, t["event"])]["consumers"].append(
                    {"machine": m["id"], "transition": t["id"], "component": m["component"],
                     "entry": bool(t.get("entry")), "registered": bool(t.get("registered"))})
    return {k: events[k] for k in sorted(events)}


def lift_architecture(machines: list[dict[str, Any]], events: dict[str, Any], components: dict[str, Any]) -> dict[str, Any]:
    """The system view: components as states, entries and cross-component events as transitions."""
    states = [{"id": "outside", "kind": "initial", "label": "Outside the system"}]
    comp_names = sorted(c for c in components if components[c].get("machines"))
    states += [{"id": c, "kind": "normal", "label": c} for c in comp_names]
    trans: dict[str, dict[str, Any]] = {}
    by_id = {m["id"]: m for m in machines}
    for m in machines:
        for t in m["transitions"]:
            if t.get("entry"):
                ch = t.get("channel", "external")
                tid = re.sub(r"[^A-Za-z0-9_.:>*-]", "_", f"outside-{ch}:{t['event']}->{m['component']}")
                trans.setdefault(tid, {
                    "id": tid, "from": "outside", "to": m["component"], "event": t["event"], "channel": ch,
                    "entry": True, "sources": ["inferred"], "confidence": t.get("confidence", "medium"),
                    "evidence": t["evidence"][:1], "auth": t.get("auth", []),
                })
    for key, ev in events.items():
        for e in ev["emitters"]:
            for c in ev["consumers"]:
                if e["component"] == c["component"]:
                    continue
                tid = re.sub(r"[^A-Za-z0-9_.:>*-]", "_", f"{e['component']}-{key}->{c['component']}")
                src_t = next((t for t in by_id[e["machine"]]["transitions"] if t["id"] == e["transition"]), {})
                trans.setdefault(tid, {
                    "id": tid, "from": e["component"], "to": c["component"], "event": key.split(":", 1)[1],
                    "channel": key.split(":", 1)[0], "sources": ["inferred"], "confidence": "medium",
                    "evidence": src_t.get("evidence", [])[:1],
                })
    return {
        "id": "architecture:system", "layer": "architecture", "kind": "component", "name": "System components",
        "component": "(system)", "initial": ["outside"], "long_lived": True, "states": states,
        "transitions": list(trans.values()), "files": [], "evidence": [], "generated": True,
    }


def resolve_links(model: dict[str, Any], problems: list[dict[str, Any]]) -> None:
    index = {m["id"]: m for m in model["machines"]}
    for link in model["links"]:
        link["resolved"] = True
        for end in (link["from"], link["to"]):
            parts = re.match(r"^([^#@]+)(?:([#@])(.+))?$", end)
            mid, sep, sub = parts.group(1), parts.group(2) or "", parts.group(3) or ""
            m = index.get(mid)
            ok = m is not None
            if ok and sep == "@":
                ok = any(s["id"] == sub for s in m["states"])
            elif ok and sep == "#":
                ok = any(t["id"] == sub for t in m["transitions"])
            if not ok:
                link["resolved"] = False
                problems.append({"type": "link-target-missing", "target": end, "file": link["file"],
                                 "detail": f"{link['type']} link {link['from']} -> {link['to']}",
                                 "evidence": link.get("evidence", [])})


def resolve_refs(model: dict[str, Any], out: Path) -> list[dict[str, Any]]:
    sym_path = out / "symbols.json"
    symbols = read_json_checked(sym_path, "re-run `statemap inventory`", ("symbols",))["symbols"] if sym_path.exists() else []
    names = {s["name"] for s in symbols}
    routes = {s["name"] for s in symbols if s["kind"] == "route"}
    route_events = {k.split(":", 1)[1] for k in model["events"] if k.startswith("http:")}
    event_names = {k.split(":", 1)[1] for k in model["events"]}
    unresolved = []
    for ref in model["refs"]:
        sym = ref["symbol"]
        kind = ref["kind"]
        if kind in ("import", "table", "config"):
            continue
        last = re.split(r"[.:/]", sym)[-1] if kind == "call" else sym
        if kind == "call" and last in names:
            continue
        if kind == "route" and (sym in routes or sym in route_events or sym.rsplit(" ", 1)[-1] in routes):
            continue
        if kind == "event" and sym in event_names:
            continue
        unresolved.append(ref)
    return unresolved


def _sources_of(t: dict[str, Any]) -> list[str]:
    """A transition's source as a list. `both` is a move one file declares (a table, an enum) and also makes."""
    return ["declared", "observed"] if t["source"] == "both" else [t["source"]]


def _join_deployment(model: dict[str, Any], cfg: dict[str, Any], inventory: dict[str, Any] | None,
                     problems: list[dict[str, Any]]) -> dict[str, Any]:
    """Match what the deployment files publish to the code model (deploy.join); its disagreements join the problems."""
    from .checks import proven_rank  # late: checks imports this module
    joined = deploy.join(model, cfg, inventory, proven_rank)
    problems.extend(joined.pop("problems", []))
    return joined


def build(out: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    frags, problems = load_fragments(out)
    if not frags:
        warn("no valid fragments: the model is empty (has extraction run?)")
    inv_path = out / "inventory.json"
    inventory = read_json_checked(inv_path, "re-run `statemap inventory`", ("files",)) if inv_path.exists() else None
    root = inventory.get("root", "") if inventory else ""
    stitched = stitch(frags, problems, cfg.get("components", {}), root)
    events = build_events(stitched["machines"])
    arch = lift_architecture(stitched["machines"], events, stitched["components"])
    machines = stitched["machines"] + ([arch] if len(arch["states"]) > 1 else [])
    coverage = {"files": 0, "fragments": len([f for f in frags if not f["file"].startswith(PASS_PREFIXES)])}
    if inventory:
        coverage["files"] = len([f for f in inventory["files"] if f.get("status") in ("new", "changed", "unchanged")])
        if inventory.get("test_data_skipped"):
            coverage["test_data_skipped"] = inventory["test_data_skipped"]
    file_hashes = {f["path"]: f["sha256"] for f in inventory["files"] if f.get("sha256")} if inventory else {}
    model: dict[str, Any] = {
        "schema": "statemap.model/1",
        "bundle": cfg["name"],
        "bundle_role": "source",
        "generated": now_iso(),
        "repo": cfg["repo"],
        "privilege_order": cfg["privilege_order"],
        "experience_settings": cfg.get("experience") or {},
        "coverage": coverage,
        "file_hashes": file_hashes,
        "components": stitched["components"],
        "machines": machines,
        "events": events,
        "links": stitched["links"],
        "refs": stitched["refs"],
        "label_notes": stitched.get("label_notes", []),
        "secrets_seen": stitched["secrets_seen"],
        "problems": problems,
    }
    if inventory and inventory.get("scope"):
        sc = inventory["scope"]
        model["scope"] = {"since": sc["since"], "commit": sc["commit"], "files": len(sc["files"])}
    for key in (*DEPLOY_ARRAYS, "config_reads"):
        if stitched.get(key):
            model[key] = stitched[key]
    resolve_links(model, problems)
    model["refs_unresolved"] = resolve_refs(model, out)
    model["exposure_join"] = _join_deployment(model, cfg, inventory, problems)
    # Keep verdicts from an earlier run: findings are re-derived by `analyse`.
    src = bundle_paths(out, cfg["name"])["source"]
    if src.exists():
        try:
            old = read_json(src)
            if not isinstance(old, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as exc:
            # Never drop verdicts silently: keep the unreadable file beside the new one and say so.
            backup = src.with_name(src.name + ".corrupt")
            try:
                src.replace(backup)
                kept = f"kept as {backup.name}"
            except OSError:
                kept = "could not be kept"
            warn(f"the previous model {src.name} is unreadable ({exc}); its verdicts, fixes and gaps are not carried over ({kept})")
            old = {}
        model["findings"] = old.get("findings", [])
        model["gaps"] = old.get("gaps", [])
        if old.get("applied_fix_records"):
            model["applied_fix_records"] = old["applied_fix_records"]
    return model
