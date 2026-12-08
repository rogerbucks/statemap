"""Shared helpers: paths, JSON files, config, fingerprints, loud warnings."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[2]
SCHEMA_DIR = SKILL_DIR / "schema"
REFERENCES_DIR = SKILL_DIR / "references"
STYLE_FILE = SKILL_DIR / "style" / "statemap.style.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "schema": "statemap.config/1",
    "repo": None,
    "name": None,
    "privilege_order": ["anonymous", "user", "admin", "system"],
    "link_template": "file://{abs}",
    "shard_tokens": 40000,
    "max_parallel": 6,
    "large_file_lines": 2000,
    # off: code only; include: code and documents (Markdown, BPMN, Mermaid...); only: documents only.
    "documents": "off",
    "chunk_lines": 600,
    "ignore": [],
    "components": {},
    # Which model tier does which job: fast < mid < strong < deepest.
    # references/model-routing.md says why, and maps tiers to vendor models.
    "models": {
        "extract_light": "fast",
        "extract_standard": "mid",
        "extract_critical": "strong",
        "lift": "strong",
        "security": "strong",
        "security_critical": "deepest",
        "audit": "strong",
        "verify": "strong",
        "verify_second": "deepest",
        "fix": "mid",
        "fix_critical": "strong",
        "review": "strong",
        "mission": "strong",
        "simplify": "strong",
        "review_critical": "deepest",
        "opportunities": "deepest",
    },
    # The experience checks: past this many user steps to a must-have capability is friction.
    "experience": {"max_user_steps": 6},
}


class StatemapError(Exception):
    """A problem the user must fix; printed without a traceback."""


def warn(msg: str) -> None:
    print(f"statemap: warning: {msg}", file=sys.stderr)


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=False, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def fingerprint(*parts: str) -> str:
    """Stable finding id from the check and its subject, so verdicts survive re-runs."""
    h = hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()
    return "F-" + h[:10]


def out_dir(arg: str | None) -> Path:
    return Path(arg or os.environ.get("STATEMAP_OUT") or ".statemap").resolve()


def load_config(out: Path) -> dict[str, Any]:
    path = out / "config.json"
    if not path.exists():
        raise StatemapError(f"no config at {path}: run `statemap init REPO --out {out}` first")
    cfg = dict(DEFAULT_CONFIG)
    user = read_json(path)
    cfg.update(user)
    cfg["models"] = {**DEFAULT_CONFIG["models"], **user.get("models", {})}
    if not cfg.get("repo"):
        raise StatemapError(f"{path} has no repo")
    return cfg


def fragment_name(file: str) -> str:
    """Fragment file name for a repo path or pass name: a/b.py -> a__b.py.json."""
    return file.replace("\\", "/").strip("/").replace("/", "__") + ".json"


def bundle_paths(out: Path, name: str) -> dict[str, Path]:
    return {
        "source": out / f"{name}.statemap.json",
        "report": out / f"{name}.report.html",
        "style": out / f"{name}.style.json",
        "tasks": out / f"{name}.tasks.md",
    }
