"""Read a built statemap bundle for the results MCP server: confined, bounded, sanitised, read-only.

Everything in a bundle is untrusted data: it was made from a reviewed codebase, which may be hostile.
This module only reads. It never runs the pipeline, never starts a subprocess and never opens a socket.

Rules (docs/plans/results-mcp.md, sections 5 and 6):
- The root is an explicit absolute folder. It is never taken from STATEMAP_OUT, `resolve_out` or the
  working directory, so a crafted `.statemap` inside a reviewed repo cannot be loaded by accident.
- A bundle is addressed by a stem from this module's own listing of `<stem>.statemap.json` files. The file name
  is built here from a checked stem, then resolved, then checked to be a regular file inside the root.
- A load that fails gives a fixed message and a stable code. The detail goes to stderr only, because Python's
  own errors carry absolute paths.
- Every string is cleaned once, at load: invisible and direction-changing characters go, text is NFKC-normalised,
  length is capped, a string that looks like a secret is replaced whole, and the repo root, the bundle root, the
  home directory, `file://` links and other absolute paths are removed.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import unicodedata
from typing import Any

from .jsonschema_lite import validate as schema_validate
from .util import sev_rank
from .validate import _HASH_FIELDS, secret_hits

MAX_BYTES = 20 * 1024 * 1024
MAX_DEPTH = 40
MAX_CACHED = 4
MAX_STRING = 4000
SUPPORTED_MAJOR = 1
WITHHELD = "[withheld: possible secret]"
SUFFIX = ".statemap.json"
STEM_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")

# Fixed messages, one per stable code. Nothing from the bundle or the machine is ever put in one.
MESSAGES = {
    "bad_root": "The results folder is not usable.",
    "bad_stem": "That is not a valid bundle name.",
    "bundle_not_found": "No such bundle. Use list_bundles to see the names.",
    "unsafe_path": "That bundle file is not inside the results folder, so it was not opened.",
    "unreadable": "The bundle could not be read.",
    "too_large": "The bundle is larger than the size limit.",
    "bad_json": "The bundle is not valid JSON.",
    "too_deep": "The bundle is nested too deeply.",
    "bad_schema_version": "The bundle was made by a version of statemap this server does not read.",
    "invalid_bundle": "The bundle does not have the expected shape.",
    "duplicate_id": "The bundle holds two findings with the same id.",
    "stem_collision": "Two bundle files have names that differ only by case or form.",
}

_MODEL_SCHEMA = {
    "type": "object",
    "required": ["schema", "findings"],
    "properties": {
        "schema": {"type": "string", "maxLength": 64},
        "findings": {"type": "array", "items": {
            "type": "object",
            "required": ["id", "check", "severity", "status", "message"],
            "properties": {
                "id": {"type": "string", "minLength": 1, "maxLength": 200},
                "check": {"type": "string"},
                "severity": {"type": "string"},
                "status": {"type": "string"},
                "message": {"type": "string"},
                "evidence": {"type": "array", "items": {
                    "type": "object", "required": ["file", "line"],
                    "properties": {"file": {"type": "string"}, "line": {"type": "integer"}, "end_line": {"type": ["integer", "null"]}}}},
            }}},
        "machines": {"type": "array"},
        "coverage": {"type": "object"},
    },
}


class BundleError(Exception):
    """A load or lookup failure. `code` is stable; `str(error)` is the fixed message, safe to return to a client."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(MESSAGES[code])
        self.code = code
        self.detail = detail


def log(msg: str) -> None:
    print(f"statemap-mcp: {msg}", file=sys.stderr)


# ---------- cleaning text ----------

_DROP_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn"}


def clean_text(s: str, limit: int = MAX_STRING) -> str:
    """NFKC, then no control, format (bidirectional, zero-width, tag) or unassigned characters; new lines become spaces."""
    s = unicodedata.normalize("NFKC", s)
    out = []
    for ch in s:
        if ch in "\n\r\t  ":
            out.append(" ")
        elif unicodedata.category(ch) not in _DROP_CATEGORIES:
            out.append(ch)
    return "".join(out)[:limit]


_FILE_URL = re.compile(r"(?i)\bfile:/{1,3}\S*")
# An absolute path is removed when it starts at a well-known machine folder, or has two or more segments and ends in a
# file name with an extension. A bare route such as GET /admin/orders/export stays: it is text a finding may quote.
_SYSTEM_DIRS = ("Users|home|private|var|tmp|root|Volumes|mnt|opt|etc|usr|srv|workspace|workspaces|Applications|Library|System|"
                "builds|github|runner|media|snap|nix|proc|boot|Network|cygdrive|sbin")
