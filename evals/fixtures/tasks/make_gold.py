#!/usr/bin/env python3
"""Write the gold fragments for the tasks fixture: a task board with one unmet capability.

The board adds, finishes, reopens and restores tasks. Its mission says a person must be able
to archive a finished task (`archive-task`), but nothing moves a task into `archived`: the
state is declared and a restore route exists, so the capability is missing and `archived` is
unreachable. `plans/archive-task.json` is the gold planned fragment that closes it in two
milestones with no design findings; `plans/archive-task-flawed.json` is a plan the checks
must catch (a dead end, a broken invariant and a dropped experience item).

Line numbers are found from the code, so editing the fixture only needs this re-run.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE / "repo"
OUT = HERE / "gold" / "fragments"
BOARD = "tasks/board.py"
WEB = "tasks/web.py"


def L(file, needle):
    """Evidence at the first line of the file that contains the needle."""
    for n, line in enumerate((REPO / file).read_text(encoding="utf-8").splitlines(), start=1):
        if needle in line:
            return [{"file": file, "line": n}]
    raise SystemExit(f"{needle!r} not found in {file}")


def S(sid, kind="normal"):
    return {"id": sid, "kind": kind, "declared": True, "evidence": L(BOARD, f'{sid.upper()} = "{sid}"')}


def T(tid, frm, to, route_path):
    return {"id": tid, "from": frm, "to": to, "event": route_path, "channel": "http", "source": "observed",
            "confidence": "high", "entry": True, "auth": ["user"], "evidence": L(BOARD, f'@route("{route_path}")')}


task = {
    "id": "tasks.board:Task", "layer": "workflow", "kind": "entity", "name": "Task", "long_lived": True,
    "initial": ["new"],
    "states": [S("new", "initial"), S("open"), S("done"), S("archived")],
    "transitions": [
        T("create", "new", "open", "POST /tasks"),
        T("complete", "open", "done", "POST /tasks/<tid>/done"),
        T("reopen", "done", "open", "POST /tasks/<tid>/reopen"),
        T("restore", "archived", "done", "POST /tasks/<tid>/restore"),
    ],
}

FRAGMENTS = {
    BOARD: {"component": "tasks", "machines": [task]},
    WEB: {"component": "tasks", "machines": [], "skipped": "framework stand-ins: a decorator and a user check"},
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    for file, body in FRAGMENTS.items():
        frag = {"schema": "statemap.fragment/1", "file": file,
                "sha256": hashlib.sha256((REPO / file).read_bytes()).hexdigest(), "language": "python",
                "extractor": "gold (hand-written)", **body}
        name = file.replace("/", "__") + ".json"
        (OUT / name).write_text(json.dumps(frag, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
