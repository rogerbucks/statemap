#!/usr/bin/env python3
"""Write the gold fragments for the notes fixture: a perfect extraction of a small UI.

Planted gaps for the experience checks, and the check that should find each:

- `save` hands the note to the API, which can fail, and stays on the editor with no busy
  state, no error and no "saved": ui-async-feedback
- `notes_list` has no empty state: ui-no-empty-state
- `sync_error` is an error screen with no retry, back or close: ui-dead-end-screen
- `delete` removes a note at once, with no confirm and no undo: ui-destructive-unconfirmed
- sharing a note (a must-have capability) takes 7 user steps, past the limit of 6: ui-friction

Controls that must stay quiet: `open_app` and `publish` (busy, error and result screens),
`sync_now` (busy, error and done), the trash (an empty state, a purge behind a confirm
dialog whose `cancel` answer is not destructive) and writing a note (4 steps).

Line numbers are found from the code, so editing the fixture only needs this re-run.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE / "repo"
OUT = HERE / "gold" / "fragments"
APP = "web/src/screens/NotesApp.tsx"
TRASH = "web/src/screens/Trash.tsx"
API = "web/src/api.ts"


def L(file, needle):
    """Evidence at the first line of the file that contains the needle."""
    for n, line in enumerate((REPO / file).read_text(encoding="utf-8").splitlines(), start=1):
        if needle in line:
            return [{"file": file, "line": n}]
    raise SystemExit(f"{needle!r} not found in {file}")


def S(file, sid, kind="normal", **kw):
    return {"id": sid, "kind": kind, "declared": True, **kw, "evidence": L(file, f'"{sid}"')}


def T(file, tid, frm, to, event=None, ui=True, **kw):
    event = event or tid
    t = {"id": tid, "from": frm, "to": to, "event": event, "source": "observed", "confidence": "high",
         "evidence": L(file, f'case "{event}"'), **kw}
    if ui:
        t["channel"] = "ui"
    return t


def emits(event):
    return [{"channel": "http", "event": event}]


APP_ID = "web.screens:NotesApp"
app = {
    "id": APP_ID, "layer": "workflow", "kind": "ui", "name": "Notes app screens", "long_lived": True,
    "initial": ["start"],
    "states": [
        S(APP, "start", "initial"), S(APP, "loading", "wait", has_timeout=True), S(APP, "load_failed", "error"),
        S(APP, "notes_list"), S(APP, "viewing"), S(APP, "editing"), S(APP, "menu_open"), S(APP, "share_picker"),
        S(APP, "permission_picker"), S(APP, "share_confirm"), S(APP, "shared"),
        S(APP, "syncing", "wait", has_timeout=True), S(APP, "sync_done"), S(APP, "sync_error", "error"),
        S(APP, "publishing", "wait", has_timeout=True), S(APP, "published"), S(APP, "publish_failed", "error"),
    ],
    "transitions": [
        T(APP, "open_app", "start", "loading", entry=True, emits=emits("GET /notes")),
        T(APP, "notes_loaded", "loading", "notes_list", ui=False),
        T(APP, "load_error", "loading", "load_failed", ui=False),
        T(APP, "retry_load", "load_failed", "loading"),
        T(APP, "open_note", "notes_list", "viewing"),
        T(APP, "edit", "viewing", "editing"),
        T(APP, "save", "editing", "editing", emits=emits("PUT /notes/{id}"), writes=["notes"]),
        T(APP, "close_editor", "editing", "viewing"),
        T(APP, "back_to_list", "viewing", "notes_list"),
        T(APP, "delete_note", "viewing", "notes_list", event="delete"),
        T(APP, "open_menu", "viewing", "menu_open"),
        T(APP, "close_menu", "menu_open", "viewing"),
        T(APP, "choose_share", "menu_open", "share_picker"),
        T(APP, "pick_people", "share_picker", "permission_picker"),
        T(APP, "choose_permission", "permission_picker", "share_confirm"),
        T(APP, "confirm_share", "share_confirm", "shared"),
        T(APP, "share_done", "shared", "viewing"),
        T(APP, "sync_now", "notes_list", "syncing", emits=emits("POST /sync")),
        T(APP, "synced", "syncing", "sync_done", ui=False),
        T(APP, "dismiss", "sync_done", "notes_list"),
        T(APP, "sync_failed", "syncing", "sync_error", ui=False),
        T(APP, "publish", "viewing", "publishing", emits=emits("POST /notes/{id}/publish")),
        T(APP, "publish_ok", "publishing", "published", ui=False),
        T(APP, "publish_error", "publishing", "publish_failed", ui=False),
        T(APP, "retry_publish", "publish_failed", "publishing"),
        T(APP, "back_from_failure", "publish_failed", "viewing", event="back"),
        T(APP, "back_from_published", "published", "viewing", event="back"),
    ],
}

ITEMS = "items.length"
trash = {
    "id": "web.screens:Trash", "layer": "workflow", "kind": "ui", "name": "Trash", "long_lived": True,
    "initial": ["closed"],
    "states": [S(TRASH, "closed", "initial"), S(TRASH, "trash_list"), S(TRASH, "trash_empty"),
               S(TRASH, "confirm_empty")],
    "transitions": [
        T(TRASH, "open_empty", "closed", "trash_empty", event="open_trash", entry=True, guard="items.length === 0",
          guard_expr=[{"var": ITEMS, "op": "==", "value": 0}]),
        T(TRASH, "open_list", "closed", "trash_list", event="open_trash", entry=True, guard="items.length > 0",
          guard_expr=[{"var": ITEMS, "op": ">", "value": 0}]),
        T(TRASH, "restore_last", "trash_list", "trash_empty", event="restore", guard="items.length <= 1",
          guard_expr=[{"var": ITEMS, "op": "<=", "value": 1}]),
        T(TRASH, "restore_one", "trash_list", "trash_list", event="restore", guard="items.length > 1",
          guard_expr=[{"var": ITEMS, "op": ">", "value": 1}]),
        T(TRASH, "ask_purge", "trash_list", "confirm_empty", event="open_purge_dialog"),
        T(TRASH, "purge", "confirm_empty", "trash_empty"),
        T(TRASH, "keep", "confirm_empty", "trash_list", event="cancel"),
        T(TRASH, "close_list", "trash_list", "closed", event="close_trash"),
        T(TRASH, "close_empty", "trash_empty", "closed", event="close_trash"),
    ],
}


def call(tid, event, needle):
    return {"id": tid, "from": "idle", "to": "idle", "event": event, "channel": "http", "source": "observed",
            "confidence": "high", "can_fail": True, "failure_to": "failed", "propagates": True,
            "evidence": L(API, needle)}


api = {
    "id": "web.api:client", "layer": "code", "kind": "component", "name": "Notes service client", "long_lived": True,
    "initial": ["idle"],
    "states": [{"id": "idle", "kind": "initial", "evidence": L(API, "export async function loadNotes")},
               {"id": "failed", "kind": "error", "evidence": L(API, 'throw new Error("load failed")')}],
    "transitions": [
        call("load", "GET /notes", 'fetch("/notes")'),
        call("save", "PUT /notes/{id}", "method: \"PUT\""),
        call("sync", "POST /sync", 'fetch("/sync"'),
        call("publish", "POST /notes/{id}/publish", "/publish`"),
    ],
}

FRAGMENTS = {APP: ("screens", [app]), TRASH: ("screens", [trash]), API: ("api", [api])}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    for file, (component, machines) in FRAGMENTS.items():
        frag = {"schema": "statemap.fragment/1", "file": file,
                "sha256": hashlib.sha256((REPO / file).read_bytes()).hexdigest(), "language": "typescript",
                "extractor": "gold (hand-written)", "component": component, "machines": machines}
        name = file.replace("/", "__") + ".json"
        (OUT / name).write_text(json.dumps(frag, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
