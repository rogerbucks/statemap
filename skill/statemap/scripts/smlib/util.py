"""Shared helpers: paths, JSON files, config, fingerprints, loud warnings."""

from __future__ import annotations

import contextlib
import copy
import datetime as _dt
import errno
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
    # skip: leave out test-data folders (fixtures, testdata...): their bugs are often planted on purpose, and
    # reviewing them costs time and buries the real findings. include: review them like any other code.
    "test_data": "skip",
    # Only findings this severe or worse go to verifiers; less severe ones stay unchecked candidates.
    # info checks everything.
    "verify_min": "medium",
    # How many scan snapshots (history/*.json) to keep for `statemap diff`.
    "history_keep": 20,
    "components": {},
    # Deployment context (references/deploy-guide.md). auto: read deployment files when the repo has any, and do
    # nothing at all when it has none; off: never; only: deployment files only.
    "deploy": "auto",
    # Deployment service name -> code component, where the file does not say which component a service runs.
    "deploy_map": {},
    # The environment given to a deployment fact no rule places (never guessed as prod).
    "deploy_env_default": "unknown",
    # Controls outside the repo that the reviewer knows of (a named firewall, a gateway). Config only, never
    # read from the code under review. A deployment finding that one could change is capped at uncertain.
    "deploy_assume": [],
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
        # The second verifier is for critical findings and for high security or deployment findings (shard.needs_second_opinion).
        # It is one of the four `deepest` jobs; deployment context did not add a fifth.
        "verify_second": "deepest",
        "explain": "strong",
        "fix": "mid",
        "fix_critical": "strong",
        "review": "strong",
        "mission": "strong",
        "simplify": "strong",
        "review_critical": "deepest",
        "opportunities": "deepest",
        "plan": "strong",
        # Deployment context: reading a small config file is light work; a big or high-risk one, or a join that
        # needs judgement about which service runs which code, is not. The join itself is a script.
        "extract_deploy_light": "fast",
        "extract_deploy": "mid",
        "deploy_join": "strong",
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
    # Owner-only, as these files have always been written: they hold the model and the review's records.
    write_text(path, json.dumps(data, indent=2, sort_keys=False, ensure_ascii=False) + "\n", mode=0o600)


def _umask_mode() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Write a whole file in one step: a failed or interrupted write leaves the old file, never a cut-off one.

    The file gets `mode` if given; otherwise it keeps the mode of the file it replaces, or the usual mode a new
    file would get, so a report stays as readable as it was when written in place."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if mode is None:
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                mode = _umask_mode()
        # A temp file of its own, so two writers of the same path never share one half-written file.
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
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


@contextlib.contextmanager
def out_lock(out: Path, wait: float = LOCK_WAIT):
    """One lock for the whole OUT folder: model, proposals and snapshots are read, changed and written under it.

    An advisory `flock` on a lock file that is never deleted. The kernel drops the lock when the holder dies, so
    there is no stale lock to judge or take over (the check-then-delete races of a pid file cannot happen), and
    the pid written inside is only for a person who wants to know who holds it.
    """
    import time
    if not out.is_dir():
        yield
        return
    path = out / LOCK_NAME
    if not os.access(out, os.W_OK):
        yield  # a read-only folder: nothing here can be written, so there is nothing to lock against
        return
    try:
        import fcntl
    except ImportError:  # no flock on this platform: run unlocked rather than not at all
        yield
        return
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)  # owner-only, like every record in OUT
    except OSError as exc:
        raise StatemapError(f"cannot take the lock {path}: {exc}") from exc
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    raise StatemapError(f"cannot take the lock {path}: {exc}") from exc
            if time.monotonic() >= deadline:
                raise StatemapError(f"another statemap run holds {path}; wait for it to finish") from None
            time.sleep(0.1)
        try:
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode())
        except OSError:
            pass  # the pid is a courtesy
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def json_for_script(obj: Any) -> str:
    """JSON that is safe to put inside a script element of an HTML page: `<`, `>` and `&` are written as escapes, so no
    string in it can close the element or start a comment. The report's interaction data and the MCP panel share this."""
    blob = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return blob.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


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
    "test_data": (str,), "verify_min": (str,),
    "deploy": (str,), "deploy_map": (dict,), "deploy_env_default": (str,), "deploy_assume": (list,),
}

DEPLOY_MODES = ("off", "auto", "only")
DEPLOY_ENVS = ("prod", "staging", "dev", "test", "unknown")
MODEL_TIERS = ("fast", "mid", "strong", "deepest")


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
    if cfg.get("test_data") not in (None, "skip", "include"):
        errors.append(f"test_data must be skip or include, not {cfg['test_data']!r}")
    if isinstance(cfg.get("verify_min"), str) and cfg["verify_min"] not in SEVERITY_ORDER:
        errors.append(f"verify_min must be one of {', '.join(SEVERITY_ORDER)}, not {cfg['verify_min']!r}")
    if isinstance(cfg.get("deploy"), str) and cfg["deploy"] not in DEPLOY_MODES:
        errors.append(f"deploy must be one of {', '.join(DEPLOY_MODES)}, not {cfg['deploy']!r}")
    if isinstance(cfg.get("deploy_env_default"), str) and cfg["deploy_env_default"] not in DEPLOY_ENVS:
        errors.append(f"deploy_env_default must be one of {', '.join(DEPLOY_ENVS)}, not {cfg['deploy_env_default']!r}")
    if isinstance(cfg.get("deploy_map"), dict) and not all(isinstance(k, str) and isinstance(v, str)
                                                           for k, v in cfg["deploy_map"].items()):
        errors.append("deploy_map must map strings to strings")
    for key in ("privilege_order", "ignore", "deploy_assume"):
        if isinstance(cfg.get(key), list) and not all(isinstance(x, str) for x in cfg[key]):
            errors.append(f"{key} must be a list of strings")
    for key in ("components", "models"):
        if isinstance(cfg.get(key), dict) and not all(isinstance(k, str) and isinstance(v, str)
                                                       for k, v in cfg[key].items()):
            errors.append(f"{key} must map strings to strings")
    if isinstance(cfg.get("models"), dict):
        for job, tier in cfg["models"].items():
            if isinstance(tier, str) and tier not in MODEL_TIERS:
                errors.append(f"models.{job} must be one of {', '.join(MODEL_TIERS)}, not {tier!r}")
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
        "views": out / f"{name}.views.json",
    }
