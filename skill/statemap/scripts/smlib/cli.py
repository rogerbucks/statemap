"""Command line for the statemap pipeline. Run `statemap.py --help`."""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from . import __version__, checks_deploy, delta, deploy, mission, opportunities, planning, simplify  # noqa: F401  (checks_deploy registers its checks)
from .checks import CHECKS, FIX_ROUND_CAP, analyse, check_gap_move, check_move, lifecycle_row, match_gaps, move, statuses
from .inventory import extractable, fragment_state, run_inventory
from .model import build
from .render import render
from .shard import (
    EXPLAINABLE,
    brief_audit,
    brief_explain,
    brief_extract,
    brief_fix,
    brief_mission,
    brief_opportunities,
    brief_pass,
    brief_review,
    brief_simplify,
    brief_verify,
    dispatch_plan,
    print_shards,
    run_shard,
    unchecked_below,
    verify_batches,
    wave_shards,
)
from .terms import term_key
from .util import (
    DEFAULT_CONFIG,
    SEVERITY_ORDER,
    StatemapError,
    bundle_paths,
    fingerprint,
    load_config,
    now_iso,
    out_dir,
    out_lock,
    read_json,
    read_json_checked,
    sev_rank,
    warn,
    write_json,
    write_text,
)
from .validate import (
    check_explain,
    check_fix,
    check_opportunities,
    check_review,
    check_simplify,
    check_verdict,
    inventory_files,
    validate_paths,
)


def cmd_init(args, out: Path) -> int:
    repo = Path(args.repo).expanduser().resolve()
    if not repo.is_dir():
        raise StatemapError(f"{repo} is not a folder")
    cfg_path = out / "config.json"
    if cfg_path.exists() and not args.force:
        raise StatemapError(f"{cfg_path} exists; pass --force to overwrite it")
    if cfg_path.exists():
        # --force re-points an existing review (for example at a fix worktree) and keeps its settings.
        cfg = read_json_checked(cfg_path, "fix or delete it, then run init again")
        if not isinstance(cfg, dict):
            raise StatemapError(f"{cfg_path.name} is not a settings object; fix or delete it, then run init again")
        cfg["repo"] = str(repo)
        if args.name:
            cfg["name"] = args.name
        elif not isinstance(cfg.get("name"), str) or not cfg["name"].strip():
            cfg["name"] = repo.name  # a missing or broken name falls back as a new review's would
    else:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.update(repo=str(repo), name=args.name or repo.name)
    if getattr(args, "documents", None):
        cfg["documents"] = args.documents
    # The bundle name becomes file names: keep it to a plain word.
    cfg["name"] = re.sub(r"[^A-Za-z0-9_.-]", "_", cfg["name"]).strip(".") or "review"
    write_json(cfg_path, cfg)
    try:
        out.relative_to(repo)
        print(f"note: the output folder is inside the repo; add `{out.relative_to(repo)}/` to its .gitignore", file=sys.stderr)
    except ValueError:
        pass
    print(f"initialised {out} for {repo} (bundle name {cfg['name']})")
    return 0


def cmd_inventory(args, out: Path) -> int:
    cfg = load_config(out)
    inv = run_inventory(out, cfg, since=args.since)
    if inv.get("scope"):
        sc = inv["scope"]
        print(f"scoped review: {len(sc['files'])} file(s) changed since {sc['since']} ({sc['commit']}), untracked files included; "
              "`statemap shard` will extract only those")
    status = Counter(f["status"] for f in inv["files"])
    langs = Counter(f["language"] for f in extractable(inv))
    print(f"{len(inv['files'])} files: " + ", ".join(f"{v} {k}" for k, v in sorted(status.items())))
    print("languages: " + ", ".join(f"{k} {v}" for k, v in langs.most_common()))
    deploy_kinds = Counter(f["deploy_kind"] for f in extractable(inv) if f.get("deploy_kind"))
    if deploy_kinds:
        print("deployment files: " + ", ".join(f"{k} {v}" for k, v in sorted(deploy_kinds.items()))
              + " (read by their own brief; values of secrets are hidden from it)")
    if inv["deleted"]:
        print(f"{len(inv['deleted'])} files deleted since last run; their fragments were removed")
    gen = [f["path"] for f in inv["files"] if f["status"] == "generated"]
    if gen:
        # A generated-file marker is just text in the file: say which files it kept out, so a person can check.
        print(f"{len(gen)} file(s) skipped as generated (header marker); check none is hand-written code:")
        for p in gen[:25]:
            print(f"  {p}")
        if len(gen) > 25:
            print(f"  ... and {len(gen) - 25} more (see inventory.json)")
    return 0


def cmd_shard(args, out: Path) -> int:
    cfg = load_config(out)
    data = run_shard(out, cfg, redo_all=args.all)
    print_shards(data)
    return 0


def cmd_brief(args, out: Path) -> int:
    cfg = load_config(out)
    if args.kind == "extract" and re.fullmatch(r"[Ww]\d+", args.target):
        for sid in wave_shards(out, args.target.upper()):
            print(brief_extract(out, cfg, sid))
        return 0
    if args.kind == "extract":
        path = brief_extract(out, cfg, args.target)
    elif args.kind in ("lift", "security"):
        path = brief_pass(out, cfg, args.kind, args.target)
    elif args.kind == "simplify":
        path = brief_simplify(out, cfg, args.target)
    elif args.kind == "opportunities":
        path = brief_opportunities(out, cfg, args.target)
        print(f"run it on the {cfg['models'].get('opportunities', 'deepest')} tier", file=sys.stderr)
    elif not re.fullmatch(r"[0-9]{1,6}", args.target):
        raise StatemapError(f"brief {args.kind} takes a batch number, not {args.target!r}")
    elif args.kind == "audit":
        path = brief_audit(out, cfg, int(args.target))
    elif args.kind == "review":
        path = brief_review(out, cfg, int(args.target), args.workdir)
    elif args.kind == "fix":
        path = brief_fix(out, cfg, int(args.target), args.workdir, args.run_tests)
    elif args.kind == "explain":
        path = brief_explain(out, cfg, int(args.target))
    else:
        path = brief_verify(out, cfg, int(args.target), second=args.second)
    print(path)
    return 0


def cmd_validate(args, out: Path) -> int:
    if args.planned:
        return _validate_planned(args, out)
    if args.simplify or args.opportunities:
        folder, checker = ("opportunities", check_opportunities) if args.opportunities else ("simplify", check_simplify)
        paths = [Path(p) for p in args.paths] or sorted((out / folder).glob("*.json"))
        bad = 0
        for path in paths:
            try:
                errors = checker(read_json(path))
            except (OSError, ValueError) as exc:
                errors = [f"cannot read JSON: {exc}"]
            bad += len(errors)
            print(("FAIL " if errors else "ok ") + str(path))
            for e in errors:
                print(f"  error: {e}")
        return 1 if bad else 0
    if args.verdicts or args.fixes or args.reviews or args.explanations:
        cfg = load_config(out)
        src = bundle_paths(out, cfg["name"])["source"]
        found = read_json(src).get("findings", []) if src.exists() else None
        ids = {f["id"] for f in found} if found is not None else None
        files = inventory_files(out)
        ruled = {f["id"] for f in found or [] if f.get("status") == "rejected"}
        cats = {f["id"]: f.get("category", "") for f in found or []}
        checkers = {"fixes": check_fix, "reviews": check_review,
                    "verdicts": lambda rec, ids: check_verdict(rec, ids, files, cats),
                    "explanations": lambda rec, ids: check_explain(rec, ids, files, ruled)}
        folder = "fixes" if args.fixes else "reviews" if args.reviews else "explanations" if args.explanations else "verdicts"
        checker = checkers[folder]
        bad = 0
        for path in sorted((out / folder).glob("*.json")):
            rec, err = _read_record(path)
            errors = [err] if err else checker(rec, ids)
            bad += len(errors)
            print(("FAIL " if errors else "ok ") + str(path))
            for e in errors:
                print(f"  error: {e}")
        return 1 if bad else 0
    paths = [Path(p) for p in args.paths] or sorted((out / "fragments").glob("*.json"))
    if not paths:
        print("no fragments to validate")
        return 0
    errors, report = validate_paths(out, paths)
    print("\n".join(report))
    print(f"{len(paths)} fragment(s), {errors} error(s)", file=sys.stderr)
    return 1 if errors else 0