_SYSTEM_PATH = re.compile(r"(?<![\w./~:-])(?:/(?:" + _SYSTEM_DIRS + r")(?:/[^\s'\"`,;)\]}>]*)?)(?![\w])")
_FILE_PATH = re.compile(r"(?<![\w./~:-])/[\w.@+-]+(?:/[\w.@+-]+)*/[\w@+-][\w.@+-]*\.[A-Za-z0-9]{1,8}\b")
_DRIVE_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s'\"`,;)\]}>]*")
_UNC_PATH = re.compile(r"(?<![\w\\])\\\\[\w.$-]+\\[^\s'\"`,;)\]}>]*")


class Cleaner:
    """Cleans every string of a loaded bundle, and counts what it withheld."""

    def __init__(self, roots: list[str]):
        variants = set()
        for r in roots:
            if r and len(r) > 1:
                variants.add(r.rstrip("/"))
                try:
                    variants.add(os.path.realpath(r).rstrip("/"))
                except OSError:
                    pass
        self.roots = sorted((v for v in variants if len(v) > 1), key=len, reverse=True)
        self.withheld = 0

    def paths(self, s: str) -> str:
        s = _FILE_URL.sub("[link removed]", s)
        for r in self.roots:
            if r in s:
                s = re.sub(re.escape(r) + r"(?![\w.-])(?:/|\\)?", "", s)
        s = _SYSTEM_PATH.sub("[path removed]", s)
        s = _FILE_PATH.sub("[path removed]", s)
        s = _UNC_PATH.sub("[path removed]", s)
        return _DRIVE_PATH.sub("[path removed]", s)

    def text(self, s: str, hashlike: bool = False, limit: int = MAX_STRING) -> str:
        s = clean_text(s, limit)
        if not hashlike and len(s) >= 12 and secret_hits(s):
            self.withheld += 1
            return WITHHELD
        return self.paths(s)

    def walk(self, node: Any, hashlike: bool = False) -> Any:
        if isinstance(node, str):
            return self.text(node, hashlike)
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                key = self.text(str(k), hashlike, 200)
                if key in out:
                    if "[path removed]" not in key and WITHHELD not in key:
                        # Two different keys must never merge into one: a cleaned key could overwrite a checked field.
                        raise BundleError("invalid_bundle", "two keys become the same after cleaning")
                    n = 2  # keys that were replaced by a placeholder stay apart with a number
                    while f"{key} {n}" in out:
                        n += 1
                    key = f"{key} {n}"
                out[key] = self.walk(v, hashlike or k in _HASH_FIELDS)
            return out
        if isinstance(node, list):
            return [self.walk(v, hashlike) for v in node]
        return node


def _depth_ok(node: Any, limit: int = MAX_DEPTH) -> bool:
    stack = [(node, 1)]
    while stack:
        cur, d = stack.pop()
        if isinstance(cur, (dict, list)):
            if d > limit:
                return False
            for child in (cur.values() if isinstance(cur, dict) else cur):
                if isinstance(child, (dict, list)):
                    stack.append((child, d + 1))
    return True


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


# ---------- the store ----------

class Bundle:
    def __init__(self, stem: str, doc: dict[str, Any]):
        self.stem = stem
        self.doc = doc
        self.findings: list[dict[str, Any]] = sorted(doc["findings"], key=lambda f: (sev_rank(f.get("severity")), f["check"], f["id"]))
        self.by_id = {f["id"]: f for f in self.findings}
        self.plain_cache: dict[str, dict[str, str]] = {}  # plain wording per finding id; dies with the bundle


def in_git_tree(root: str) -> bool:
    """True when the folder or a parent holds a `.git` entry. Looks at the file system only; never runs git."""
    cur = os.path.abspath(root)
    while True:
        if os.path.lexists(os.path.join(cur, ".git")):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def stem_key(stem: str) -> str:
    return unicodedata.normalize("NFKC", stem).casefold()


def check_collisions(stems: list[str]) -> None:
    seen: dict[str, str] = {}
    for s in stems:
        k = stem_key(s)
        if k in seen and seen[k] != s:
            raise BundleError("stem_collision", f"{seen[k]!r} and {s!r}")
        seen[k] = s


