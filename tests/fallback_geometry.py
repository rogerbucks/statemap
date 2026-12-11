"""A geometric check of the built-in drawing: the SVG picture a report shows with scripting off, and before the live
viewer builds. It reads the SVG as written, measures text the way the layout does (smlib/geom.py, on the generous
side: at least as wide as the page's font draws it), and lists every place the owner's drawing rules are broken:

- nothing overlaps anything it is not part of: stage boxes (rounded, corner-aware, with their problem ring), start
  dots, path numbers and blocks of path words keep at least 2px apart;
- a line begins and ends on the outline of its stages (within 2.5px, corner-aware: never short of it, never inside);
- a line touches only its own two stages and its own number: it never crosses another stage, a start dot, another
  path's number or anyone's words, and never runs on top of another line (moves between the same two stages share
  one stem at each end, and part between);
- a block of words sits beside its own line: clear of it, and no more than 16px from it;
- text stays inside its shape (a stage's name inside its rounded box, a number in its badge), and is never cut short
  with "…"; a stage's name is on at most 3 lines; a stage is at least 104 x 40 with corner radius 14, and a finishing
  stage has a second outline inset 4 with radius 10;
- everything is on the canvas.

Run it on a report:  python3 tests/fallback_geometry.py statemap.report.html
"""

from __future__ import annotations

import math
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


def _core(r: tuple) -> geom.Box:
    """A rounded box (x0, y0, x1, y1, radius) is its straight-sided core grown by the radius all round."""
    rad = _rad(r)
    return (r[0] + rad, r[1] + rad, r[2] - rad, r[3] - rad)


def _rad(r: tuple) -> float:
    return min(r[4], (r[2] - r[0]) / 2, (r[3] - r[1]) / 2)


def _signed(r: tuple, x: float, y: float) -> float:
    """Distance from a point to a rounded box's outline: negative inside, positive outside."""
    c, rad = _core(r), _rad(r)
    dx, dy = max(c[0] - x, 0, x - c[2]), max(c[1] - y, 0, y - c[3])
    if dx or dy:
        return math.hypot(dx, dy) - rad
    return -rad - min(x - c[0], c[2] - x, y - c[1], c[3] - y)


def _gap(a, b) -> float:
    """The gap between two things, each a plain box or a rounded one (x0, y0, x1, y1, radius)."""
    if len(a) == 5 and len(b) == 5:
        return geom.box_gap(_core(a), _core(b)) - _rad(a) - _rad(b)
    if len(a) == 5:
        a, b = b, a
    if len(b) == 5:
        return geom.box_gap(a, _core(b)) - _rad(b)
    return geom.box_gap(a, b)


def _line_gap(pts, b) -> float:
    if len(b) != 5:
        return geom.line_box(pts, b)
    d = geom.line_box(pts, _core(b))
    return -1.0 if d < 0 else d - _rad(b)


def parts(svg: str) -> dict:
    root = ET.fromstring(svg)
    w, h = (float(v) for v in root.get("viewBox").split()[2:])
    out = {"w": w, "h": h, "boxes": [], "lines": {}, "ends": {}, "texts": [], "problems": [], "stages": {}, "ft": {}}
    for g in root.findall("g"):
        cls = (g.get("class") or "").split()
        texts = g.findall("text")
        out["texts"] += [t.text or "" for t in texts]
        if "node" in cls:
            sid = g.get("data-state")
            rects = g.findall("rect")
            r0 = rects[0]
            main = (_f(r0, "x"), _f(r0, "y"), _f(r0, "x") + _f(r0, "width"), _f(r0, "y") + _f(r0, "height"), _f(r0, "rx"))
            ring = [r for r in rects if "sev-ring" in (r.get("class") or "")]
            rr = ring[0] if ring else r0
            whole = (_f(rr, "x"), _f(rr, "y"), _f(rr, "x") + _f(rr, "width"), _f(rr, "y") + _f(rr, "height"), _f(rr, "rx"))
            out["boxes"].append((whole, ("s", sid), f"stage “{sid}”"))
            out["stages"][sid] = whole
            if abs(main[4] - min(14.0, (main[3] - main[1]) / 2)) > 0.01:
                out["problems"].append(f"stage “{sid}” does not have rounded corners of radius 14")
            for r in rects:
                if r is r0 or "sev-ring" in (r.get("class") or ""):
                    continue  # a finishing stage's second outline: inset 4, corner radius 10
                if abs(_f(r, "x") - main[0] - 4) > 0.1 or abs(_f(r, "rx") - min(10.0, _f(r, "height") / 2)) > 0.01:
                    out["problems"].append(f"the second outline of stage “{sid}” is not inset 4 with radius 10")
            named = [t for t in texts if "nl" in (t.get("class") or "").split()]
            if len(named) > 3:
                out["problems"].append(f"the name of stage “{sid}” is on {len(named)} lines (at most 3)")
            if main[2] - main[0] < 104 - 0.01 or main[3] - main[1] < 40 - 0.01:
                out["problems"].append(f"stage “{sid}” is smaller than 104 x 40")
            for t in texts:
                tb = _text_box(t)
                if any(_signed(main, x, y) > -0.5 for x, y in ((tb[0], tb[1]), (tb[2], tb[1]), (tb[0], tb[3]), (tb[2], tb[3]))):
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
            out["ft"][n] = (g.get("data-f"), g.get("data-t"))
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
        elif "note" in cls:  # a note on a path: its words in a frame, or a square numbered marker; both beside their own line
            n = g.get("data-n")
            r = g.find(".//rect")
            box = (_f(r, "x"), _f(r, "y"), _f(r, "x") + _f(r, "width"), _f(r, "y") + _f(r, "height"))
            out["boxes"].append((box, ("m", n), f"the {cls[-1]} note on path {n}"))
            words = list(g.iter("text"))
            out["texts"] += [t.text or "" for t in words]
            for t in words:
                if not _inside(_text_box(t), box, 1.0):
                    out["problems"].append(f"the note {t.text!r} runs out of its frame")
                if cls[-1] == "text" and len(t.text or "") > 24:
                    out["problems"].append(f"the note {t.text!r} is longer than 24 characters")
                if cls[-1] == "marker" and not re.fullmatch(r"N\d+", t.text or ""):
                    out["problems"].append(f"the marker {t.text!r} is not numbered N1, N2 ...")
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
            if _gap(a, b) < GAP:
                found.append(f"{na} touches {nb}")
    for n, pts in p["lines"].items():
        if any(x < -0.5 or y < -0.5 or x > p["w"] + 0.5 or y > p["h"] + 0.5 for x, y in pts):
            found.append(f"path {n} runs off the canvas")
        for sid_, pt in zip(p["ft"][n], (pts[0], pts[-1])):  # a line begins and ends on the outline of its stages
            st = p["stages"].get(sid_)
            if st is not None and abs(_signed(st, *pt)) > 2.5:
                found.append(f"path {n} does not meet the outline of stage “{sid_}” ({_signed(st, *pt):+.1f}px)")
        for b, owner, name in boxes:
            if owner in p["ends"][n] or owner == ("n", n):
                continue
            dist = _line_gap(pts, b)
            if dist < GAP:
                found.append(f"path {n}'s line {'runs on top of' if owner == ('w', n) else 'touches'} {name}")
            if owner in (("w", n), ("m", n)) and dist > NEAR:
                found.append(f"the {'words' if owner[0] == 'w' else 'note'} of path {n} are {dist:.0f}px from their line (at most {NEAR:.0f})")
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