def _validate_planned(args, out: Path) -> int:
    """Planned fragments: the schema on their own, then against the model and mission when there is one."""
    cfg = load_config(out)
    paths = [Path(p) for p in args.paths] or planning.plan_paths(out)
    src = bundle_paths(out, cfg["name"])["source"]
    model = _load(out, cfg) if src.exists() else None
    bad = 0
    for path in paths:
        doc, errors = planning.read_plan(path)
        if doc is not None and model is not None:
            errors = planning.model_errors(doc, model, model.get("mission"), planning.proposed_mission(out))
        bad += len(errors)
        print(("FAIL " if errors else "ok ") + str(path))
        for e in errors:
            print(f"  error: {e}")
    if not paths:
        print(f"no planned fragments in {planning.PLANNED_DIR}/")
    return 1 if bad else 0


def _save(out: Path, cfg: dict[str, Any], model: dict[str, Any]) -> Path:
    path = bundle_paths(out, cfg["name"])["source"]
    write_json(path, model)
    return path


def _load(out: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    path = bundle_paths(out, cfg["name"])["source"]
    if not path.exists():
        raise StatemapError("no model: run `statemap build` first")
    model = read_json(path)
    mission.attach(model, out)
    simplify.attach(model, out)
    opportunities.attach(model, out)
    return model


def cmd_build(args, out: Path) -> int:
    cfg = load_config(out)
    model = build(out, cfg)
    mission.attach(model, out)
    simplify.attach(model, out)
    opportunities.attach(model, out)
    plans = planning.refresh(model, out)  # planned fragments: checked as an overlay, never merged into the model
    path = _save(out, cfg, model)
    layers = Counter(m["layer"] for m in model["machines"])
    print(f"built {path.name}: {len(model['machines'])} machines (" + ", ".join(f"{k} {v}" for k, v in sorted(layers.items()))
          + f"), {len(model['events'])} events, {len(model['problems'])} problem(s)")
    if plans:
        n = sum(len(r["design_findings"]) for r in plans["plans"]) + len(plans["combined"].get("design_findings", []))
        print(f"{len(plans['plans'])} plan(s) checked as an overlay: {n} design finding(s) (`statemap plan status`)")
    if getattr(args, "with_planned", False):
        over = planning.write_overlay(model, out, cfg["name"])
        print(f"overlay with every usable plan applied: {over}" if over else f"no usable plans in {planning.PLANNED_DIR}/")
    return 0


def cmd_analyse(args, out: Path) -> int:
    cfg = load_config(out)
    model = _load(out, cfg)
    only = set(args.only.split(",")) if args.only else None
    snap = delta.latest_snapshot(out)
    counts = analyse(model, only, baseline=snap.get("files") if snap else None, verify_min=cfg["verify_min"])
    rechecks = [f for f in model["findings"] if f.get("recheck")]
    if rechecks:
        print(f"{len(rechecks)} finding(s) sent back to verification because a machine they depend on changed:")
        for f in rechecks[:10]:
            print(f"  {f['id']} {f['check']}: {f['recheck']['reason']}")
    _save(out, cfg, model)
    for what in model.get("search_cut_short", []):
        warn(f"search cut short: {what}; a missing path here is unknown, not proven absent")
    sev = Counter(f["severity"] for f in model["findings"] if f["status"] in ("candidate", "confirmed", "uncertain"))
    print(f"{len(model['findings'])} findings (" + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + "); open by severity: "
          + ", ".join(f"{sev[s]} {s}" for s in SEVERITY_ORDER if sev[s]))
    join = model.get("exposure_join")
    if join is not None and not join.get("assessed"):
        print(join["message"] + " (this is not a clean result: no deployment finding can be made)")
    batches = verify_batches(model, verify_min=cfg["verify_min"])
    if batches:
        print(f"{len(batches)} verify batch(es): `statemap brief verify 1` .. `{len(batches)}`")
    skipped = unchecked_below(model, cfg["verify_min"])
    if skipped:
        print(f"{skipped} finding(s) less severe than {cfg['verify_min']} left unchecked (config verify_min; info checks all)")
    return 0


def _read_record(path: Path) -> tuple[Any, str | None]:
    """A verdict, fix or review record, or the reason it cannot be read. Never raises."""
    try:
        return read_json(path), None
    except (OSError, ValueError) as exc:
        return None, f"cannot read JSON: {exc}"


def _archive(path: Path) -> None:
    """Move an applied record into applied/ so a later run does not apply it again."""
    dest_dir = path.parent / "applied"
    try:
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / path.name
        n = 1
        while dest.exists():
            dest = dest_dir / f"{path.stem}.{n}{path.suffix}"
            n += 1
        path.rename(dest)
    except OSError as exc:
        # The model already holds the record, so this is not lost; it may be offered again next run.
        warn(f"{path.name}: applied but not moved to applied/ ({exc}); move it by hand")


def _save_then_archive(out: Path, cfg: dict[str, Any], model: dict[str, Any], done: list[Path]) -> None:
    """Save the model first, then move the records it now holds, so a crash between them loses nothing."""
    _save(out, cfg, model)
    for p in done:
        _archive(p)


# Which statuses lock a verdict, take a fix or take a review, and which moves are legal, is the
# lifecycle table in checks.py. A fix review applies only while the fix loop is open; never to a
# resolved finding, which a rejection would reopen.


def _finding_files(f: dict[str, Any]) -> set[str]:
    mech = [e for s in ((f.get("verdict_mechanism") or {}).get("steps") or []) for e in s.get("evidence") or []]
    return {e["file"] for e in (f.get("evidence") or []) + (f.get("verdict_evidence") or []) + mech if e.get("file")}


def _keep_mechanism(f: dict[str, Any], vs: list[dict[str, Any]], hashes: dict[str, str]) -> None:
    """How the problem comes about, as the first verifier who wrote one read it from the code. A ruled-out finding
    keeps none; a finding whose verifiers wrote none keeps one an explainer added earlier, unless the lines it was
    read from have changed since."""
    got = next(((v["mechanism"], v.get("verifier", "")) for v in vs if v.get("mechanism") and v["verdict"] != "rejected"), None)
    had = f.get("verdict_mechanism") or {}
    if f.get("status") == "rejected":
        f.pop("verdict_mechanism", None)
    elif got:
        f["verdict_mechanism"] = dict(got[0], source="verified", by=got[1])
    elif had.get("source") != "explained" or _mechanism_stale(f, hashes):
        f.pop("verdict_mechanism", None)


def _mechanism_stale(f: dict[str, Any], hashes: dict[str, str]) -> bool:
    """Whether a file the mechanism was read from has changed since (or was never recorded when it was read)."""
    then = f.get("verdict_hashes") or {}
    mech = [e["file"] for s in ((f.get("verdict_mechanism") or {}).get("steps") or []) for e in s.get("evidence") or []
            if e.get("file")]
    return any(then.get(p) != hashes.get(p) for p in mech)


def _mech_steps_outside(f: dict[str, Any], model: dict[str, Any], mech: dict[str, Any] | None) -> list[int]:
    """Step numbers in a written mechanism that the finding's path, as the report shows it, does not have."""
    if not mech or not mech.get("steps"):
        return []
    from . import plain
    n = len(plain.walk_for_finding(f, model, plain.plain_finding(f, model)["what"]))
    return sorted({s["step"] for s in mech["steps"] if not 1 <= s["step"] <= n})


GAP_TEXT_SIMILAR = 0.3  # share of words in common (stopwords left out) for two gaps on the same lines to be one defect
GAP_STOPWORDS = frozenset("""the and that this with from for are was not but its into when then than also only any
    does did has have had can may will would should could which what where who whom there their them they been being
    one two each both every all some such more most other same just here these those about after before because
    while still even over under again further once their his her you your""".split())


def _gap_words(g: dict[str, Any]) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]{4,}", str(g.get("summary", "")).lower()) if w not in GAP_STOPWORDS}


