"""A geometric check of the built-in drawing: the SVG picture a report shows with scripting off, and before the live
viewer builds. It reads the SVG as written, measures text the way the layout does (smlib/geom.py, on the generous
side: at least as wide as the page's font draws it), and lists every place the owner's drawing rules are broken:

- nothing overlaps anything it is not part of: stage boxes (with their problem ring), start dots, path numbers and
  blocks of path words keep at least 2px apart;
- a line touches only its own two stages and its own number: it never crosses another stage, a start dot, another
  path's number or anyone's words, and never runs on top of another line (moves between the same two stages share
  one stem at each end, and part between);
- a block of words sits beside its own line: clear of it, and no more than 16px from it;
- text stays inside its shape (a stage's name in its box, a number in its badge), and is never cut short with "…";
- everything is on the canvas.

Run it on a report:  python3 tests/fallback_geometry.py statemap.report.html
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skill/statemap/scripts"))

from smlib import geom  # noqa: E402

GAP = 2.0  # px between unrelated things, at the least
NEAR = 16.0  # px from a block of words to its own line, at most (room for its number between them)
SVG_RE = re.compile(r'<svg class="sm".*?</svg>', re.S)


def _f(e: ET.Element, k: str) -> float:
    return float(e.get(k, "0"))


def _text_box(e: ET.Element) -> geom.Box:
    bold = e.get("class") in ("en", "fl") or e.get("font-weight") in ("bold", "600", "700")  # as the page's style sheet draws them
    return geom.text_box(_f(e, "x"), _f(e, "y"), e.text or "", _f(e, "font-size") or 12, e.get("text-anchor", "start"), bold)


def _inside(inner: geom.Box, outer: geom.Box, slack: float = 0.5) -> bool:
    return inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack and inner[2] <= outer[2] + slack and inner[3] <= outer[3] + slack


def parts(svg: str) -> dict:
    root = ET.fromstring(svg)
    w, h = (float(v) for v in root.get("viewBox").split()[2:])
    out = {"w": w, "h": h, "boxes": [], "lines": {}, "ends": {}, "texts": [], "problems": []}
    for g in root.findall("g"):
        cls = (g.get("class") or "").split()
        texts = g.findall("text")
        out["texts"] += [t.text or "" for t in texts]
        if "node" in cls:
            sid = g.get("data-state")
            rects = g.findall("rect")
            main = (_f(rects[0], "x"), _f(rects[0], "y"), _f(rects[0], "x") + _f(rects[0], "width"), _f(rects[0], "y") + _f(rects[0], "height"))
            whole = geom.union([(_f(r, "x"), _f(r, "y"), _f(r, "x") + _f(r, "width"), _f(r, "y") + _f(r, "height")) for r in rects])
            out["boxes"].append((whole, ("s", sid), f"stage “{sid}”"))
            for t in texts:
                if not _inside(_text_box(t), main):
                    out["problems"].append(f"the words {t.text!r} run out of the box of stage “{sid}”")
        elif "start" in cls:
            c = g.find("circle")
            r = _f(c, "r")
            sid = g.get("data-state")
            out["boxes"].append(((_f(c, "cx") - r, _f(c, "cy") - r, _f(c, "cx") + r, _f(c, "cy") + r), ("start", sid),
                                 f"the start dot of “{sid}”"))
        elif "edge" in cls:
            n = g.get("data-n")
            out["lines"][n] = geom.path_points(g.find("path").get("d"))
            out["ends"][n] = {("s", g.get("data-f")), ("s", g.get("data-t"))}
            c = g.find("circle")
            if c is not None:
                r = _f(c, "r")
                badge = (_f(c, "cx") - r, _f(c, "cy") - r, _f(c, "cx") + r, _f(c, "cy") + r)
            else:
                b = g.find("rect")
                badge = (_f(b, "x"), _f(b, "y"), _f(b, "x") + _f(b, "width"), _f(b, "y") + _f(b, "height"))
            out["boxes"].append((badge, ("n", n), f"the number of path {n}"))
            for t in texts:
                tb = _text_box(t)
                if not _inside(tb, badge, 1.0):
                    out["problems"].append(f"the number {t.text!r} runs out of its badge")
                if abs((tb[0] + tb[2]) / 2 - (badge[0] + badge[2]) / 2) > 0.6:
                    out["problems"].append(f"the number {t.text!r} is off-centre in its badge")
        elif "elab" in cls:
            n = g.get("data-n")
            out["boxes"].append((geom.union([_text_box(t) for t in texts]), ("w", n), f"the words of path {n}"))
    return out


def problems(svg: str) -> list[str]:
    p = parts(svg)
    found = list(p["problems"])
    for t in p["texts"]:
        if "…" in t or "..." in t:
            found.append(f"the words {t!r} are cut short")
    boxes = p["boxes"]
    for i, (a, _, na) in enumerate(boxes):
        if a[0] < -0.5 or a[1] < -0.5 or a[2] > p["w"] + 0.5 or a[3] > p["h"] + 0.5:
            found.append(f"{na} is off the canvas")
        for b, _, nb in boxes[i + 1:]:
            if geom.box_gap(a, b) < GAP:
                found.append(f"{na} touches {nb}")
    for n, pts in p["lines"].items():
        if any(x < -0.5 or y < -0.5 or x > p["w"] + 0.5 or y > p["h"] + 0.5 for x, y in pts):
            found.append(f"path {n} runs off the canvas")
        for b, owner, name in boxes:
            if owner in p["ends"][n] or owner == ("n", n):
                continue
            dist = geom.line_box(pts, b)
            if dist < GAP:
                found.append(f"path {n}'s line {'runs on top of' if owner == ('w', n) else 'touches'} {name}")
            if owner == ("w", n) and dist > NEAR:
                found.append(f"the words of path {n} are {dist:.0f}px from their line (at most {NEAR:.0f})")
        for m, other in p["lines"].items():
            if m <= n or p["ends"][m] == p["ends"][n]:  # two moves between the same two stages share a stem at each end
                continue
            for a, b in zip(pts, pts[1:]):
                if any(geom.overlap_run(a, b, c, d) for c, d in zip(other, other[1:])):
                    found.append(f"paths {n} and {m} run on top of each other")
                    break
    return found


def report_problems(html_text: str) -> dict[int, list[str]]:
    """Every built-in drawing in a report, by its place in the page, with what is wrong with it."""
    out = {}
    for i, svg in enumerate(SVG_RE.findall(html_text)):
        ps = problems(svg)
        if ps:
            out[i] = ps
    return out


if __name__ == "__main__":
    text = Path(sys.argv[1]).read_text()
    svgs = SVG_RE.findall(text)
    bad = report_problems(text)
    for i, ps in bad.items():
        title = re.search(r"<title[^>]*>([^<]*)</title>", svgs[i]).group(1)
        print(f"drawing {i} ({title}):")
        for x in ps[:12]:
            print("  -", x)
    print(f"{len(svgs)} drawings, {len(bad)} with problems")
    sys.exit(1 if bad else 0)