class BundleStore:
    def __init__(self, root: str):
        if not isinstance(root, str) or not os.path.isabs(root) or "\x00" in root:
            raise BundleError("bad_root", "the root must be an absolute path")
        if not os.path.isdir(root):
            raise BundleError("bad_root", "the root is not a folder")
        self.root = os.path.normpath(root)
        self.real_root = os.path.realpath(root)
        if in_git_tree(self.real_root):
            log("warning: the results folder is inside a git working tree; results are read from it, never the repo's own files")
        self._cache: dict[str, tuple[int, int, Bundle]] = {}
        self._cleaner_roots = [self.root, self.real_root, os.path.expanduser("~")]

    # -- listing --
    def _confined(self, name: str) -> str | None:
        """The real path of a bundle file when it is a regular file inside the root, else None."""
        path = os.path.join(self.root, name)
        try:
            real = os.path.realpath(path)
            if os.path.commonpath([real, self.real_root]) != self.real_root or real == self.real_root:
                return None
            st = os.lstat(real)
        except (OSError, ValueError):
            return None
        return real if stat.S_ISREG(st.st_mode) else None

    def stems(self) -> list[str]:
        """Stems of the `<stem>.statemap.json` files in the root, sorted. Raises on a name collision."""
        found = []
        try:
            names = sorted(e.name for e in os.scandir(self.root))
        except OSError as exc:
            raise BundleError("bad_root", str(exc)) from None
        for name in names:
            if not name.endswith(SUFFIX):
                continue
            stem = name[: -len(SUFFIX)]
            if not STEM_RE.match(stem) or ".." in stem:
                log("skipped a bundle file whose name is not a plain stem")
                continue
            if self._confined(name) is None:
                log("skipped a bundle file that is not a regular file inside the results folder")
                continue
            found.append(stem)
        check_collisions(found)
        return found

    # -- loading --
    def load(self, stem: Any) -> Bundle:
        if not isinstance(stem, str) or not STEM_RE.match(stem) or ".." in stem:
            raise BundleError("bad_stem")
        if stem not in self.stems():
            raise BundleError("bundle_not_found")
        real = self._confined(stem + SUFFIX)
        if real is None:
            raise BundleError("unsafe_path")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(real, flags)
        except OSError as exc:
            raise BundleError("unreadable", str(exc)) from None
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise BundleError("unsafe_path", "not a regular file")
            if st.st_size > MAX_BYTES:
                raise BundleError("too_large", f"{st.st_size} bytes")
            key = (st.st_size, st.st_mtime_ns)
            hit = self._cache.get(real)
            if hit and hit[:2] == key:
                return hit[2]
            with os.fdopen(fd, "rb", closefd=False) as fh:
                raw = fh.read(MAX_BYTES + 1)
        except OSError as exc:
            raise BundleError("unreadable", str(exc)) from None
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            raise BundleError("too_large", "grew while reading")
        bundle = self._parse(stem, raw)
        for old in [p for p in self._cache if not os.path.exists(p)]:
            del self._cache[old]
        while len(self._cache) >= MAX_CACHED:
            del self._cache[next(iter(self._cache))]  # oldest first
        self._cache[real] = (key[0], key[1], bundle)
        return bundle

    def _parse(self, stem: str, raw: bytes) -> Bundle:
        try:
            doc = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except RecursionError:
            raise BundleError("too_deep", "recursion limit while parsing") from None
        except (ValueError, UnicodeDecodeError) as exc:
            raise BundleError("bad_json", str(exc)) from None
        if not _depth_ok(doc):
            raise BundleError("too_deep", f"deeper than {MAX_DEPTH}")
        if not isinstance(doc, dict):
            raise BundleError("invalid_bundle", "top level is not an object")
        # The model must never hold the reviewed repo's location: drop it, and strip it from every string.
        # Cleaning comes first, so what is checked below is exactly what the tools will serve.
        repo = doc.pop("repo", None)
        cleaner = Cleaner(self._cleaner_roots + [repo if isinstance(repo, str) else ""])
        clean = cleaner.walk(doc)
        if cleaner.withheld:
            log(f"withheld {cleaner.withheld} string(s) that looked like secrets")
        m = re.fullmatch(r"statemap\.model/(\d+)", clean.get("schema") if isinstance(clean.get("schema"), str) else "")
        if not m or int(m.group(1)) != SUPPORTED_MAJOR:
            raise BundleError("bad_schema_version", "schema is not statemap.model/1")
        errors = schema_validate(clean, _MODEL_SCHEMA)
        if errors:
            raise BundleError("invalid_bundle", "; ".join(errors[:3]))
        ids = [f["id"] for f in clean["findings"]]
        if len(set(ids)) != len(ids):
            raise BundleError("duplicate_id", "an id appears twice (after cleaning)")
        try:
            return Bundle(stem, clean)
        except (TypeError, ValueError, KeyError) as exc:
            raise BundleError("invalid_bundle", f"{type(exc).__name__}: {exc}") from None