def _gap_ranges(g: dict[str, Any]) -> list[tuple[str, int, int]]:
    out = []
    for e in g.get("evidence") or []:
        try:
            line = int(e["line"])
            out.append((e["file"], line, int(e.get("end_line") or line)))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _same_gap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two verifiers describing one defect: lines of the same file overlap and the texts share their content words.

    Neither alone is enough: two defects can sit in one function, and two misses in one file can be worded from a
    template. A gap someone dismissed only absorbs a report anchored at the very same first line, so a new defect
    that happens to read alike is never lost to an old dismissal. Verifiers name the same defect with different
    checks, so the check is not compared.
    """
    ra, rb = _gap_ranges(a), _gap_ranges(b)
    if not ra or not rb:
        return False
    wa, wb = _gap_words(a), _gap_words(b)
    if not wa or not wb or len(wa & wb) / len(wa | wb) < GAP_TEXT_SIMILAR:
        return False
    if a.get("status") == "dismissed" and ra[0][:2] != rb[0][:2]:
        return False
    return any(x[0] == y[0] and x[1] <= y[2] and y[1] <= x[2] for x in ra for y in rb)


def _add_gaps(model: dict[str, Any], v: dict[str, Any]) -> int:
    """Keep what a verifier says the model missed, once per defect.

    A report that matches a gap already kept (the same code and a similar text) is folded into it: the gap keeps one
    entry, with every reporter and every finding that surfaced it listed.
    """
    gaps = model.setdefault("gaps", [])
    added = 0
    who = v.get("verifier", "?")
    for m in v.get("missed", []):
        if not m.get("evidence"):
            continue  # nothing to anchor a gap to
        dup = next((g for g in gaps if _same_gap(g, m)), None)
        if dup is not None:
            if who != dup.get("reported_by") and who not in dup.setdefault("also_reported_by", []):
                dup["also_reported_by"].append(who)
            if v["finding"] != dup.get("while_verifying") and v["finding"] not in dup.setdefault("also_while_verifying", []):
                dup["also_while_verifying"].append(v["finding"])
            # The most severe report wins; the anchor (first evidence) stays, so the gap keeps its id and its match.
            if sev_rank(m.get("severity", "info")) < sev_rank(dup.get("severity", "info")):
                dup["severity"] = m["severity"]
            # Other reporters' lines are kept beside the anchor, not in it: widening the anchor would let later
            # reports match it too easily.
            known = {(e["file"], e["line"], e.get("end_line")) for e in dup["evidence"] + dup.get("also_evidence", [])}
            extra = [e for e in m["evidence"] if (e["file"], e["line"], e.get("end_line")) not in known]
            if extra:
                dup.setdefault("also_evidence", []).extend(extra)
            continue
        key = (m.get("check", ""), m["evidence"][0]["file"], m["evidence"][0]["line"])
        gaps.append(dict(m, id="G-" + fingerprint("gap", *map(str, key))[2:], status="open",
                         reported_by=who, while_verifying=v["finding"]))
        added += 1
    return added


def cmd_verdicts(args, out: Path) -> int:
    """Apply new verdict files, then move them to verdicts/applied/.

    Each finding keeps its verdict records keyed by file stem (F-x, F-x.2), so a second
    opinion that arrives on a later run is still weighed with the first. Where the rulings
    disagree the finding becomes uncertain. A verdict never overrides fixed, reopened or
    resolved: those follow the fix loop. Records carry the hashes of the files they judged,
    so `analyse` can drop them when the code changes.
    """
    cfg = load_config(out)
    model = _load(out, cfg)
    hashes = model.get("file_hashes", {})
    index = {f["id"]: f for f in model.get("findings", [])}
    done: list[Path] = []
    new: dict[str, dict[str, dict[str, Any]]] = {}
    refused = skipped = gaps_added = 0
    files = inventory_files(out)
    vdir = out / "verdicts"
    for path in sorted(vdir.glob("*.json")) if vdir.exists() else []:
        v, err = _read_record(path)
        if err:
            warn(f"{path.name}: unreadable ({err})")
            refused += 1
            continue
        errors = check_verdict(v, set(index), files, {fid: f.get("category", "") for fid, f in index.items()})
        if errors:
            warn(f"{path.name}: {errors[0]}")
            refused += 1
            continue
        if lifecycle_row(index[v["finding"]].get("status"))["locked"]:
            warn(f"{path.name}: {v['finding']} is {index[v['finding']]['status']}; verdict not applied")
            skipped += 1
            done.append(path)
            continue
        outside = _mech_steps_outside(index[v["finding"]], model, v.get("mechanism"))
        if outside:  # the ruling stands; steps the report's path does not have are dropped, and said so
            warn(f"{path.name}: mechanism step(s) {', '.join(map(str, outside))} are not on the finding's path; left out")
            v["mechanism"]["steps"] = [s for s in v["mechanism"]["steps"] if s["step"] not in outside]
        new.setdefault(v["finding"], {})[path.stem] = v
        gaps_added += _add_gaps(model, v)
        done.append(path)
    disagreements = 0
    for fid, fresh in new.items():
        f = index[fid]
        records = dict(f.get("verdict_records") or {})
        records.update(fresh)
        f["verdict_records"] = records
        vs = [records[k] for k in sorted(records)]
        rulings = {v["verdict"] for v in vs}
        ruling = "uncertain" if len(rulings) > 1 else vs[0]["verdict"]
        capped = ruling == "confirmed" and f.get("max_status") == "uncertain"  # a check that said it can only be uncertain
        if capped:
            ruling = "uncertain"
        try:
            check_move(f, ruling)
        except StatemapError as exc:
            warn(f"verdict for {fid} not applied: {exc}")
            refused += 1
            continue
        if len(rulings) > 1:
            disagreements += 1
            move(f, "uncertain")
            f["verdict_reason"] = "Verifiers disagree. " + " / ".join(
                f"{v.get('verifier', 'verifier')}: {v['verdict']}: {v['reason']}" for v in vs)
        else:
            move(f, ruling)
            f["verdict_reason"] = " / ".join(v["reason"] for v in vs)
            if capped:
                f["verdict_reason"] += " (Held at uncertain: the check could not rate this finding higher, so a person settles it.)"
        f["verifier"] = ", ".join(v.get("verifier", "?") for v in vs)
        for key, src in (("verdict_plain", "plain"), ("verdict_impact", "impact")):  # the verifiers' own plain words, for the report
            f.pop(key, None)
            said = [v[src] for v in vs if v.get(src) and len(rulings) == 1]
            if said:
                f[key] = " ".join(dict.fromkeys(said))
        notes = [n for v in vs for n in v.get("label_notes", [])]  # a label that does not match the code: noted, never rejected
        f.pop("verdict_label_notes", None)
        if notes:
            f["verdict_label_notes"] = notes
        terms: dict[str, dict[str, Any]] = {}  # the checkers' notes on the code's own words: one entry per word, the first checker's wording
        for v in vs:
            for t in v.get("terms", []):
                terms.setdefault(term_key(t["term"]), {k: t[k].strip() for k in ("term", "meaning", "here")})
        f.pop("verdict_terms", None)
        if terms:
            f["verdict_terms"] = list(terms.values())
        _keep_mechanism(f, vs, hashes)
        evs = [e for v in vs for e in v.get("evidence", [])]
        if evs:
            f["verdict_evidence"] = evs
        sevs = [v["severity"] for v in vs if v.get("severity") and v["verdict"] == "confirmed"]
        f.pop("verdict_severity", None)
        if sevs:
            f.setdefault("found_severity", f["severity"])  # what the check said, so a lowered severity cannot skip the second opinion
            f["verdict_severity"] = min(sevs, key=sev_rank)
            f["severity"] = f["verdict_severity"]
        f["verdict_hashes"] = {p: hashes[p] for p in sorted(_finding_files(f)) if p in hashes}
    match_gaps(model, cfg["verify_min"])
    _save_then_archive(out, cfg, model, done)
    print(f"applied verdicts to {len(new)} finding(s), {disagreements} disagreement(s) marked uncertain, "
          f"{skipped} skipped (finding in the fix loop), refused {refused}")
    open_gaps = [g for g in model.get("gaps", []) if g["status"] == "open"]
    if gaps_added or open_gaps:
        print(f"{gaps_added} new gap(s) reported by verifiers; {len(open_gaps)} open: `statemap plan` lists the audit batches that re-read them")
    return 1 if refused else 0


def cmd_explanations(args, out: Path) -> int:
    """Apply new explain records (how a finding comes about, read from the code), then move them to
    explanations/applied/. The finding's ruling does not change; a verifier's own mechanism is never replaced."""
    cfg = load_config(out)
    model = _load(out, cfg)
    hashes = model.get("file_hashes", {})
    index = {f["id"]: f for f in model.get("findings", [])}
    ruled = {fid for fid, f in index.items() if f.get("status") not in EXPLAINABLE}
    files = inventory_files(out)
    done: list[Path] = []
    applied = refused = skipped = 0
    edir = out / "explanations"
    for path in sorted(edir.glob("*.json")) if edir.exists() else []:
        rec, err = _read_record(path)
        errors = [err] if err else check_explain(rec, set(index), files, ruled)
        if not errors:
            outside = _mech_steps_outside(index[rec["finding"]], model, rec["mechanism"])
            if outside:
                errors = [f"mechanism step(s) {', '.join(map(str, outside))} are not on the finding's path"]
        if errors:
            warn(f"{path.name}: {errors[0]}")
            refused += 1
            continue
        f = index[rec["finding"]]
        if (f.get("verdict_mechanism") or {}).get("source") == "verified":
            skipped += 1  # the verifier's own account stays
            done.append(path)
            continue
        f["verdict_mechanism"] = dict(rec["mechanism"], source="explained", by=rec.get("explainer", ""))
        # Its lines join the ones the ruling rests on, so a change to them sends the finding back for checking.
        f["verdict_hashes"] = {**(f.get("verdict_hashes") or {}),
                               **{p: hashes[p] for p in sorted(_finding_files(f)) if p in hashes}}
        applied += 1
        done.append(path)
    _save_then_archive(out, cfg, model, done)
    print(f"applied {applied} explanation(s), {skipped} skipped (a verifier already explained it), refused {refused}")
    return 1 if refused else 0


def cmd_fixes(args, out: Path) -> int:
    """Apply new fix records, then move them to fixes/applied/. A fixed finding stays open until a re-run shows it gone."""
    cfg = load_config(out)
    model = _load(out, cfg)
    index = {f["id"]: f for f in model.get("findings", [])}
    done: list[Path] = []
    applied = refused = 0
    fdir = out / "fixes"
    here = {p.name for p in fdir.glob("*.json")} if fdir.exists() else set()
    # Only records still waiting in fixes/ matter: one that was archived cannot be applied again.
    applied_records = {k for k in model.get("applied_fix_records", []) if k.rsplit(":", 1)[0] in here}
    for path in sorted(fdir.glob("*.json")) if fdir.exists() else []:
        rec, err = _read_record(path)
        if err:
            warn(f"{path.name}: unreadable ({err})")
            refused += 1
            continue
        st = path.stat()  # the same file left in place has the same stamp; a new file of the same name does not
        key = f"{path.name}:{fingerprint(json.dumps(rec, sort_keys=True), str(st.st_mtime_ns), str(st.st_size))}"
        if key in applied_records:
            # Applied on an earlier run whose move into applied/ failed: never apply it twice.
            done.append(path)
            continue
        errors = check_fix(rec, set(index))
        if errors:
            warn(f"{path.name}: {errors[0]}")
            refused += 1
            continue
        f = index[rec["finding"]]
        try:
            check_move(f, "fixed")  # a fix record, even a partial one, needs a finding the fix loop is open on
        except StatemapError as exc:
            warn(f"{path.name}: {exc}; fix record not applied")
            refused += 1
            continue
        f["fix"] = dict(rec, review="pending") if rec["status"] in ("fixed", "partial") else rec
        f["fix_rounds"] = f.get("fix_rounds", 0) + 1
        if rec["status"] == "fixed":
            move(f, "fixed")
        elif rec["status"] == "needs_decision":
            move(f, "needs_decision")  # the fixer says a person must decide: show it as stuck, do not re-brief it
        applied_records.add(key)
        applied += 1
        done.append(path)
    model["applied_fix_records"] = sorted(applied_records)
    _save_then_archive(out, cfg, model, done)
    print(f"applied {applied} fix record(s), refused {refused}. Next: the adversarial fix review "
          "(`statemap plan`), then re-run inventory, extraction of changed files, build and analyse.")
    return 1 if refused else 0


def cmd_reviews(args, out: Path) -> int:
    """Apply fix reviews. A rejected fix sends its finding back to confirmed, with the reviewer's reasons for the next fixer."""
    cfg = load_config(out)
    model = _load(out, cfg)
    index = {f["id"]: f for f in model.get("findings", [])}
    done: list[Path] = []
    accepted = rejected = refused = capped = 0
    rdir = out / "reviews"
    for path in sorted(rdir.glob("*.json")) if rdir.exists() else []:
        rec, err = _read_record(path)
        if err:
            warn(f"{path.name}: unreadable ({err})")
            refused += 1
            continue
        errors = check_review(rec, set(index))
        if not errors:  # only a valid record's fields are read
            f = index[rec["finding"]]
            if not f.get("fix"):
                errors = [f"{rec['finding']} has no fix record to review"]
            elif f["fix"].get("review") != "pending" or not lifecycle_row(f.get("status"))["reviewable"]:
                errors = [f"{rec['finding']} is {f.get('status', 'candidate')} and its fix is not waiting for review; "
                          "review not applied"]
        if errors:
            warn(f"{path.name}: {errors[0]}")
            refused += 1
            continue
        f["fix"]["review"] = rec
        if rec["verdict"] == "rejected":
            f["fix_rejections"] = f.get("fix_rejections", 0) + 1
            if f["fix_rejections"] >= FIX_ROUND_CAP + f.get("fix_rounds_extra", 0):
                move(f, "needs_decision")  # the cap: no fourth round unless a person asks (`statemap retry`)
                capped += 1
            else:
                move(f, "confirmed")  # back to the fixers; brief fix shows them this review
            rejected += 1
        else:
            accepted += 1
        done.append(path)
    _save_then_archive(out, cfg, model, done)
    print(f"fix reviews: {accepted} accepted, {rejected} rejected ({rejected - capped} back to fix), refused {refused}")
    if capped:
        print(f"{capped} finding(s) rejected {FIX_ROUND_CAP} times now need a decision from a person: see `statemap plan`. "
              "`statemap retry <id>` allows one more round.")
    return 1 if refused else 0


