"""Shared helpers for the statemap tests."""

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skill" / "statemap" / "scripts"
FIXTURE = ROOT / "evals" / "fixtures" / "shop"
sys.path.insert(0, str(SCRIPTS))

from smlib import cli  # noqa: E402


def run(out: Path, *argv: str) -> int:
    """Run the CLI quietly; set STATEMAP_TEST_VERBOSE=1 to see its output."""
    if os.environ.get("STATEMAP_TEST_VERBOSE"):
        return cli.main(["--out", str(out), *argv])
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return cli.main(["--out", str(out), *argv])


def gold_out() -> Path:
    """A fresh output folder with the shop fixture's gold fragments built and analysed."""
    out = Path(tempfile.mkdtemp(prefix="statemap-test-"))
    assert run(out, "init", str(FIXTURE / "repo"), "--name", "shop", "--force") == 0
    assert run(out, "inventory") == 0
    (out / "fragments").mkdir()
    for frag in (FIXTURE / "gold" / "fragments").glob("*.json"):
        shutil.copy(frag, out / "fragments" / frag.name)
    assert run(out, "build") == 0
    assert run(out, "analyse") == 0
    return out


def machine(mid, states, transitions, layer="code", kind="function", initial=None, **extra):
    """A model machine in the shape `build` produces, for unit-testing checks."""
    m = {
        "id": mid, "layer": layer, "kind": kind, "component": "c", "initial": initial or [],
        "states": [s if isinstance(s, dict) else {"id": s, "kind": "normal"} for s in states],
        "transitions": [], "files": [], "evidence": [],
    }
    for t in transitions:
        t = dict(t)
        t.setdefault("id", f"{t['from']}-{t['event']}->{t['to']}")
        t.setdefault("sources", ["observed"])
        t.setdefault("evidence", [])
        m["transitions"].append(t)
    m.update(extra)
    return m


def model(*machines, events=None, **extra):
    m = {"machines": list(machines), "events": events or {}, "privilege_order": ["anonymous", "user", "admin"],
         "problems": [], "refs_unresolved": [], "secrets_seen": []}
    m.update(extra)
    return m
