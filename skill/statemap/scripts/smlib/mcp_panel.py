"""The drawing panel's resource for the results MCP server (docs/plans/results-mcp.md, M3a): one self-contained HTML page.

MCP Apps facts below were checked on 12 Dec 2026 against the published sources:
- https://modelcontextprotocol.io/extensions/apps/overview
- https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx
What they say, as used here:
- the extension id is `io.modelcontextprotocol/ui`. A client that supports it advertises, in its initialize request,
  `capabilities.extensions["io.modelcontextprotocol/ui"].mimeTypes`, which must list `text/html;profile=mcp-app`;
- a tool names its panel with `_meta.ui.resourceUri` (a `ui://` URI) and says who may call it with
  `_meta.ui.visibility`, a list of "model" and/or "app" (the flat `_meta["ui/resourceUri"]` is deprecated);
- the panel is a resource with that MIME type, found through `resources/list` and `resources/read`; the read result's
  content carries `uri`, `mimeType`, `text` and an optional `_meta.ui` with `csp` (connectDomains, resourceDomains,
  frameDomains, baseUriDomains), `permissions` (camera, microphone, geolocation, clipboardWrite), `domain` and
  `prefersBorder`. This server declares no `csp` and no `permissions`;
- the panel and the chat window talk JSON-RPC 2.0 over postMessage: the panel sends the request `ui/initialize`
  (protocolVersion, appCapabilities, clientInfo), gets hostCapabilities, hostInfo and hostContext (which holds `theme`,
  "light" or "dark"), then sends the notification `ui/notifications/initialized`. The window then sends
  `ui/notifications/tool-input` (arguments) and `ui/notifications/tool-result` (a CallToolResult), and may send
  `ui/notifications/host-context-changed` and the request `ui/resource-teardown`. The panel reports its size with
  `ui/notifications/size-changed` (width, height in pixels).
The spec's examples disagree with its text about a few names and the protocol version (it shows 2026-01-26 and 2024-11-05);
the text is followed. None of this is proof of how a real chat window behaves: that is the plan's M3b manual run.

What the page holds: viewer.css, viewer.js (the drawing component the report ships) and panel.js (the bootstrap), all
inline, built from the installed files each time it is read. It loads nothing from the network. The data to draw is not in
it: it arrives in the tool result's structuredContent, which the model never sees.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import __version__
from .util import json_for_script

UI_EXTENSION = "io.modelcontextprotocol/ui"
MIME_TYPE = "text/html;profile=mcp-app"
RESOURCE_URI = "ui://statemap/finding-drawing"
RESOURCE_NAME = "statemap finding drawing"
RESOURCE_DESCRIPTION = "The drawing of one finding, shown inline. It draws what show_finding_drawing returns."

# What the page may do. The chat window's own policy still applies on top of this.
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
       "base-uri 'none'; form-action 'none'")

PANEL_CSS = (
    "*{box-sizing:border-box}html,body{margin:0;background:transparent;color:#202124;"
    "font:15px/1.55 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}"
    ".panel-note{margin:0;padding:12px;border:1px solid #DADCE0;border-radius:10px;background:#FAFAF9}"
    ".panel-fig{margin:0 0 12px}.panel-fig:last-child{margin:0}"
    # The caption stands on its own light ground, so it reads in a dark chat window too (the page's own ground is transparent).
    ".panel-cap{display:inline-block;margin:0 0 6px;padding:2px 10px;border:1px solid #DADCE0;border-radius:10px;"
    "background:#FAFAF9;color:#5F6368}"
    # The finding's words: the page's own size, on their own white ground (so they read in a dark window), colour only where it means
    # something: the severity pill (its own colour) and the green box for what to do. A place in the code is plain text, not a link.
    ".panel-card{margin:0 0 12px;padding:12px 14px;border:1px solid #DADCE0;border-radius:10px;background:#FFFFFF;color:#202124}"
    ".panel-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px}"
    ".panel-pill{display:inline-block;padding:1px 10px;border-radius:999px;background:#5F6368;color:#FFFFFF;font-weight:700}"
    ".panel-issue{font-weight:700;color:#5F6368}"
    ".panel-title{margin:6px 0 4px;font-size:17px;line-height:1.35;font-weight:700}"
    ".panel-sec{margin:10px 0 0}.panel-h{margin:0;font-size:15px;font-weight:700;color:#5F6368}.panel-p{margin:0}"
    ".panel-where{margin:0;padding:0;list-style:none}"
    ".panel-code{font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#202124;overflow-wrap:anywhere}"
    ".panel-todo{padding:8px 10px;border:1.6px dashed #0F6E56;border-radius:6px;background:#F1F8F5}.panel-todo .panel-h{color:#0F6E56}"
    ".panel-fold{margin:10px 0 0}.panel-sum{cursor:pointer;font-weight:700}"
    ".panel-dl{margin:6px 0 0}.panel-dt{font-weight:700;color:#5F6368}.panel-dd{margin:0 0 6px;overflow-wrap:anywhere}"
)


def client_supports_ui(params: Any) -> bool:
    """Did the client's initialize request advertise the UI extension with the panel MIME type?"""
    caps = params.get("capabilities") if isinstance(params, dict) else None
    ext = caps.get("extensions") if isinstance(caps, dict) else None
    entry = ext.get(UI_EXTENSION) if isinstance(ext, dict) else None
    mimes = entry.get("mimeTypes") if isinstance(entry, dict) else None
    return isinstance(mimes, list) and MIME_TYPE in mimes


def _inline(text: str) -> str:
    """Text for inside a script or style element: a closing tag in it would end the element early."""
    return text.replace("</script", "<\\/script").replace("</style", "<\\/style")


def build_html() -> str:
    """The whole panel as one HTML document, from the installed viewer and bootstrap files."""
    here = Path(__file__).parent
    css = (here / "viewer.css").read_text(encoding="utf-8")
    viewer = (here / "viewer.js").read_text(encoding="utf-8")
    boot = (here / "panel.js").read_text(encoding="utf-8")
    cfg = json_for_script({"schema": "statemap.panel/1", "version": __version__, "maxParts": 8, "maxChars": 400000,
                           "maxHeight": 1400, "maxSizeSends": 30})
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="generator" content="statemap"><title>statemap finding drawing</title>'
        f"<style>{_inline(PANEL_CSS + css)}</style></head><body>"
        '<main id="sm-app" aria-live="polite"><p class="panel-note">Waiting for the drawing.</p></main>'
        f'<script type="application/json" id="sm-panel">{cfg}</script>'
        f"<script>{_inline(viewer)}</script><script>{_inline(boot)}</script></body></html>\n"
    )


def resource_entry() -> dict[str, Any]:
    return {"uri": RESOURCE_URI, "name": RESOURCE_NAME, "title": RESOURCE_NAME, "description": RESOURCE_DESCRIPTION,
            "mimeType": MIME_TYPE}


def read_resource() -> dict[str, Any]:
    """The `resources/read` content for the panel. No `csp` domains and no `permissions` are declared."""
    return {"uri": RESOURCE_URI, "mimeType": MIME_TYPE, "text": build_html(), "_meta": {"ui": {"prefersBorder": False}}}