def cmd_retry(args, out: Path) -> int:
    """A person lifts the fix-round cap for one finding: it goes back to confirmed with one more round allowed."""
    cfg = load_config(out)
    model = _load(out, cfg)
    f = next((x for x in model.get("findings", []) if x["id"] == args.id), None) if args.id else None
    if f is None:
        raise StatemapError("retry needs the id of a finding that needs a decision (`statemap plan` lists them)")
    if f.get("status") != "needs_decision":
        raise StatemapError(f"{f['id']} is {f.get('status', 'candidate')}; only a finding that needs a decision can be retried")
    move(f, "confirmed")
    f["fix_rounds_extra"] = f.get("fix_rounds_extra", 0) + 1
    _save(out, cfg, model)
    print(f"{f['id']} is confirmed again with one more fix round allowed")
    return 0


def cmd_gap(args, out: Path) -> int:
    """List gaps, or dismiss one with a reason (and reopen it), so a false report can be closed."""
    cfg = load_config(out)
    model = _load(out, cfg)
    gaps = model.get("gaps", [])
    if args.action == "list":
        for g in gaps:
            e = g["evidence"][0]
            why = f" ({g['dismissed_reason']})" if g.get("dismissed_reason") else ""
            print(f"{g['id']}  {g['status']:<9} {e['file']}:{e['line']}  {g['summary']}{why}")
        if not gaps:
            print("no gaps reported")
        return 0
    if not args.id:
        raise StatemapError(f"gap {args.action} needs a gap id (`statemap gap list`)")
    g = next((x for x in gaps if x["id"] == args.id), None)
    if g is None:
        raise StatemapError(f"no gap {args.id}; `statemap gap list` shows them")
    if args.action == "dismiss":
        reason = (args.reason or "").strip()
        if not reason:
            raise StatemapError("dismissing a gap needs --reason: say why it is not a real miss")
        check_gap_move(g, "dismissed")
        g.update(status="dismissed", dismissed_reason=reason[:500], dismissed_at=now_iso())
        g.pop("covered_by", None)
    else:
        if g["status"] != "dismissed":
            raise StatemapError(f"gap {g['id']} is {g['status']}, not dismissed: only a dismissed gap can be reopened")
        g.pop("dismissed_reason", None)
        g.pop("dismissed_at", None)
        g["status"] = "open"
    match_gaps(model, cfg["verify_min"])
    _save(out, cfg, model)
    print(f"{g['id']} is {g['status']}")
    return 0


