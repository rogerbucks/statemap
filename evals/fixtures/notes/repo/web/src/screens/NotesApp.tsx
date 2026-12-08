// The notes app: one screen state at a time.
import { loadNotes, saveNote, syncNotes, publishNote } from "../api";

type Screen =
  | "start"
  | "loading"
  | "load_failed"
  | "notes_list"
  | "viewing"
  | "editing"
  | "menu_open"
  | "share_picker"
  | "permission_picker"
  | "share_confirm"
  | "shared"
  | "syncing"
  | "sync_done"
  | "sync_error"
  | "publishing"
  | "published"
  | "publish_failed";

export function reducer(screen: Screen, action: string, ctx: any): Screen {
  switch (action) {
    case "open_app":
      loadNotes().then(ctx.loaded, ctx.loadError);
      return "loading";
    case "notes_loaded":
      return "notes_list";
    case "load_error":
      return "load_failed";
    case "retry_load":
      return "loading";
    case "open_note":
      return "viewing";
    case "edit":
      return "editing";
    case "save":
      saveNote(ctx.id, ctx.body); // fire and forget: no spinner, no error, no "saved"
      return "editing";
    case "close_editor":
      return "viewing";
    case "back_to_list":
      return "notes_list";
    case "delete":
      ctx.remove(ctx.id); // gone at once: no confirm, no undo
      return "notes_list";
    case "open_menu":
      return "menu_open";
    case "close_menu":
      return "viewing";
    case "choose_share":
      return "share_picker";
    case "pick_people":
      return "permission_picker";
    case "choose_permission":
      return "share_confirm";
    case "confirm_share":
      return "shared";
    case "share_done":
      return "viewing";
    case "sync_now":
      syncNotes().then(ctx.synced, ctx.syncFailed);
      return "syncing";
    case "synced":
      return "sync_done";
    case "dismiss":
      return "notes_list";
    case "sync_failed":
      return "sync_error"; // and there it stays
    case "publish":
      publishNote(ctx.id).then(ctx.published, ctx.publishFailed);
      return "publishing";
    case "publish_ok":
      return "published";
    case "publish_error":
      return "publish_failed";
    case "retry_publish":
      return "publishing";
    case "back":
      return "viewing";
  }
  return screen;
}
