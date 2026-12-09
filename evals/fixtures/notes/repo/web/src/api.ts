// Thin client for the notes service. Every call can fail: the caller shows the error.
export async function loadNotes() {
  const res = await fetch("/notes");
  if (!res.ok) throw new Error("load failed");
  return res.json();
}

export async function saveNote(id: string, body: string) {
  const res = await fetch(`/notes/${id}`, { method: "PUT", body });
  if (!res.ok) throw new Error("save failed");
}

export async function syncNotes() {
  const res = await fetch("/sync", { method: "POST" });
  if (!res.ok) throw new Error("sync failed");
}

export async function publishNote(id: string) {
  const res = await fetch(`/notes/${id}/publish`, { method: "POST" });
  if (!res.ok) throw new Error("publish failed");
}