def cmd_tasks(args, out: Path) -> int:
    """Write <name>.tasks.md: the confirmed and uncertain findings as an action list."""
    cfg = load_config(out)
    model = _load(out, cfg)
    rows = [f for f in model.get("findings", []) if f.get("status") in statuses("real") + ("uncertain", "fixed")]
    rows.sort(key=lambda f: (f["status"] not in ("needs_decision", "reopened"), sev_rank(f["severity"]), f["id"]))
    paths = bundle_paths(out, cfg["name"])
    lines = [
        "---", f"bundle: {cfg['name']}", "bundle_role: tasks", "---", "",
        f"<!-- Generated by statemap from {paths['source'].name}. Do not hand-edit: run `statemap tasks`. -->", "",
        f"# {cfg['name']}: actions from the state machine review", "",
    ]
    snap_diff = delta.current_diff(out)
    if snap_diff is not None:
        lines += ["## Since the last scan", ""]
        lines += [f"- {x.strip()}" if not x.startswith("  ") else f"  {x.strip()}" for x in delta.text_report(snap_diff, limit=8)]
        lines.append("")
    if model.get("scope"):
        sc = model["scope"]
        lines += [f"> Scoped review: only files changed since `{sc['since']}` were re-read. Findings outside them are carried "
                  "from earlier scans, not freshly checked.", ""]
    if not rows:
        lines.append("No confirmed or uncertain findings.")
    for f in rows:
        evs = f.get("verdict_evidence") or f.get("evidence") or []
        where = ", ".join(f"{e['file']}:{e['line']}" for e in evs[:3]) or "no evidence line"
        box = "x" if f["status"] == "fixed" else " "
        lines.append(f"- [{box}] **{f['severity']} · {f['check']}** ({f['status']}, {f['id']}): {f['message']}")
        if f["status"] == "needs_decision":
            lines.append(f"  - **Needs a decision from a person:** the fix was rejected {f.get('fix_rejections', 0)} times "
                         f"(the cap is {FIX_ROUND_CAP}), so no further fix is briefed. `statemap retry {f['id']}` allows one more round.")
        lines.append(f"  - Where: {where}")
        if f.get("suggestion"):
            lines.append(f"  - Fix: {f['suggestion']}")
        if f.get("verdict_reason"):
            lines.append(f"  - Verifier: {f['verdict_reason']}")
        if f.get("fix"):
            lines.append(f"  - Fix record: {f['fix']['status']}: {f['fix']['summary']}")
            rv = f["fix"].get("review")
            if rv == "pending":
                lines.append("  - Fix review: pending")
            elif isinstance(rv, dict):
                lines.append(f"  - Fix review: {rv['verdict']}: {rv['reason']}")
                for fr in rv.get("fragility", []):
                    lines.append(f"    - Fragility ({fr['kind']}{', blocking' if fr['blocking'] else ''}): {fr['detail']}")
            if f["fix"].get("decision_needed"):
                lines.append(f"  - Decision needed: {f['fix']['decision_needed']}")
            if f["fix"].get("follow_up"):
                lines.append(f"  - Follow-up: {f['fix']['follow_up']}")
    rows_m = model.get("mission_status", [])
    if rows_m:
        mark = {"met": "x", "held": "x"}
        lines += ["", "## Mission: is each capability there and working?", "",
                  "Checked over the model's paths. A met capability has a path with the privilege it should need and its "
                  "evidence of done; that is not proof the code is right.", ""]
        for r in rows_m:
            tag = r.get("priority") or r.get("severity", "")
            lines.append(f"- [{mark.get(r['status'], ' ')}] **{r['status']} · {r['kind']} {r['id']}** ({tag}): {r['text']}")
            lines += [f"  - {why}" for why in r["reasons"]]
            if r.get("findings_on_path"):
                lines.append(f"  - Open findings on its path: {', '.join(r['findings_on_path'])}")
    open_gaps = [g for g in model.get("gaps", []) if g["status"] == "open"]
    if open_gaps:
        lines += ["", "## Reported as missed by verifiers", "",
                  "No check has caught these yet. The audit stage re-reads their files; until then, treat each as unverified.", ""]
        for g in sorted(open_gaps, key=lambda g: (sev_rank(g.get("severity", "info")), g["id"])):
            e = g["evidence"][0]
            lines.append(f"- [ ] **{g.get('severity', '?')}{' · ' + g['check'] if g.get('check') else ''}** ({g['id']}): "
                         f"{g['summary']} ({e['file']}:{e['line']}; seen while verifying {g['while_verifying']})")
    planned = model.get("plans") or {}
    n_design = sum(len(r["design_findings"]) for r in planned.get("plans", []))
    if planned.get("plans"):
        lines += ["", f"_{len(planned['plans'])} planned feature(s) with {n_design} design finding(s) are designs, not "
                  "defects in the code, so they are not listed here: see the report's Planned section and "
                  "`statemap plan status`._"]
    ideas = [o for o in model.get("opportunities", [])
             if o["id"] not in {p["id"] for p in model.get("opportunities_promoted", [])}]
    if ideas:
        lines += ["", f"_{len(ideas)} opportunit{'y' if len(ideas) == 1 else 'ies'} from the diverge lane are ideas, not "
                  "fixes, so they are not listed here: see the report's Opportunities section. A person promotes one "
                  "with `statemap opportunity promote <id>` to make it work._"]
    path = paths["tasks"]
    write_text(path, "\n".join(lines) + "\n")
    print(path)
    return 0


def cmd_plan(args, out: Path) -> int:
    cfg = load_config(out)
    if getattr(args, "action", None):
        return _plan_action(args, out, cfg)
    lines = dispatch_plan(out, cfg)
    src = bundle_paths(out, cfg["name"])["source"]
    lines += planning.dispatch_lines(out, cfg, _load(out, cfg) if src.exists() else None)
    if (out / "inventory.json").exists():
        inv = read_json(out / "inventory.json")
        if any(f.get("deploy_kind") for f in inv.get("files", [])) or cfg.get("deploy") == "off":
            model = read_json(src) if src.exists() else {}
            lines.append(deploy.deploy_coverage(model.get("exposure_join"), inv)["line"]
                         + ("  (deploy is off in the config)" if cfg.get("deploy") == "off" else "")
                         + "  (`statemap deploy list` says which exposure reaches which route)")
    print("\n".join(lines) if lines else "nothing left to dispatch; run `statemap status`")
    print("model tiers: " + ", ".join(f"{k}={v}" for k, v in cfg["models"].items()), file=sys.stderr)
    return 0


def _plan_action(args, out: Path, cfg: dict[str, Any]) -> int:
    """Feature planning: feature, workback, status, accept. Drafts are proposals until a person accepts them."""
    tier = cfg["models"].get("plan", "strong")
    act = args.action
    if act == "feature":
        if not args.id or not args.text:
            raise StatemapError('plan feature needs an id and the capability in words: statemap plan feature <id> "<text>"')
        path = planning.add_feature(out, args.id, args.text, args.priority or "must", args.actor)
        print(f"proposed capability {args.id} in {path.name}: show it to the person, then `statemap mission accept`")
        print(planning.brief_feature(out, cfg, args.id, args.text))
        print(f"run the brief on the {tier} tier; then `statemap plan status`, and `statemap plan accept {args.id}` "
              "after the person's yes", file=sys.stderr)
        return 0
    model = _load(out, cfg)
    if act == "workback":
        targets = planning.workback_targets(model)
        if args.id:
            targets = [t for t in targets if t["capability"] == args.id]
            if not targets:
                raise StatemapError(f"{args.id!r} is not a missing or partial capability (`statemap mission status`)")
        if not targets:
            print("no missing or partial capability with an accepted mission and bindings: nothing to work back from")
            return 0
        for t in targets:
            print(f"{t['capability']} ({t['priority']}, {t['status']}):")
            for line in planning._anchor_lines(t):
                print(f"  {line}")
            print(f"  brief: {planning.brief_workback(out, cfg, t)}")
        print(f"run each brief on the {tier} tier; then `statemap plan status`", file=sys.stderr)
        return 0
    if act == "accept":
        if not args.id:
            raise StatemapError("plan accept needs the plan id (`statemap plan status` lists them)")
        doc = planning.accept(out, model, args.id)
        print(f"accepted plan {doc['id']}: {max(doc['milestones'].values(), default=1)} milestone(s), numbering frozen")
    res = planning.refresh(model, out)
    _save(out, cfg, model)
    print(planning.status_json(res) if args.json else "\n".join(planning.status_lines(res)))
    return 0


