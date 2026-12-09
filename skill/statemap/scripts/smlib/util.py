"""Shared helpers: paths, JSON files, config, fingerprints, loud warnings."""

from __future__ import annotations

import contextlib
import copy
import datetime as _dt
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
    # How many scan snapshots (history/*.json) to keep for `statemap diff`.
    "history_keep": 20,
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
        "plan": "strong",
    },
    # The experience checks: past this many user steps to a must-have capability is friction.
    "experience": {"max_user_steps": 6},
}


SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]


def sev_rank(severity: Any) -> int:
    """Position in SEVERITY_ORDER; an unknown or missing severity sorts last instead of raising."""
    return SEVERITY_ORDER.index(severity) if severity in SEVERITY_ORDER else len(SEVERITY_ORDER)


class StatemapError(Exception):
    """A problem the user must fix; printed without a traceback."""


def warn(msg: str) -> None:
    print(f"statemap: warning: {msg}", file=sys.stderr)


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_json_checked(path: Path, hint: str, keys: tuple[str, ...] = ()) -> Any:
    """read_json, but an unreadable, malformed or wrongly shaped file is a StatemapError that says what to re-run."""
    try:
        doc = read_json(path)
        for k in keys:
            doc[k]
        return doc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StatemapError(f"{path.name} is unreadable ({exc}); {hint}") from exc


def write_json(path: Path, data: Any) -> None:
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # A temp file of its own, so two writers of the same path never share one half-written file.
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=False, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException as exc:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if isinstance(exc, OSError):
            raise StatemapError(f"cannot write {path}: {exc}") from exc
        raise


LOCK_NAME = ".statemap.lock"
LOCK_WAIT = 30.0  # seconds to wait for another statemap run in the same OUT folder
LOCK_EMPTY_GRACE = 5.0  # seconds before a lock file with no process id in it counts as abandoned


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # exists, not ours to signal
    return True


@contextlib.contextmanager
def out_lock(out: Path, wait: float = LOCK_WAIT):
    """One lock for the whole OUT folder: model, proposals and snapshots are read, changed and written under it.

    Created with O_EXCL, so two runs never both hold it. A lock left by a dead process is taken over.
    """
    import time
    if not out.is_dir():
        yield
        return
    path = out / LOCK_NAME
    if not os.access(out, os.W_OK):
        yield  # a read-only folder: nothing here can be written, so there is nothing to lock against
        return
    mine = str(os.getpid())
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            stale = _stale_owner(path)
            if stale is not None:
                _take_over(path, stale, mine)
                continue
            if time.monotonic() >= deadline:
                raise StatemapError(f"another statemap run holds {path}; wait for it, or delete that file if it is stale") from None
            time.sleep(0.1)
            continue
        except OSError as exc:
            raise StatemapError(f"cannot take the lock {path}: {exc}") from exc
        with os.fdopen(fd, "w") as fh:
            fh.write(mine)
        break
    try:
        yield
    finally:
        _release(path, mine)


def _grave(path: Path, mine: str) -> Path:
    return path.with_name(f"{LOCK_NAME}.{mine}.{os.urandom(4).hex()}.grave")


def _restore(grave: Path, path: Path) -> None:
    """Put a lock we moved aside by mistake back. link() fails rather than overwrite a lock taken since."""
    try:
        os.link(grave, path)
    except OSError:
        pass
    try:
        grave.unlink()
    except OSError:
        pass


def _take_over(path: Path, stale: str, mine: str) -> None:
    """Remove a lock judged stale, without ever removing a live run's lock that replaced it.

    Reading the lock and removing it are two steps, and another run may take it over in between. So move it to a
    name only this call uses, read what was moved, and delete it only if it still holds the owner judged stale;
    otherwise it is a live lock that was swapped in meanwhile, and it goes back.
    """
    import time
    grave = _grave(path, mine)
    try:
        os.rename(path, grave)
    except OSError:
        return  # someone else got there first
    try:
        moved = grave.read_text().strip()
    except OSError:
        return
    try:
        fresh = stale == "" and time.time() - grave.stat().st_mtime <= LOCK_EMPTY_GRACE
    except OSError:
        return
    if moved == stale and not fresh:
        try:
            grave.unlink()
        except OSError:
            pass
    else:
        _restore(grave, path)


def _release(path: Path, mine: str) -> None:
    """Remove our lock only if the file still holds our token, moving it aside first so the check and the delete
    cannot straddle another run's takeover."""
    grave = _grave(path, mine)
    try:
        os.rename(path, grave)
    except OSError:
        return
    try:
        held = grave.read_text().strip()
    except OSError:
        return
    if held == mine:
        try:
            grave.unlink()
        except OSError:
            pass
    else:
        _restore(grave, path)  # never remove a lock another run now holds


