"""The views sidecar: every finding's drawing as data, written next to the report as `<name>.views.json`.

The report builds each finding's drawing from `render.focus_views`; this module builds the same thing as plain JSON
for the results MCP server (docs/plans/results-mcp.md, M2), which shows a drawing without reading the reviewed
repo, running the pipeline or importing the report code. It is a derived member of the bundle: regenerate it with
`statemap render`; never edit it.

Shape: {schema, source_sha256, generator_version, findings: {id: {parts, text, reason?, evidence}}}.

What is made safe here, at write time, so a reader of the file need not trust the writer:
- evidence is `{file, line}` only, and every `h` (where a place in the code would link to), including `where[].h` and
  `tech.machine.h`, is null: no link template, repo root or absolute path ever reaches the file;
- an `href` is kept only when it is a same-document `#id` anchor;
- every string goes through the same cleaner the server applies on load (mcp_bundle.Cleaner): the repo root, the
  results folder, the home directory, `file://` links and other absolute paths are removed, invisible characters go,
  and a display string that looks like a secret is replaced whole. The ids that tie a drawing together (stages, edge
  ends, starts, box stages, machines) are never merged: a secret-looking one gets its own numbered placeholder, the
  same wherever it is used;
- the whole file is kept under BUDGET bytes, a little under what the server reads: the largest drawings give way
  first, each keeping its text;
- one finding's entry is at most FINDING_CAP characters; over it, that finding keeps its text and says why it has no
  drawing.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from . import __version__, plain
from .mcp_bundle import MAX_BYTES, BundleError, Cleaner, strip_links
from .util import sha256_file, warn, write_text

SCHEMA = "statemap.views/1"
FINDING_CAP = 150_000  # characters of JSON per finding's entry
BUDGET = int(MAX_BYTES * 0.9)  # bytes of the whole file: a little under what the server will read
TEXT_CAP = 2_000  # characters of a finding's plain text
EVIDENCE_MAX = 12

REASONS = {
    "ruled": "This finding was ruled out, so there is no drawing of it.",
    "none": "No drawing: this finding is not tied to a machine the review drew.",
    "empty": "No drawing: nothing of its machine could be drawn for this finding.",
    "over": f"The drawing is over {FINDING_CAP:,} characters, so only the text is kept.",
    "budget": "The drawing was left out to keep the drawings file small enough to read, so only the text is kept.",
    "unsafe":"The drawing could not be made safe to share, so only the text is kept.",
}


def _plainly(text: Any) -> str:
    return re.sub(r"[`*]", "", str(text or "")).strip()


def _text(f: dict[str, Any], ctx: Any) -> str:
    """The finding as short plain text, in the order the report's card says it."""
    p = plain.plain_finding(f, ctx.model)
    if f.get("status") == "rejected":
        pairs = [("What the tool claimed", p["what"]), ("Why it was a false alarm", p["ruled_out"])]
    else:
        pairs = [("What is wrong", p["what"]), ("Why it matters", p["why"]), ("If it is not fixed", p["impact"]),
                 ("What to do", p["todo"]), ("How sure we are", p["sure"])]
    return " ".join(f"{k}: {_plainly(v)}" for k, v in pairs if _plainly(v))[:TEXT_CAP]


def _entry(f: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """One finding's entry, before it is made safe."""
    from . import render  # not at the top: render imports this module's writer
    entry: dict[str, Any] = {
        "parts": [], "text": _text(f, ctx),
        "evidence": [{"file": str(e["file"]), "line": int(e["line"])} for e in f.get("evidence", [])[:EVIDENCE_MAX]],
    }
    if f.get("status") == "rejected":
        entry["reason"] = REASONS["ruled"]
        return entry
    card = render.card_data(f, ctx, None, render.TermMarks(f, ctx))
    views = render.focus_views(f, ctx, card)
    for v in views:
        if v["data"] is not None:
            entry["parts"].append({"machine": v["m"]["id"], "data": v["data"], "notes": v["notes"], "terms": card["terms"]})
    if not entry["parts"]:
        entry["reason"] = REASONS["empty" if views else "none"]
    return entry


def _size(node: Any) -> int:
    """Bytes of the node as the file stores it (UTF-8)."""
    return len(json.dumps(node, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def build(ctx: Any, source_sha: str, out: Path) -> dict[str, Any]:
    """The whole sidecar as a dict."""
    cleaner = Cleaner([str(ctx.repo), os.path.expanduser("~"), str(out)])
    findings: dict[str, Any] = {}
    for f in ctx.model.get("findings", []):
        try:
            entry = _entry(f, ctx)
            safe = cleaner.entry(strip_links(entry))
            if _size(safe) > FINDING_CAP:
                safe = cleaner.entry(strip_links({"parts": [], "text": entry["text"], "evidence": entry["evidence"], "reason": REASONS["over"]}))
        except BundleError:  # two keys became one after cleaning: the entry cannot be trusted as data
            safe = cleaner.entry({"parts": [], "text": _text(f, ctx), "evidence": [], "reason": REASONS["unsafe"]})
        findings[str(f["id"])] = safe
    if cleaner.withheld:
        warn(f"views: {cleaner.withheld} string(s) looked like secrets and were withheld from the drawings file")
    doc = {"schema": SCHEMA, "bundle": ctx.model["bundle"], "bundle_role": "views",
           "note": "Generated by statemap render from the source file of this bundle. Do not hand-edit.",
           "source_sha256": source_sha, "generator_version": __version__, "findings": findings}
    _fit(doc, findings)
    return doc


def _fit(doc: dict[str, Any], findings: dict[str, Any]) -> None:
    """Keep the whole file under BUDGET bytes, so the server (which reads at most MAX_BYTES) never refuses it: the
    largest drawings give way first, each keeping its text."""
    total = _size(doc)
    if total <= BUDGET:
        return
    dropped = 0
    for fid in sorted((i for i, e in findings.items() if e.get("parts")), key=lambda i: -_size(findings[i])):
        if total <= BUDGET:
            break
        before = _size(findings[fid])
        findings[fid] = {"parts": [], "text": findings[fid]["text"], "evidence": findings[fid]["evidence"], "reason": REASONS["budget"]}
        total -= before - _size(findings[fid])
        dropped += 1
    warn(f"views: the drawings file would be over {BUDGET:,} bytes, so {dropped} drawing(s) were left out, largest first")


def write(ctx: Any, paths: dict[str, Path]) -> Path | None:
    """Write `<name>.views.json` for the source file now on disk. Nothing is written when there is no source file,
    because the sidecar is only ever valid for the exact source it was made from."""
    src = paths["source"]
    if not src.exists():
        warn(f"views: {src.name} is not on disk, so no drawings file was written")
        return None
    doc = build(ctx, sha256_file(src), paths["views"].parent)
    write_text(paths["views"], json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
    return paths["views"]