def cmd_render(args, out: Path) -> int:
    cfg = load_config(out)
    model = _load(out, cfg)
    if model.get("mission"):
        mission.trace(model)  # the accepted mission may be newer than the last analyse
    path = render(model, out, args.link_template or cfg["link_template"])
    print(path)
    return 0


def cmd_finish(args, out: Path) -> int:
    """Run every closing step, then exit non-zero if any of them did (a refused record, say)."""
    steps = [cmd_build, cmd_analyse]
    steps += [fn for fn, d in ((cmd_verdicts, "verdicts"), (cmd_explanations, "explanations"), (cmd_fixes, "fixes"),
                               (cmd_reviews, "reviews")) if (out / d).exists()]
    steps += [cmd_snapshot, cmd_tasks, cmd_render]
    codes = [fn(args, out) for fn in steps]
    failed = [fn.__name__[4:] for fn, c in zip(steps, codes) if c]
    if failed:
        warn("finish: these steps reported problems: " + ", ".join(failed))
    return 1 if failed else 0


def cmd_snapshot(args, out: Path) -> int:
    """Save this scan's snapshot to history/ (finish does it; run it alone after a hand-run analyse)."""
    cfg = load_config(out)
    model = _load(out, cfg)
    if model.get("mission"):
        mission.trace(model)
    print(delta.save_snapshot(model, out, cfg))
    return 0


def cmd_diff(args, out: Path) -> int:
    """What changed since the last scan (or since --against a named snapshot)."""
    d = delta.current_diff(out, args.against)
    print("\n".join(delta.text_report(d, limit=10 ** 6)))
    return 0


def cmd_status(args, out: Path) -> int:
    cfg = load_config(out)
    print(f"repo {cfg['repo']} · bundle {cfg['name']} · out {out}")
    inv_path = out / "inventory.json"
    if not inv_path.exists():
        print("next: statemap inventory")
        return 0
    inv = read_json(inv_path)
    files = extractable(inv)
    states = Counter(fragment_state(out, f) for f in files)
    print(f"files to model: {len(files)} · fragments done {states['done']}, stale {states['stale']}, missing {states['missing']}")
    src = bundle_paths(out, cfg["name"])["source"]
    if src.exists():
        model = read_json(src)
        st = Counter(f.get("status", "candidate") for f in model.get("findings", []))
        print(f"model: {len(model['machines'])} machines · findings: " + (", ".join(f"{v} {k}" for k, v in sorted(st.items())) or "none"))
        print(f"verify batches left: {len(verify_batches(model, verify_min=cfg['verify_min']))}")
        gaps = Counter(g["status"] for g in model.get("gaps", []))
        if gaps:
            print("gaps reported by verifiers: " + ", ".join(f"{v} {k}" for k, v in sorted(gaps.items())))
        print(deploy.deploy_coverage(model.get("exposure_join"), inv)["line"])
        dfind = Counter(f.get("status", "candidate") for f in model.get("findings", []) if f.get("category") == "deployment")
        if dfind:
            print("deployment findings: " + ", ".join(f"{v} {k}" for k, v in sorted(dfind.items())))
    if not src.exists() and any(f.get("deploy_kind") for f in files):
        print(deploy.deploy_coverage(None, inv)["line"])
    sc = inv.get("scope")
    if sc:
        print(f"scoped review: files changed since {sc['since']} ({sc['commit']}) only, {len(sc['files'])} file(s) plus untracked")
    todo = [f for f in files if fragment_state(out, f) != "done" and (not sc or f["path"] in set(sc["files"]))]
    if todo and (states["done"] or delta.list_snapshots(out)):
        print(f"a re-run will re-extract {len(todo)} of {len(files)} files (~{sum(f['tokens'] for f in todo)} tokens) "
              f"and reuse {len(files) - len(todo)}")
    snaps = delta.list_snapshots(out)
    print(f"scan history: {len(snaps)} snapshot(s)" + (f", latest {snaps[-1].stem}; `statemap diff` shows what changed" if snaps else ""))
    if states["missing"] or states["stale"]:
        print("next: statemap shard, then extraction briefs")
    elif not src.exists():
        print("next: statemap build")
    return 0


def _mission_check(out: Path, model: dict[str, Any] | None) -> list[str]:
    """Validate whichever mission files exist; proposed bindings must name ids in the model."""
    from .validate import check_expectations, check_mission, experience_items
    report: list[str] = []
    order = model.get("privilege_order") if model else load_config(out).get("privilege_order")
    accepted = None
    for name in (mission.MISSION_PROPOSED, mission.MISSION_FILE):
        if (out / name).exists():
            doc, errors = mission.read_checked(out / name, lambda d: check_mission(d, order))
            report += [f"{name}: {e}" for e in errors]
            if not errors and model is not None:
                errors = [f"experience item {item['id']}: {ref} is not in the model (see `statemap machines`)"
                          for _sec, item in experience_items(doc) for ref in item.get("binds", [])
                          if not mission.ref_exists(model, ref)]
                report += [f"{name}: {e}" for e in errors]
            if name == mission.MISSION_FILE and not errors:
                accepted = doc
    for name in (mission.EXPECT_PROPOSED, mission.EXPECT_FILE):
        if not (out / name).exists():
            continue
        doc, errors = mission.read_checked(out / name, lambda d: check_expectations(d, accepted, order))
        if doc is None:
            report += [f"{name}: {e}" for e in errors]
            continue
        if not errors and model is not None and name == mission.EXPECT_PROPOSED:
            for e in doc["expectations"]:
                for ref in ([e["to"]] if e.get("to") else []) + e.get("from", []):
                    if not mission.ref_exists(model, ref):
                        errors.append(f"expectation {e['id']}: {ref} is not in the model (see `statemap machines`)")
        report += [f"{name}: {e}" for e in errors]
    return report


def cmd_mission(args, out: Path) -> int:
    """The mission stage: derive, check, accept, bind, accept-bindings, status."""
    cfg = load_config(out)
    act = args.action
    if act in ("derive", "bind"):
        print(brief_mission(out, cfg, act))
        print(f"run it on the {cfg['models'].get('mission', 'strong')} tier; then `statemap mission check`", file=sys.stderr)
        return 0
    src = bundle_paths(out, cfg["name"])["source"]
    model = _load(out, cfg) if src.exists() else None
    if act == "check":
        report = _mission_check(out, model)
        print("\n".join(report) if report else "mission files ok")
        return 1 if report else 0
    if act in ("accept", "accept-bindings"):
        src_name, dest_name = ((mission.MISSION_PROPOSED, mission.MISSION_FILE) if act == "accept"
                               else (mission.EXPECT_PROPOSED, mission.EXPECT_FILE))
        if not (out / src_name).exists():
            raise StatemapError(f"no {src_name} to accept")
        report = [r for r in _mission_check(out, model) if r.startswith(src_name)]
        if report:
            print("\n".join(report))
            raise StatemapError(f"{src_name} has errors: fix them before accepting")
        doc = read_json(out / src_name)
        doc["accepted"] = now_iso()
        if act == "accept" and (out / mission.EXPECT_FILE).exists():
            warn("the mission changed: bind again (`statemap mission bind`) so the expectations match it")
        write_json(out / dest_name, doc)
        print(f"accepted {dest_name}; run `statemap finish` (or analyse) to check the code against it")
        return 0
    # status
    if model is None or not model.get("mission"):
        print("no accepted mission: `statemap mission derive` (a subagent drafts it), or write mission.json")
        return 0
    rows = mission.trace(model)
    for r in rows:
        tag = r.get("priority") or r.get("severity", "")
        print(f"{r['status']:<9} {r['kind']:<10} {r['id']:<28} {tag:<8} {r['text']}")
        for why in r["reasons"]:
            print(f"{'':<20}- {why}")
        if r.get("findings_on_path"):
            print(f"{'':<20}- open findings on its path: {', '.join(r['findings_on_path'])}")
    return 0


