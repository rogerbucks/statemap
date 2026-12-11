"""Plain geometry for the built-in drawing (the picture shown with scripting off and before the live viewer builds).

The layout and the test that checks it measure text the same way, from here, and on the generous side: each
character's width comes from a table that is at least as wide as Helvetica and as the system sans-serif the page
uses, bold apart, and a line of text reaches ASC above its baseline and DESC below it. Text is
wrapped at a width, never cut.
"""

from __future__ import annotations

import math

# Each character's width, in thousandths of the font size: the wider of Helvetica and the system sans-serif the page
# uses, measured at 9 to 13px (where it is drawn wider and spaced more than at large sizes), so the estimate holds for
# either; bold has its own table. Anything not listed (a curly quote, the problem triangle, a letter with an accent)
# counts as a whole em.
_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz !"#$%&\'()*+,-./0123456789:;<=>?@[\\]^_`{|}~'
_W = dict(zip(_CHARS, (693, 676, 735, 746, 667, 611, 778, 761, 287, 557, 678, 587, 893, 761, 791, 667, 791, 722, 667, 653, 756,
                   693, 987, 698, 674, 681, 571, 633, 579, 633, 590, 381, 628, 607, 266, 266, 562, 272, 889, 603, 610, 629,
                   628, 410, 533, 382, 603, 561, 793, 543, 562, 558, 300, 330, 497, 649, 649, 944, 730, 316, 401, 401, 491,
                   649, 316, 491, 316, 324, 649, 556, 623, 646, 663, 637, 656, 608, 658, 656, 316, 316, 649, 649, 649, 556,
                   1015, 401, 324, 401, 649, 564, 519, 401, 278, 401, 649)))
_WB = dict(zip(_CHARS, (751, 720, 780, 780, 720, 660, 840, 802, 337, 620, 729, 614, 926, 787, 840, 720, 840, 780, 720, 679, 780,
                    740, 1028, 749, 727, 695, 609, 670, 606, 670, 620, 432, 665, 651, 306, 306, 621, 314, 951, 646, 639,
                    666, 667, 459, 576, 436, 646, 602, 866, 600, 616, 585, 300, 375, 588, 690, 690, 1055, 764, 367, 448,
                    448, 503, 690, 367, 503, 367, 354, 704, 600, 662, 688, 706, 683, 703, 643, 713, 703, 367, 367, 690, 690,
                    690, 600, 1096, 448, 354, 448, 690, 608, 519, 448, 318, 448, 690)))
WIDTH_OTHER = 1000
MARGIN = 1.05  # and a twentieth more, for a system font a little wider than either
ASC, DESC = 0.8, 0.25  # how far a line reaches above and below its baseline, as a share of the font size

Box = tuple[float, float, float, float]  # x0, y0, x1, y1
Pt = tuple[float, float]


def text_w(s: str, size: float, bold: bool = False) -> float:
    """How wide a line of text is drawn, at the most."""
    table = _WB if bold else _W
    return sum(table.get(c, WIDTH_OTHER) for c in s) / 1000 * size * MARGIN


def wrap(text: str, max_chars: int) -> list[str]:
    """Words into lines of at most max_chars where it can; a word longer than that keeps a line to itself, whole."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    if cur:
        lines.append(cur)
    return lines or [""]


def wrap_px(text: str, max_w: float, size: float, bold: bool = False) -> list[str]:
    """Words into lines no wider than max_w pixels where it can. A word is kept whole unless it alone is wider than
    max_w, and then it is broken into pieces that fit (never cut short with an ellipsis)."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        while text_w(word, size, bold) > max_w and len(word) > 1:
            if cur:
                lines.append(cur)
                cur = ""
            k = len(word) - 1
            while k > 1 and text_w(word[:k], size, bold) > max_w:
                k -= 1
            lines.append(word[:k])
            word = word[k:]
        trial = f"{cur} {word}" if cur else word
        if cur and text_w(trial, size, bold) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def text_box(x: float, y: float, s: str, size: float, anchor: str = "start", bold: bool = False) -> Box:
    """The box one line of text takes, from its x, its baseline y and how it is anchored."""
    w = text_w(s, size, bold)
    x0 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
    return (x0, y - ASC * size, x0 + w, y + DESC * size)


def union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def grow(b: Box, d: float) -> Box:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def box_gap(a: Box, b: Box) -> float:
    """Distance between two boxes; negative when they overlap."""
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx < 0 and dy < 0:
        return max(dx, dy)
    return math.hypot(max(dx, 0), max(dy, 0))


