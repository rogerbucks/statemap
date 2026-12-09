// The trash: deleted notes wait here until the person empties it.
type TrashScreen = "closed" | "trash_list" | "trash_empty" | "confirm_empty";

export function trash(screen: TrashScreen, action: string, items: string[]): TrashScreen {
  switch (action) {
    case "open_trash":
      return items.length === 0 ? "trash_empty" : "trash_list";
    case "restore":
      return items.length <= 1 ? "trash_empty" : "trash_list";
    case "open_purge_dialog":
      return "confirm_empty";
    case "purge":
      return "trash_empty";
    case "cancel":
      return "trash_list";
    case "close_trash":
      return "closed";
  }
  return screen;
}