def cmd_opportunity(args, out: Path) -> int:
    """The diverge lane's ideas: list them, or promote one to a candidate finding."""
    cfg = load_config(out)
    if args.action == "promote":
        if not args.id:
            raise StatemapError("opportunity promote needs an id (`statemap opportunity list` shows them)")
        kept = opportunities.promote(out, args.id, args.note or "")
        print(f"promoted {kept['id']}: {kept['title']}. Run `statemap analyse` to make it a candidate finding "
              "(source opportunity); it is verified and fixed like any other from there.")
        return 0
    src = bundle_paths(out, cfg["name"])["source"]
    model = _load(out, cfg) if src.exists() else {"file_hashes": {}, "repo": cfg["repo"]}
    if not src.exists():
        opportunities.attach(model, out)
    done = {o["id"] for o in model.get("opportunities_promoted", [])}
    opps = model.get("opportunities", [])
    if not opps:
        print("no opportunities yet: `statemap brief opportunities <component>` (optional; see `statemap plan`)")
        return 0
    for o in opps:
        tag = "promoted" if o["id"] in done else ("stale" if o.get("stale") else "idea")
        print(f"{o['id']:<16} {tag:<9} {o['component']:<14} {o['kind']:<16} effort {o['effort']:<6} risk {o['risk']:<6} "
              f"{o['title']}")
    return 0


def cmd_machines(args, out: Path) -> int:
    cfg = load_config(out)
    model = _load(out, cfg)
    for m in model["machines"]:
        print(f"{m['id']:<50} {m['layer']:<12} {m['kind']:<10} {len(m['states']):>3} states {len(m['transitions']):>3} transitions")
    return 0


def cmd_deploy(args, out: Path) -> int:
    """`deploy list`: what the deployment files publish, its derived scope, the handlers it reaches and the edge auth."""
    cfg = load_config(out)
    model = _load(out, cfg)
    print("\n".join(deploy_lines(model.get("exposure_join"))))
    return 0


def deploy_lines(join: dict[str, Any] | None) -> list[str]:
    """The `deploy list` text. A repo with nothing read says so; it never reads as a clean result."""
    if not join:
        return ["deployment not assessed: the model has no join (run `statemap build`)"]
    lines = [join["message"] or "deployment not assessed"]
    if not join.get("assessed"):
        return lines
    cov = join["coverage"]
    lines.append(f"files read: {', '.join(join['files_read'])}")
    unread = sorted(set(join["files_found"]) - set(join["files_read"]))
    if unread:
        lines.append(f"deployment files not read yet: {', '.join(unread)}")
    lines.append(f"coverage: {cov['matched']}/{cov['exposures']} exposures matched, {cov['unmatched_routes']} route(s) matched to no handler, "
                 f"{cov['ambiguous']} ambiguous, {cov['exposed_handlers']}/{cov['handlers']} handlers published by a file that was read"
                 + (f", {cov['fuzzy_handlers']} matched by event name only" if cov["fuzzy_handlers"] else ""))
    for r in join["exposures"]:
        env = r["env"] if r["env"] != "unknown" else "unlabelled"
        claim = "" if r["claim_agrees"] is None else (" claim agrees" if r["claim_agrees"] else f" CLAIM DISAGREES ({r['scope_claimed']})")
        where = f"{r['path']} " if r.get("path") else ""
        lines.append(f"{r['id']:<22} {r['kind']:<8} {where}[{env}, {r['resolution']}] scope {r['scope']}{claim}  ({r['file']})")
        lines.append(f"    scope because: {r['scope_basis']}")
        if r["edge_auth"]:
            a = r["edge_auth"]
            lines.append(f"    edge auth: {a['kind']}" + (f" `{a['name']}`" if a.get("name") else "") + f" on {a.get('applies_to') or 'its own path'}")
        for m in r["matches"]:
            how = f"{m['quality']}{' (by event name)' if m['fuzzy'] else ''}"
            edge = ", ".join(e["kind"] for e in m["edge_auth"]) or "none"
            lines.append(f"    -> {m['route']:<24} {how:<10} code auth {', '.join(m['code_auth']) or 'none'}; edge auth {edge}"
                         + (f"  [{m['why']}]" if m.get("why") else ""))
        if r["unresolved_reason"]:
            lines.append(f"    unresolved: {r['unresolved_reason']}")
    for s in join.get("settings", []):
        env = s["env"] if s["env"] != "unknown" else "unlabelled"
        read = f"read by the code at {s['reads'][0]['file']}:{s['reads'][0]['evidence'][0]['line']}" if s["reads"] else "the code is not shown to read it"
        lines.append(f"setting {s['key']:<18} {s['kind']:<14} {s['value_class']:<9} [{env}]  {read}  ({s['file']})")
    for sv in join.get("services", []):
        if sv["internal"]:
            lines.append(f"service {sv['name']:<18} internal: {sv['internal_reason']}  ({sv['file']})")
    if join["unreached"]:
        route = {x["key"]: x["route"] for x in join["handlers"]}
        lines.append("handlers that no deployment file read publishes (that is, not exposed by the files read; it is not a finding): "
                     + ", ".join(route.get(k, k) for k in join["unreached"]))
    return lines


def cmd_checks(args, out: Path) -> int:
    for check_id, cat, _fn in CHECKS:
        print(f"{check_id:<30} {cat}")
    print("details and examples: references/checks.md", file=sys.stderr)
    return 0


def cmd_eval(args, out: Path) -> int:
    """Score findings against an expected.json of planted defects."""
    cfg = load_config(out)
    model = _load(out, cfg)
    expected = read_json(Path(args.expected))
    findings = [f for f in model.get("findings", []) if f.get("status") != "rejected"]

    def matches(f: dict[str, Any], exp: dict[str, Any]) -> bool:
        """Loose on names, because live extractors choose their own machine and transition ids."""
        if f["check"] not in exp["check"].split("|"):
            return False
        mid = (f.get("machine") or "").lower()
        if exp.get("machine") and f.get("machine") != exp["machine"]:
            return False
        if exp.get("machine_contains") and not any(k.lower() in mid for k in exp["machine_contains"].split("|")):
            return False
        text = ((f.get("subject") or "") + " " + f.get("message", "")).lower()
        by_name = exp.get("subject_contains") and any(k.lower() in text for k in exp["subject_contains"].split("|"))
        # A live reader names its own exposures, so a deployment entry may instead point at the lines it is about:
        # `evidence_file` (part of a path) and `evidence_line`, which an evidence range of the finding must cover.
        by_lines = bool(exp.get("evidence_file")) and any(
            exp["evidence_file"] in (e.get("file") or "")
            and (exp.get("evidence_line") is None
                 or e.get("line", 0) <= exp["evidence_line"] <= (e.get("end_line") or e.get("line", 0)))
            for e in f.get("evidence") or [])
        # When an entry gives both selectors, both must match: the lines alone never stand in for the subject.
        if exp.get("subject_contains") and not by_name:
            return False
        if exp.get("evidence_file") and not by_lines:
            return False
        return True

    hit = 0
    used: set[str] = set()
    for exp in expected.get("must_find", []):
        found = [f for f in findings if matches(f, exp)]
        if found:
            hit += 1
            used.update(f["id"] for f in found)
            print(f"found   {exp['check']} {exp.get('machine', '')} {exp.get('subject_contains', '')}")
        else:
            print(f"MISSED  {exp['check']} {exp.get('machine', '')} {exp.get('subject_contains', '')}  ({exp.get('why', '')})")
    false_pos = 0
    for exp in expected.get("must_not_find", []):
        bad = [f for f in findings if matches(f, exp)]
        if bad:
            false_pos += 1
            print(f"FALSE+  {exp['check']} {exp.get('machine', '')} {exp.get('subject_contains', '')}  ({exp.get('why', '')})")
    total = len(expected.get("must_find", []))
    extra = [f for f in findings if f["id"] not in used]
    recall = hit / total if total else 1.0
    print(f"recall {hit}/{total} = {recall:.2f} · false positives on controls {false_pos} · other findings {len(extra)}")
    join_wrong = _score_join(model.get("exposure_join") or {}, expected)
    return 0 if recall >= args.min_recall and false_pos == 0 and join_wrong == 0 else 1


def _find_exposure(recs: list[dict[str, Any]], exp: dict[str, Any]) -> dict[str, Any] | None:
    """The join record an expected entry means. By `exposure` (its id) when a record has that id; otherwise by the
    selector a live extraction can meet, since a live reader chooses its own ids: `file` with any of `kind`, `path`,
    `service` and `port` (the listen port). A selector that picks no record, or more than one, gives None."""
    for r in recs:
        if r["id"] == exp.get("exposure"):
            return r
    if not exp.get("file"):
        return None
    found = [r for r in recs if r["file"] == exp["file"]
             and all(exp.get(k) is None or got == exp[k]
                     for k, got in (("kind", r["kind"]), ("path", r.get("path")), ("service", r.get("service")),
                                    ("port", (r.get("listen") or {}).get("port"))))]
    return found[0] if len(found) == 1 else None