def _stale_owner(path: Path) -> str | None:
    """The text of a lock that is stale, else None.

    Stale: held by a process that is gone; or a file never filled in (its writer died first) that is a few seconds
    old. A live holder keeps the lock however long it runs.
    """
    import time
    try:
        text = path.read_text().strip()
        age = time.time() - path.stat().st_mtime
    except OSError:
        return None
    if text.isdigit() and int(text) > 0:
        return text if not _pid_alive(int(text)) else None
    return text if age > LOCK_EMPTY_GRACE else None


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
    try:
        user = read_json(path)
    except (OSError, ValueError) as exc:
        raise StatemapError(f"cannot read {path}: {exc}") from None
    if not isinstance(user, dict):
        raise StatemapError(f"{path} must hold a JSON object")
    # A deep copy, so a change to one review's lists or maps never leaks into the defaults.
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(copy.deepcopy(user))
    models = user.get("models", {})
    if not isinstance(models, dict):
        raise StatemapError(f"{path}: models must be an object")
    cfg["models"] = {**DEFAULT_CONFIG["models"], **models}
    if not cfg.get("repo"):
        raise StatemapError(f"{path} has no repo")
    problems = config_errors(cfg)
    if problems:
        raise StatemapError(f"{path}: " + "; ".join(problems))
    return cfg


_CONFIG_TYPES: dict[str, tuple[type, ...]] = {
    "repo": (str,), "name": (str,), "privilege_order": (list,), "link_template": (str,),
    "shard_tokens": (int,), "max_parallel": (int,), "large_file_lines": (int,), "chunk_lines": (int,),
    "documents": (str,), "history_keep": (int,), "ignore": (list,), "components": (dict,), "models": (dict,),
}


def config_errors(cfg: dict[str, Any]) -> list[str]:
    """Type problems in a loaded config, each named, so a bad edit fails here and not deep in a stage."""
    errors = []
    for key, types in _CONFIG_TYPES.items():
        val = cfg.get(key)
        if val is None and key == "name":
            continue
        if not isinstance(val, types) or (int in types and isinstance(val, bool)):
            errors.append(f"{key} must be {' or '.join(t.__name__ for t in types)}, not {type(val).__name__}")
    for key in ("shard_tokens", "max_parallel", "large_file_lines", "chunk_lines", "history_keep"):
        if isinstance(cfg.get(key), int) and cfg[key] < 1:
            errors.append(f"{key} must be at least 1")
    for key in ("privilege_order", "ignore"):
        if isinstance(cfg.get(key), list) and not all(isinstance(x, str) for x in cfg[key]):
            errors.append(f"{key} must be a list of strings")
    for key in ("components", "models"):
        if isinstance(cfg.get(key), dict) and not all(isinstance(k, str) and isinstance(v, str)
                                                       for k, v in cfg[key].items()):
            errors.append(f"{key} must map strings to strings")
    return errors


def _plain_ok(path: str) -> bool:
    """True when joining the path's parts with `__` can be read back one way only.

    Folders may not hold `__` or start or end with `_`; the file name may hold `__` only when
    it starts with `_` (as `__init__.py` does); the path may not start with `_` (pass fragments
    do) or hold `%` (escaped names do). Every other path gets an escaped name.
    """
    if not path or "%" in path or path.startswith("_"):
        return False
    *dirs, last = path.split("/")
    if any(not d or "__" in d or d.startswith("_") or d.endswith("_") for d in dirs):
        return False
    return bool(last) and ("__" not in last or last.startswith("_"))


def fragment_name(file: str) -> str:
    """Fragment file name for a repo path: a/b.py -> a__b.py.json, one name per path.

    Most paths keep the readable form. A path that form could confuse with another (`a__b.py`
    against `a/b.py`) gets `%` and its percent-encoded path instead, which no readable name or
    pass fragment name can equal.
    """
    path = file.replace("\\", "/").strip("/")
    if _plain_ok(path):
        return path.replace("/", "__") + ".json"
    return "%" + quote(path, safe="") + ".json"


def legacy_fragment_name(file: str) -> str:
    """The name earlier versions used, which could give two paths the same name."""
    return file.replace("\\", "/").strip("/").replace("/", "__") + ".json"


def pass_fragment_name(kind: str, component: str) -> str:
    """Fragment file name for a lift or security pass over one component: _lift__billing.json."""
    return f"_{kind}__{component}.json"


def bundle_paths(out: Path, name: str) -> dict[str, Path]:
    return {
        "source": out / f"{name}.statemap.json",
        "report": out / f"{name}.report.html",
        "style": out / f"{name}.style.json",
        "tasks": out / f"{name}.tasks.md",
    }