def seg_point(p: Pt, q: Pt, x: float, y: float) -> float:
    dx, dy = q[0] - p[0], q[1] - p[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((x - p[0]) * dx + (y - p[1]) * dy) / ll))
    return math.hypot(p[0] + t * dx - x, p[1] + t * dy - y)


def _seg_seg(p: Pt, q: Pt, a: Pt, b: Pt) -> bool:
    def orient(u, v, w):
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    d1, d2, d3, d4 = orient(a, b, p), orient(a, b, q), orient(p, q, a), orient(p, q, b)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def seg_box(p: Pt, q: Pt, r: Box) -> float:
    """Distance from a line segment to a box; negative (-1) when the segment enters it."""
    inside = lambda x, y: r[0] < x < r[2] and r[1] < y < r[3]  # noqa: E731
    if inside(*p) or inside(*q):
        return -1.0
    corners = [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
    sides = list(zip(corners, corners[1:] + corners[:1]))
    if any(_seg_seg(p, q, a, b) for a, b in sides):
        return -1.0
    return min([seg_point(p, q, c[0], c[1]) for c in corners] + [seg_point(a, b, p[0], p[1]) for a, b in sides]
               + [seg_point(a, b, q[0], q[1]) for a, b in sides])


def line_box(pts: list[Pt], r: Box) -> float:
    return min(seg_box(p, q, r) for p, q in zip(pts, pts[1:])) if len(pts) > 1 else math.inf


def bezier(p0: Pt, p1: Pt, p2: Pt, p3: Pt, steps: int = 16) -> list[Pt]:
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def path_points(d: str) -> list[Pt]:
    """The points of an SVG path made of absolute M, L, H, V and C commands, curves flattened."""
    toks = d.replace(",", " ").split()
    pts: list[Pt] = []
    i, cmd = 0, ""
    x = y = 0.0
    while i < len(toks):
        tk = toks[i]
        if tk[0].isalpha():
            cmd, tk = tk[0], tk[1:]
            if not tk:
                i += 1
                continue
            toks[i] = tk
        if cmd in "ML":
            x, y = float(toks[i]), float(toks[i + 1])
            pts.append((x, y))
            i += 2
        elif cmd == "H":
            x = float(toks[i])
            pts.append((x, y))
            i += 1
        elif cmd == "V":
            y = float(toks[i])
            pts.append((x, y))
            i += 1
        elif cmd == "C":
            c = [float(v) for v in toks[i:i + 6]]
            pts.extend(bezier((x, y), (c[0], c[1]), (c[2], c[3]), (c[4], c[5])))
            x, y = c[4], c[5]
            i += 6
        else:
            raise ValueError(f"path command {cmd!r} is not drawn by the built-in drawing")
    return pts


def length(pts: list[Pt]) -> float:
    return sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:]))


def at(pts: list[Pt], f: float) -> tuple[Pt, Pt]:
    """The point a share f of the way along a line, and the direction of the line there."""
    total = length(pts)
    goal = total * f
    run = 0.0
    for p, q in zip(pts, pts[1:]):
        seg = math.hypot(q[0] - p[0], q[1] - p[1])
        if seg and run + seg >= goal:
            t = (goal - run) / seg
            return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])), ((q[0] - p[0]) / seg, (q[1] - p[1]) / seg)
        run += seg
    return pts[-1], (1.0, 0.0)


def overlap_run(p: Pt, q: Pt, a: Pt, b: Pt, near: float = 2.0) -> bool:
    """True when two level (or two upright) segments lie on top of each other for more than a point."""
    if p[1] == q[1] and a[1] == b[1] and abs(p[1] - a[1]) < near:
        lo, hi = max(min(p[0], q[0]), min(a[0], b[0])), min(max(p[0], q[0]), max(a[0], b[0]))
        return hi - lo > near
    if p[0] == q[0] and a[0] == b[0] and abs(p[0] - a[0]) < near:
        lo, hi = max(min(p[1], q[1]), min(a[1], b[1])), min(max(p[1], q[1]), max(a[1], b[1]))
        return hi - lo > near
    return False


def line_hits(pts: list[Pt], r: Box) -> bool:
    """True when a line enters a box (a quick test first: most segments are nowhere near it)."""
    for p, q in zip(pts, pts[1:]):
        if max(p[0], q[0]) < r[0] or min(p[0], q[0]) > r[2] or max(p[1], q[1]) < r[1] or min(p[1], q[1]) > r[3]:
            continue
        if seg_box(p, q, r) < 0:
            return True
    return False