def _score_join(join: dict[str, Any], expected: dict[str, Any]) -> int:
    """The join itself, scored apart from the checks: `reached` lists (exposure, route, quality) that must be matched,
    `not_reached` lists exposures that must match no handler. A join regression fails here even when no check fires.
    An entry names its exposure by id, or by a `file` selector (see `_find_exposure`) so a live extraction is scored too."""
    want, none = expected.get("reached", []), expected.get("not_reached", [])
    if not want and not none:
        return 0
    recs = join.get("exposures", [])
    made = left = 0
    for exp in want:
        rec = _find_exposure(recs, exp)
        quality = next((m["quality"] for m in rec["matches"] if m["route"] == exp["route"]), None) if rec else None
        if quality is not None and exp.get("quality", quality) == quality:
            made += 1
            continue
        print(f"NOT REACHED  {exp['exposure']} -> {exp['route']}" + (f" as {exp['quality']}" if exp.get("quality") else "")
              + (f"  (got {quality})" if quality else "") + (f"  ({exp['why']})" if exp.get("why") else ""))
    for exp in none:
        rec = _find_exposure(recs, exp)
        if rec is None:
            print(f"MISSING  exposure {exp['exposure']} is not in the join")
        elif rec["matches"]:
            print(f"REACHED  {exp['exposure']} matched {[m['route'] for m in rec['matches']]}"
                  + (f"  ({exp['why']})" if exp.get("why") else ""))
        else:
            left += 1
    print(f"join: {made}/{len(want)} expected matches made · {left}/{len(none)} exposures correctly left without a handler")
    return (len(want) - made) + (len(none) - left)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="statemap", description="Layered state machine review of a codebase.")
    p.add_argument("--out", help="output folder (default $STATEMAP_OUT or ./.statemap)")
    p.add_argument("--version", action="version", version=f"statemap {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="start a review of REPO")
    s.add_argument("repo")
    s.add_argument("--name", help="bundle name (default: the repo folder name)")
    s.add_argument("--force", action="store_true")
    s.add_argument("--documents", choices=["off", "include", "only"],
                   help="also model documents and process files (Markdown, BPMN, Mermaid...), or only them")
    s = sub.add_parser("inventory", help="stage 1: list, hash and index the repo's files")
    s.add_argument("--since", metavar="REF",
                   help="scoped review: re-extract only files changed since this git ref, plus untracked files")
    s = sub.add_parser("shard", help="stage 1: pack files needing extraction into shards")
    s.add_argument("--all", action="store_true", help="re-extract every file, not only new or changed ones")
    s = sub.add_parser("brief", help="write the brief a subagent follows for one shard, component or batch")
    s.add_argument("kind", choices=["extract", "audit", "lift", "security", "simplify", "opportunities", "verify", "fix",
                                    "review", "explain"])
    s.add_argument("target", help="shard id (S01), wave (W1: every shard in it), component name, or batch number")
    s.add_argument("--second", action="store_true", help="verify: brief for the independent second verifier")
    s.add_argument("--workdir", help="fix, review: the branch or worktree the fixes are in")
    s.add_argument("--run-tests", action="store_true",
                   help="fix: the user agreed the repo's own tests may run here (or it is a sandbox)")
    s = sub.add_parser("validate", help="check fragments (default all) or verdicts")
    s.add_argument("paths", nargs="*")
    s.add_argument("--verdicts", action="store_true")
    s.add_argument("--fixes", action="store_true")
    s.add_argument("--reviews", action="store_true")
    s.add_argument("--explanations", action="store_true", help="check explain records (all in explanations/)")
    s.add_argument("--simplify", action="store_true", help="check simplify records (default: all in simplify/)")
    s.add_argument("--opportunities", action="store_true",
                   help="check opportunities records (default: all in opportunities/)")
    s.add_argument("--planned", action="store_true", help="check planned fragments (default: all in planned/)")
    sub.add_parser("snapshot", help="save this scan's snapshot to history/ (finish does it)")
    s = sub.add_parser("diff", help="what changed since the last scan")
    s.add_argument("--against", default="previous", metavar="SNAPSHOT",
                   help='a snapshot id from history/, or "previous" (default)')
    s = sub.add_parser("build", help="stages 3-4: stitch fragments and lift the architecture layer")
    s.add_argument("--with-planned", action="store_true",
                   help="also write <name>.planned.statemap.json: the model with every usable plan applied")
    s = sub.add_parser("analyse", help="stage 6: run the checks")
    s.add_argument("--only", help="comma-separated check ids")
    sub.add_parser("verdicts", help="stage 6: apply verifier verdicts to findings")
    sub.add_parser("explanations", help="stage 6: apply explain records (how each finding comes about) to findings")
    s = sub.add_parser("render", help="stage 7: write the HTML report")
    s.add_argument("--link-template", help="evidence link, e.g. vscode://file/{abs}:{line}")
    s = sub.add_parser("finish", help="build, analyse, apply verdicts and render in one go")
    s.add_argument("--only", help="comma-separated check ids")
    s.add_argument("--link-template")
    sub.add_parser("status", help="where the review stands and what to run next")
    s = sub.add_parser("plan", help="every subagent job still to run, with its model tier; or plan features")
    s.add_argument("action", nargs="?", choices=["feature", "workback", "status", "accept"],
                   help="feature: propose a capability and brief its planned fragment; workback: briefs for the "
                        "missing hops to unmet capabilities; status: milestones, design findings, landed and drift; "
                        "accept: a person's yes to a plan")
    s.add_argument("id", nargs="?", help="feature id, capability (workback) or plan id (accept)")
    s.add_argument("text", nargs="?", help="feature: the capability in words")
    s.add_argument("--priority", choices=["must", "should", "could"], help="feature: default must")
    s.add_argument("--actor", help="feature: the mission actor who uses it")
    s.add_argument("--json", action="store_true", help="status: print the evaluation as JSON")
    sub.add_parser("fixes", help="stage 8: apply fix records to findings")
    s = sub.add_parser("retry", help="allow one more fix round for a finding that hit the cap and needs a decision")
    s.add_argument("id", help="finding id, F-...")
    sub.add_parser("reviews", help="stage 8: apply adversarial fix reviews (a rejected fix goes back to the fixers)")
    s = sub.add_parser("gap", help="list the gaps verifiers reported, or dismiss one with a reason")
    s.add_argument("action", choices=["list", "dismiss", "reopen"])
    s.add_argument("id", nargs="?", help="gap id, G-...")
    s.add_argument("--reason", help="dismiss: why this is not a real miss")
    sub.add_parser("tasks", help="write the action list of confirmed findings")
    s = sub.add_parser("mission", help="the mission: derive or write it, bind it to the model, see what is met")
    s.add_argument("action", choices=["derive", "check", "accept", "bind", "accept-bindings", "status"])
    s = sub.add_parser("opportunity", help="the diverge lane's ideas: list them, or promote one to a candidate finding")
    s.add_argument("action", choices=["list", "promote"])
    s.add_argument("id", nargs="?", help="promote: the opportunity id (O-...)")
    s.add_argument("--note", help="promote: why it is worth doing now")
    s = sub.add_parser("deploy", help="what the deployment files publish, joined to the code: scope, handlers, edge auth")
    s.add_argument("action", nargs="?", default="list", choices=["list"])
    sub.add_parser("machines", help="list machines in the model")
    sub.add_parser("checks", help="list the checks")
    s = sub.add_parser("eval", help="score findings against an expected.json")
    s.add_argument("expected")
    s.add_argument("--min-recall", type=float, default=1.0)
    args = p.parse_args(argv)
    # Options only some subcommands define read as unset on the others.
    for name, default in (("only", None), ("link_template", None), ("since", None), ("workdir", None),
                          *((f, False) for f in ("verdicts", "fixes", "reviews", "explanations", "simplify", "opportunities", "planned",
                                                 "second", "run_tests", "with_planned"))):
        if not hasattr(args, name):
            setattr(args, name, default)
    out = out_dir(args.out)
    handler = globals()[f"cmd_{args.cmd}"]
    try:
        if args.cmd == "init" and not out.exists() and Path(args.repo).expanduser().is_dir():
            try:  # made before the lock, so two first `init`s into one new folder meet at the same lock
                out.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StatemapError(f"cannot make {out}: {exc}") from exc
        with out_lock(out):
            return handler(args, out)
    except StatemapError as exc:
        print(f"statemap: {exc}", file=sys.stderr)
        return 2
