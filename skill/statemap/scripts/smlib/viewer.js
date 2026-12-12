/* statemap state machine viewer.
   A layered drawing made for state machines. Stages are filled rounded boxes with their names inside; each path is its
   own line with its words beside it, always reading level: left to right in a gap the line leaves for them, top to
   bottom just beside the upright line, its number next to the line and its words running away from it; dark boxes stand for parts whose
   inside is not drawn here (an outside system, a sub-process drawn elsewhere, code the review did not read). A path
   that can happen from any stage starts at a small dashed ring beside the stage it leads to; where a path can fail,
   a quiet dashed line goes to the stage a failure leads to.
   Nothing is drawn over a stage, a box or another path's words. Controls for small and large machines, each an icon
   with its name (words beside it on request): fit, zoom, pan, 1:1, direction, words or numbers only, find a stage,
   focus on a stage, show the flow step by step, full screen, copy as a picture, and a map docked in a corner, as tall
   as the map itself.
   On a phone the controls fold into one button. Choices (labels shown, the map's size) stay in this browser only.
   No outside code; the page reads without it (each drawing keeps a plain fallback underneath).
   Colour means something or it is grey: problems red to amber, the path being followed blue, everything else neutral.
   Stages are pale rounded boxes with a dark blue-grey outline and dark names: the outline turns blue, and thicker, on the stage
   being followed or focused, so it stands out from every other stage. */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var C = {
    state: '#E6ECF7', stateLine: '#2B3A67', stateText: '#1B2547', text: '#202124', line: '#5F6368', quiet: '#C4C7CC', quietText: '#80868B',
    quietFill: '#E8EAED', quietStateText: '#5F6368', focus: '#1A56DB', start: '#202124', ground: '#FAFAF9',
    bbox: '#3C4043', bboxText: '#FFFFFF', bboxPurpose: '#E8EAED', kindText: '#5F6368', linkText: '#5F6368',
    sev: { critical: '#B3261E', high: '#C2410C', medium: '#9A5B00', low: '#5F6368', info: '#6E7378' }
  };
  var SEV_RANK = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };
  // Path words: at most about 200px wide, on at most three lines, with a small pad either side of the gap. Top to bottom
  // they sit beside their upright line, LGAP clear of it, and wrap narrower (LABEL_MAX_TB) than left to right.
  // Words always read level: they are never turned.
  var LABEL_MAX = 200, LABEL_MAX_TB = 160, LINES_TB = 4, LPAD = 6, LFS = 12, LLH = 15, BADGE = 18, LGAP = 3;
  // Stages are rounded boxes: up to three centred lines, wrapped between STAGE_WRAP_MIN and STAGE_WRAP_MAX px of text,
  // PAD_X either side and PAD_Y above and below, never under STAGE_MIN_W x STAGE_MIN_H. A finishing stage has a second
  // outline END_INSET inside the first (corner radius END_RADIUS); a problem has one RING_GAP outside it.
  // A DEVIATION from the sizes above, shared with nobody: where a stage's lines cannot meet level (a step of a few px
  // that reads as a mistake), layout() makes that stage up to JOG_GROW_MAX px taller (wider across the flow), in steps
  // of 8, and may move a stage that has a single line so its port lines up. The no-script fallback drawing does not do
  // this, so its boxes can be shorter than the live ones by up to that much; the names still fit either way.
  var FS = 12.5, LINE_H = 16, RING_GAP = 4, PORT = 11;
  var STAGE_RADIUS = 14, PAD_X = 14, PAD_Y = 10, STAGE_MIN_W = 104, STAGE_MIN_H = 40, STAGE_WRAP_MIN = 96, STAGE_WRAP_MAX = 200;
  var END_INSET = 4, END_RADIUS = 10, JOG_GROW_MAX = 48;
  // Dark boxes: the kind word above the box, the name, then a short purpose.
  var TAB = 16, KFS = 10.5, NAME_MAX = 200, PURPOSE_MAX = 230, BPAD_X = 12, BPAD_Y = 9;
  var KIND_WORD = { outside: 'outside system', sub: 'sub-process', unread: 'not read' };
  // A path that can happen from any stage starts at a small dashed ring of its own beside the stage it leads to, with
  // these words by it: a marker, not a stage. One per stage such paths lead to.
  var ANY_WORDS = 'from any stage', ANY_R = 7, ANY_FS = 11, ANY_GAP = 4;
  function anyId(t) { return '\u0000any:' + t; }
  var measureCtx = null, FONT = 'system-ui, sans-serif';

  /* ---------- text ---------- */
  function measure(text, size, weight) {
    if (!measureCtx) { measureCtx = document.createElement('canvas').getContext('2d'); }
    measureCtx.font = (weight || 400) + ' ' + size + 'px ' + FONT;
    return measureCtx.measureText(text).width;
  }
  // Words onto lines no wider than `max`; the first line leaves `indent` free (for a tag in front of it).
  function wrap(text, max, size, weight, indent) {
    indent = indent || 0;
    var words = String(text).split(/\s+/).filter(Boolean), lines = [], cur = '';
    words.forEach(function (w) {
      var t = cur ? cur + ' ' + w : w, room = lines.length ? max : max - indent;
      // A first word too long to follow the tag on its line, though it fits a whole line, starts the next one whole.
      if (!cur && !lines.length && indent && measure(w, size, weight) > room && measure(w, size, weight) <= max) { lines.push(''); }
      if (measure(t, size, weight) <= room || !cur) { cur = t; } else { lines.push(cur); cur = w; }
    });
    if (cur) { lines.push(cur); }
    var out = [];
    lines.forEach(function (l) {  // a single word longer than the line is broken, never cut off
      var room = out.length ? max : max - indent;
      if (measure(l, size, weight) <= room) { out.push(l); return; }
      var part = '';
      for (var i = 0; i < l.length; i++) {
        if (measure(part + l[i], size, weight) > (out.length ? max : max - indent) && part) { out.push(part); part = ''; }
        part += l[i];
      }
      out.push(part);
    });
    return out;
  }
  function widest(lines, size, weight) {
    return lines.reduce(function (m, l) { return Math.max(m, measure(l, size, weight)); }, 0);
  }
  function listN(ns) { return ns.length === 1 ? String(ns[0]) : ns.slice(0, -1).join(', ') + ' and ' + ns[ns.length - 1]; }

  /* ---------- shapes ---------- */
  // Where the outline of a rounded box (or a circle: radius equal to both half-sizes) stands: `a` is its half-size on the
  // axis asked about, `b` its half-size on the other axis, `r` its corner radius, `d` the offset along the other axis.
  function outline(a, b, r, d) {
    d = Math.abs(d);
    if (d >= b) { return a - r; }
    var flat = b - r;
    if (d <= flat) { return a; }
    var k = d - flat;
    return a - r + Math.sqrt(Math.max(0, r * r - k * k));
  }
  // The box that holds a stage's name: the name on as few lines as it can, at most three, wrapped between
  // STAGE_WRAP_MIN and STAGE_WRAP_MAX px of text, then the smallest area. Words are never broken unless one alone is
  // wider than the widest line; never cut.
  function stageFit(name) {
    var best = null, w, seen = dict();  // keyed by the names' own words: dict() has no inherited keys ("constructor")
    var word = widest(String(name).split(/\s+/), FS, 600);
    function size(ls) {
      var tw = Math.ceil(widest(ls, FS, 600));
      return { lines: ls, bw: Math.max(STAGE_MIN_W, tw + 2 * PAD_X), bh: Math.max(STAGE_MIN_H, ls.length * LINE_H + 2 * PAD_Y) };
    }
    function consider(ls) {
      var key = ls.join('\n');
      if (ls.length > 3 || seen[key]) { return; }
      seen[key] = true;
      var c = size(ls);
      c.area = c.bw * c.bh;
      if (!best || c.lines.length < best.lines.length || (c.lines.length === best.lines.length && c.area < best.area - 0.5)) { best = c; }
    }
    for (w = STAGE_WRAP_MIN; w <= STAGE_WRAP_MAX; w += 2) { consider(wrap(name, Math.max(w, Math.min(Math.ceil(word), STAGE_WRAP_MAX)), FS, 600)); }
    for (w = STAGE_WRAP_MAX + 40; !best; w += 40) { consider(wrap(name, w, FS, 600)); }  // far too long: widen until three lines hold it
    return best;
  }
  // A stage's sizes from its body (bw x bh): the outer outline stands `pad` outside it where a problem ring is drawn.
  function stageSize(it) {
    it.rad = Math.min(STAGE_RADIUS, it.bh / 2);
    it.pad = it.sev ? RING_GAP + 1.5 : 0;
    it.hw = it.bw / 2 + it.pad; it.hh = it.bh / 2 + it.pad; it.orad = it.rad + it.pad;
    it.w = 2 * it.hw; it.h = 2 * it.hh;
    return it;
  }
  function badgeW(n) { var k = String(n).length; return k > 1 ? 10 + 7 * k : BADGE; }
  // A label block is lu wide and lv tall, always level on screen (it is never turned).
  function sized(lab) { lab.w = lab.lu; lab.h = lab.lv; return lab; }
  function wordLabel(e, max, most) {  // one path: its number, then its words on at most `most` lines (three by default)
    var bw = badgeW(e.n), tag = e.sev ? '▲ ' + String(e.sev).toUpperCase() : '';
    var tagW = tag ? Math.ceil(measure(tag, 10, 700)) + 5 : 0;
    var room = (max || LABEL_MAX) - 2 * LPAD - bw - 6, lines = wrap(e.label || '', room, LFS, 400, tagW);
    most = most || 3;
    // Wording is never cut: it wraps, and a long one gets a little wider so it stays at `most` lines or fewer.
    // A narrower wrap may widen further, up to the same widest block as the wider one.
    var limit = LABEL_MAX - 2 * LPAD - bw - 6 + 200;
    for (var wide = room + 40; lines.length > most && wide < limit + 40; wide += 40) { lines = wrap(e.label || '', Math.min(wide, limit), LFS, 400, tagW); }
    if (!lines.length && tag) { lines = ['']; }
    var tw = lines.reduce(function (m, l, i) { return Math.max(m, measure(l, LFS, 400) + (i ? 0 : tagW)); }, 0);
    var h = Math.max(BADGE, lines.length * LLH + 3);
    var row = { e: e, text: lines, tag: tag, tagW: tagW, bw: bw, x: LPAD, y: 2, h: h };
    return { rows: [row], lu: Math.ceil(LPAD + bw + (tw ? 6 + tw : 0) + LPAD), lv: h + 4 };
  }
  function numberLabel(list) {  // numbers only: badges side by side, onto a new row past the label length
    var rows = [], x = LPAD, line = 0, w = 0;
    list.forEach(function (e) {
      var bw = badgeW(e.n);
      if (x + bw + LPAD > LABEL_MAX && x > LPAD) { line++; x = LPAD; }
      rows.push({ e: e, text: [], tag: '', tagW: 0, bw: bw, x: x, y: 2 + line * (BADGE + 4), h: BADGE });
      x += bw + 4; w = Math.max(w, x - 4 + LPAD);
    });
    return { rows: rows, lu: Math.ceil(w), lv: (line + 1) * (BADGE + 4) };
  }
  // Where a row's number sits and where each line of its words starts. A mirrored block (beside an arc, on the arc's far
  // side from where words begin) has its numbers at its right-hand end and its words ending just before them; `near`
  // puts the number at the row's end or start rather than its middle, so it is level with the arc it belongs to.
  function rowGeom(row, lab) {
    var by = lab.near === 'end' ? row.y + row.h - BADGE : lab.near === 'start' ? row.y : row.y + (row.h - BADGE) / 2;
    if (!lab.mirror) {
      return { bx: row.x, by: by, tx: row.text.map(function () { return row.x + row.bw + 6; }) };
    }
    var bx = lab.lu - row.x - row.bw;
    return { bx: bx, by: by, tx: row.text.map(function (ln, i) { return bx - 6 - measure(ln, LFS, 400) - (i ? 0 : row.tagW || 0); }) };
  }
  function stackLabels(labs) {  // several paths' words in one block, one row each
    var y = 2, lu = 0, rows = [];
    labs.forEach(function (l) {
      l.rows.forEach(function (r) { r.y = y; rows.push(r); y += r.h + 4; });
      lu = Math.max(lu, l.lu);
    });
    return { rows: rows, lu: lu, lv: y };
  }
  function linkLabel(words, max) {  // the words on a line to a dark box, or where a path can fail
    var lines = wrap(words, (max || LABEL_MAX) - 2 * LPAD, LFS, 400), h = lines.length * LLH + 3;
    return { rows: [{ link: true, text: lines, x: LPAD, y: 2, h: h, bw: 0 }],
             lu: Math.ceil(widest(lines, LFS, 400) + 2 * LPAD), lv: h + 4 };
  }
  function bboxItem(bx, id, idx) {
    var name = wrap(bx.name || '', NAME_MAX, 13, 600), purpose = wrap(bx.purpose || '', PURPOSE_MAX, 11.5, 400);
    var kind = KIND_WORD[bx.kind] || String(bx.kind || ''), kw = Math.ceil(measure(kind, KFS, 600));
    var rw = Math.ceil(Math.max(120, kw + 48, widest(name, 13, 600) + 2 * BPAD_X, widest(purpose, 11.5, 400) + 2 * BPAD_X));
    var rh = Math.ceil(name.length * 17 + purpose.length * 15 + 2 * BPAD_Y);
    return { id: id, idx: idx, kind: 'bbox', box: bx, name: name, purpose: purpose, kindWord: kind, kindW: kw,
             rw: rw, rh: rh, w: rw, h: rh + 2 * TAB, ringH: 0 };
  }

  /* ---------- layout ---------- */
  // Ids come from the code under review, so tables keyed by them must not inherit anything ("constructor", "__proto__").
  function dict() { return Object.create(null); }
  // Items are circles, boxes and points along long paths. Ranks run along the main axis (u); order within a rank across it (v).
  // Lines that cross at right angles, away from their ends: the number the drawing reports.
  function crossCount(lines) {
    var segs = [];
    lines.forEach(function (pts, li) {
      for (var i = 0; i + 1 < pts.length; i++) { segs.push({ li: li, p: pts[i], q: pts[i + 1], lev: Math.abs(pts[i][1] - pts[i + 1][1]) < 0.6 }); }
    });
    var n = 0;
    for (var a = 0; a < segs.length; a++) {
      for (var b = a + 1; b < segs.length; b++) {
        var x = segs[a], y = segs[b];
        if (x.li === y.li || x.lev === y.lev) { continue; }
        var h = x.lev ? x : y, v = x.lev ? y : x, cx = v.p[0], cy = h.p[1];
        if (Math.min(h.p[0], h.q[0]) + 1 < cx && cx < Math.max(h.p[0], h.q[0]) - 1 &&
            Math.min(v.p[1], v.q[1]) + 1 < cy && cy < Math.max(v.p[1], v.q[1]) - 1) { n++; }
      }
    }
    return n;
  }
  /* ---------- a note beside a line ----------
     A few words drawn beside the line of one path while a flow is on its step, such as "no admin check here": in clear
     space, NOTE_GAP from its own line, at least NOTE_CLEAR from every other line, stage, box and word block, and on the
     canvas. Where no such place exists it is not drawn: the words are in the step bar anyway. Pure, for the tests. */
  var NOTE_FS = 11, NOTE_PAD = 5, NOTE_H = 17, NOTE_GAP = 4, NOTE_CLEAR = 3, NOTE_REACH = 10;
  /* A note is at most NOTE_MAX characters (the same limit the report's checker holds the writers to). Longer, or with no
     clear space for its words, a small square marker numbered N1, N2 ... stands for it instead, MARKER_W wide. The whole
     note is in the step's account, which the marker opens. */
  var NOTE_MAX = 24, MARKER_W = 28;
  function rectGap(a, b) {
    var dx = Math.max(a.x - (b.x + b.w), b.x - (a.x + a.w)), dy = Math.max(a.y - (b.y + b.h), b.y - (a.y + a.h));
    if (dx < 0 && dy < 0) { return Math.max(dx, dy); }
    return Math.sqrt(Math.max(dx, 0) * Math.max(dx, 0) + Math.max(dy, 0) * Math.max(dy, 0));
  }
  function segBox(p, q) { return { x: Math.min(p[0], q[0]), y: Math.min(p[1], q[1]), w: Math.abs(p[0] - q[0]), h: Math.abs(p[1] - q[1]) }; }
  function notePlace(L, n, w, h, frame) {
    var own = [], others = [], blocks = [], shapes = [];
    // The finding's words framed round the drawing (see the frame below) stand outside the machine, but their leader line
    // and the dashed ring it points at are drawn over it: a note keeps clear of them like any other line.
    ((frame && frame.prims) || []).forEach(function (p) {
      if (p.k === 'leader') { for (var i = 0; i + 1 < p.pts.length; i++) { others.push([p.pts[i], p.pts[i + 1]]); } }
      if (p.k === 'ring' || p.k === 'border') {
        var x1 = p.x + p.w, y1 = p.y + p.h;
        [[[p.x, p.y], [x1, p.y]], [[x1, p.y], [x1, y1]], [[x1, y1], [p.x, y1]], [[p.x, y1], [p.x, p.y]]].forEach(function (sg) { others.push(sg); });
      }
    });
    function addLine(pts, mine) {
      for (var i = 0; pts && i + 1 < pts.length; i++) { (mine ? own : others).push([pts[i], pts[i + 1]]); }
    }
    function block(at, lab) { if (at && lab) { blocks.push({ x: at.x - lab.w / 2, y: at.y - lab.h / 2, w: lab.w, h: lab.h }); } }
    L.edges.forEach(function (e) {
      var x = e.e || {};
      addLine(e.pts, !x.start && !x.link && !x.fail && (x.ns || []).indexOf(n) >= 0);
      block(e.labelAt, e.lab);
    });
    L.boxes.forEach(function (b) {
      var it = b.it;
      if (it.kind === 'state') { shapes.push({ cx: b.cx, cy: b.cy, hw: it.hw, hh: it.hh, r: it.orad }); }  // a rounded box
      if (it.kind === 'startdot' || it.kind === 'any') { shapes.push({ cx: b.cx, cy: b.cy, hw: it.R, hh: it.R, r: it.R }); }  // a circle
      if (it.kind === 'any' && it.capAt) { blocks.push({ x: it.capAt.x - it.capW / 2, y: it.capAt.y - it.capH / 2, w: it.capW, h: it.capH }); }
      if (it.kind === 'bbox') {
        var x = b.cx - it.rw / 2, y = b.cy - it.rh / 2;
        blocks.push({ x: x, y: y, w: it.rw, h: it.rh }); blocks.push({ x: x, y: y - 16, w: it.kindW, h: 14 });
      }
      (it.rings || []).forEach(function (rg) { addLine(rg.pts, (rg.e.ns || []).indexOf(n) >= 0); block(rg.at, rg.lab); });
    });
    function clear(r) {
      if (r.x < NOTE_CLEAR || r.y < NOTE_CLEAR || r.x + r.w > L.w - NOTE_CLEAR || r.y + r.h > L.h - NOTE_CLEAR) { return false; }
      var near = Infinity, i;
      for (i = 0; i < own.length; i++) {
        var g = rectGap(segBox(own[i][0], own[i][1]), r);
        if (g < NOTE_CLEAR) { return false; }
        near = Math.min(near, g);
      }
      if (near > NOTE_REACH) { return false; }
      for (i = 0; i < others.length; i++) { if (rectGap(segBox(others[i][0], others[i][1]), r) < NOTE_CLEAR) { return false; } }
      for (i = 0; i < blocks.length; i++) { if (rectGap(blocks[i], r) < NOTE_CLEAR) { return false; } }
      for (i = 0; i < shapes.length; i++) {  // a rounded box is its inner rectangle grown by the corner radius
        var c = shapes[i], inner = { x: c.cx - (c.hw - c.r), y: c.cy - (c.hh - c.r), w: 2 * (c.hw - c.r), h: 2 * (c.hh - c.r) };
        if (rectGap(inner, r) - c.r < NOTE_CLEAR) { return false; }
      }
      return true;
    }
    var segs = own.slice().sort(function (a, b) {  // the longest stretch of its line first, then the rest
      return Math.abs(b[1][0] - b[0][0]) + Math.abs(b[1][1] - b[0][1]) - Math.abs(a[1][0] - a[0][0]) - Math.abs(a[1][1] - a[0][1]);
    });
    var at = [0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9];
    for (var s = 0; s < segs.length; s++) {
      var p = segs[s][0], q = segs[s][1], dx = q[0] - p[0], dy = q[1] - p[1], len = Math.sqrt(dx * dx + dy * dy);
      if (len < 1) { continue; }
      var nx = -dy / len, ny = dx / len, off = NOTE_GAP + (Math.abs(nx) * w + Math.abs(ny) * h) / 2;
      for (var k = 0; k < at.length; k++) {
        for (var side = 1; side >= -1; side -= 2) {
          var cx = p[0] + dx * at[k] + nx * side * off, cy = p[1] + dy * at[k] + ny * side * off;
          var r = { x: cx - w / 2, y: cy - h / 2, w: w, h: h };
          if (clear(r)) { return r; }
        }
      }
    }
    return null;
  }

  // One box per outside part. A box is drawn as a copy beside each stage it touches only where that crosses fewer
  // lines, or saves a long dotted run (a copy has to save more than COPY_COST px of dotted line to be worth drawing).
  var COPY_COST = 900;
  function score(l) { return l.crossings * 1e6 + l.copies * COPY_COST + l.dotted; }
  function layout(g, opts) {
    var split = dict(), best = layoutOnce(g, opts, split, true), carry = true, nb = (g.boxes || []).length;
    if (best.crossings) {  // long paths carried straight usually read best; not when that crosses more lines
      var loose = layoutOnce(g, opts, split, false);
      if (loose.crossings < best.crossings) { best = loose; carry = false; }
    }
    function trySplit(trial) {
      var l = layoutOnce(g, opts, trial, carry);
      if (score(l) < score(best)) { best = l; split = trial; }
    }
    if (nb && nb <= 4) {  // few boxes: every choice of which to copy
      for (var mask = 1; mask < (1 << nb); mask++) {
        var trial = dict();
        for (var i = 0; i < nb; i++) { if (mask & (1 << i)) { trial[i] = true; } }
        trySplit(trial);
      }
    } else {
      (g.boxes || []).forEach(function (bx, i) {
        if (!best.crossings && !best.dotted) { return; }
        var trial = dict();
        Object.keys(split).forEach(function (k) { trial[k] = true; });
        trial[i] = true;
        trySplit(trial);
      });
    }
    if (opts.dir === 'TB' && best.jogs) {  // words on the left made a line step too short to read: all on the right
      var right = layoutOnce(g, Object.assign({}, opts, { allRight: true }), split, carry);
      if (right.jogs < best.jogs && right.crossings <= best.crossings) { best = right; }
    }
    // A box is shorter than a circle was, so where its lines cannot meet level (a step of a few px that reads as a mistake),
    // the stages at the ends of those lines grow a little taller, as far as that helps.
    var extra = dict();
    for (var round = 0; best.jogs && best.jogIds.length && round < JOG_GROW_MAX / 8; round++) {
      var more = Object.assign(dict(), extra);
      best.jogIds.forEach(function (id) { more[id] = (more[id] || 0) + 8; });
      var again = layoutOnce(g, Object.assign({}, best.opts, { extra: more }), best.split, best.carry);
      if (again.jogs >= best.jogs || again.crossings > best.crossings) { break; }
      best = again; extra = more;
    }
    return best;
  }
  function layoutOnce(g, opts, split, carry) {
    var LR = opts.dir !== 'TB', numbersOnly = opts.labels === 'numbers', WRAP = LR ? LABEL_MAX : LABEL_MAX_TB, LINES = LR ? 3 : LINES_TB;
    var SIDE = LR ? -1 : 1;  // the side paths back into the same stage go round: above left to right, right top to bottom
    var items = dict(), order = [];
    function add(it) { items[it.id] = it; order.push(it); return it; }
    g.states.forEach(function (s) {
      var fit = stageFit(s.name || '');
      var st = add(stageSize({ id: s.id, kind: 'state', sk: s.kind || 'normal', end: !!s.end, sev: s.sev, name: s.name, lines: fit.lines,
                               bw: fit.bw, bh: fit.bh, rings: [] }));
      if (opts.extra && opts.extra[s.id]) { growAcross(st, opts.extra[s.id]); }  // taller, where its lines could not meet level
    });
    if (!order.length) { return { boxes: [], edges: [], w: 32, h: 32, crossings: 0, dir: LR ? 'LR' : 'TB', dotted: 0, copies: 0 }; }
    var startIds = [];
    (g.start || []).forEach(function (s) { if (items[s] && items[s].kind === 'state' && startIds.indexOf(s) < 0) { startIds.push(s); } });
    var edges = [];
    function from(e) {  // where a path starts: its stage, or the marker for paths from any stage
      if (e.f !== '*') { return e.f; }
      if (!items[e.t] || items[e.t].kind !== 'state') { return null; }
      var id = anyId(e.t);
      if (!items[id]) {
        add({ id: id, kind: 'any', forId: e.t, r: ANY_R, R: ANY_R, w: 2 * ANY_R, h: 2 * ANY_R, rings: [],
              capW: Math.ceil(measure(ANY_WORDS, ANY_FS, 400)), capH: 14 });
      }
      return id;
    }
    function worst(list) {
      return list.reduce(function (m, e) { return e.sev && (!m || SEV_RANK[e.sev] < SEV_RANK[m]) ? e.sev : m; }, null);
    }
    function merged(list) {
      return { n: list[0].n, ns: list.map(function (x) { return x.n; }), list: list, sev: worst(list),
               inferred: list.every(function (x) { return x.inferred; }) };
    }
    if (numbersOnly) {  // numbers only: paths between the same two stages share one line, their badges side by side
      var groups = dict(), gorder = [];
      g.edges.forEach(function (e) {
        var f = from(e);
        if (!items[f] || !items[e.t]) { return; }
        var k = f + '\u0001' + e.t;
        if (!groups[k]) { groups[k] = []; gorder.push(k); }
        groups[k].push(e);
      });
      gorder.forEach(function (k) {
        var list = groups[k], e0 = list[0], f0 = from(e0), lab = sized(numberLabel(list));
        if (f0 === e0.t) { items[f0].rings.push({ e: merged(list), lab: lab }); return; }
        edges.push({ e: merged(list), lab: lab, f: f0, t: e0.t });
      });
    } else {  // words: every path has its own line
      g.edges.forEach(function (e0) {
        var f0 = from(e0);
        if (!items[f0] || !items[e0.t]) { return; }
        // Words beside an arc back into the stage stand clear of the lanes, so they keep the wider, shorter wrap.
        if (f0 === e0.t) { items[f0].rings.push({ e: merged([e0]), lab: sized(wordLabel(e0)) }); return; }
        var lab = sized(wordLabel(e0, WRAP, LINES));
        edges.push({ e: merged([e0]), lab: lab, f: f0, t: e0.t });
      });
      order.forEach(function (it) {  // left to right, past two paths back into one stage, they share two arcs, half on each side
        if (!LR || !it.rings || it.rings.length <= 2) { return; }
        var half = Math.ceil(it.rings.length / 2);
        it.rings = [it.rings.slice(0, half), it.rings.slice(half)].map(function (part) {
          var all = [];
          part.forEach(function (x) { all = all.concat(x.e.list); });
          return { e: merged(all), lab: sized(stackLabels(part.map(function (x) { return x.lab; }))) };
        });
      });
    }
    // Where a path can fail: a dashed line from where it starts to the stage a failure leads to, with words saying
    // which path's failure it is. Paths that fail between the same two stages share one line.
    var fails = dict(), forder = [];
    (g.fails || []).forEach(function (x) {
      // a path from any stage fails from that path's own marker, beside the stage it leads to; never a marker of its own
      var own = x.f === '*' && g.edges.filter(function (e) { return e.n === x.n && e.f === '*'; })[0];
      var f = x.f !== '*' ? x.f : own ? anyId(own.t) : null;
      if (!f || !items[f] || !items[x.t] || f === x.t) { return; }
      var k = f + '\u0001' + x.t;
      if (!fails[k]) { fails[k] = { f: f, t: x.t, ns: [] }; forder.push(k); }
      if (fails[k].ns.indexOf(x.n) < 0) { fails[k].ns.push(x.n); }
    });
    forder.forEach(function (k) {
      var x = fails[k], ns = x.ns.sort(function (a, b) { return a - b; });
      var words = 'if ' + (ns.length > 1 ? 'path ' + ns.slice(0, -1).join(', ') + ' or ' + ns[ns.length - 1] : 'path ' + ns[0]) + ' fails';
      edges.push({ e: { n: 0, fail: true, ns: [], failNs: ns, words: words }, lab: sized(linkLabel(words, WRAP)), f: x.f, t: x.t });
    });
    // Dark boxes: one per outside part, with a line to each stage its paths leave: in for what starts a path, out for
    // what a path sends. Each line meets the box at a port of its own.
    var byN = dict();
    g.edges.forEach(function (e) { byN[e.n] = e; });
    (g.boxes || []).forEach(function (bx, i) {
      var bid = '\u0000b' + i, links = [];
      function byState(ns) {
        var out = dict(), keys = [];
        (ns || []).forEach(function (n) {
          var e = byN[n];
          if (!e || !items[e.f] || items[e.f].kind !== 'state') { return; }
          if (!out[e.f]) { out[e.f] = []; keys.push(e.f); }
          if (out[e.f].indexOf(n) < 0) { out[e.f].push(n); }
        });
        return keys.map(function (k) { return { state: k, ns: out[k] }; });
      }
      if (bx.kind === 'sub') {
        (bx.states || [bx.state]).forEach(function (st) {  // every stage this one sub-process works out
          if (items[st] && items[st].kind === 'state') { links.push({ f: st, t: bid, words: 'expanded by', anchor: st }); }
        });
      } else {
        byState(bx['in']).forEach(function (x) {
          links.push({ f: bid, t: x.state, anchor: x.state, words: (x.ns.length > 1 ? 'starts paths ' : 'starts path ') + listN(x.ns) });
        });
        byState(bx.out).forEach(function (x) {
          var verb = bx.kind === 'unread' ? (x.ns.length > 1 ? 'call it' : 'calls it') : (x.ns.length > 1 ? 'send to it' : 'sends to it');
          links.push({ f: x.state, t: bid, anchor: x.state, words: (x.ns.length > 1 ? 'paths ' : 'path ') + listN(x.ns) + ' ' + verb });
        });
      }
      if (!links.length) { return; }
      // Drawn once, unless one copy beside each stage it touches is what keeps its lines from crossing others.
      var copies = dict(), keys = [];
      links.forEach(function (l) {
        var at = split && split[i] ? l.anchor : '';
        if (!copies[at]) { copies[at] = []; keys.push(at); }
        copies[at].push(l);
      });
      keys.forEach(function (at, k) {
        var cid = k ? bid + '_' + k : bid;
        add(bboxItem(bx, cid, String(i)));
        copies[at].forEach(function (l) {
          edges.push({ e: { n: 0, link: true, ns: [], words: l.words }, box: String(i), anchor: l.anchor,
                       lab: numbersOnly ? null : sized(linkLabel(l.words, WRAP)),
                       f: l.f === bid ? cid : l.f, t: l.t === bid ? cid : l.t });
        });
      });
    });
    edges.forEach(function (ed) { ed.fromBox = items[ed.f].kind === 'bbox'; ed.toBox = items[ed.t].kind === 'bbox'; });

    // 1. Break cycles: depth-first from the start; a path back to a stage on the current route is drawn reversed.
    // Lines to dark boxes play no part in where the stages go: the boxes are placed after, beside what they touch.
    function boxLine(ed) { return ed.fromBox || ed.toBox; }
    var outs = dict(); order.forEach(function (it) { outs[it.id] = []; });
    edges.forEach(function (ed) { if (!boxLine(ed)) { outs[ed.f].push(ed); } });
    var state = dict();
    function dfs(root) {
      var stack = [[root, 0]]; state[root] = 1;
      while (stack.length) {
        var top = stack[stack.length - 1], list = outs[top[0]];
        if (top[1] >= list.length) { state[top[0]] = 2; stack.pop(); continue; }
        var ed = list[top[1]++];
        if (state[ed.t] === 1) { ed.rev = true; } else if (!state[ed.t]) { state[ed.t] = 1; stack.push([ed.t, 0]); }
      }
    }
    startIds.forEach(function (s) { if (!state[s]) { dfs(s); } });
    order.forEach(function (it) { if (!state[it.id] && it.kind === 'state') { dfs(it.id); } });
    order.forEach(function (it) { if (!state[it.id]) { dfs(it.id); } });

    // 2. Layers by flow: longest path from the sources, so every path runs forward one layer or more.
    var layer = dict(), indeg = dict(), fwd = dict(), back = dict();
    order.forEach(function (it) { indeg[it.id] = 0; fwd[it.id] = []; back[it.id] = []; });
    edges.forEach(function (ed) {
      if (boxLine(ed)) { return; }
      var a = ed.rev ? ed.t : ed.f, b = ed.rev ? ed.f : ed.t;
      indeg[b]++; fwd[a].push(b); back[b].push(a);
    });
    var queue = order.filter(function (it) { return !indeg[it.id]; }).map(function (it) { return it.id; });
    queue.forEach(function (id) { layer[id] = 0; });
    while (queue.length) {
      var id = queue.shift();
      fwd[id].forEach(function (nx) {
        layer[nx] = Math.max(layer[nx] || 0, layer[id] + 1);
        if (--indeg[nx] === 0) { queue.push(nx); }
      });
    }
    order.forEach(function (it) { if (layer[it.id] === undefined) { layer[it.id] = 0; } });
    // Anything with no way in sits just before what it leads to, not far back at the start.
    for (var pull = 0; pull < 4; pull++) {
      order.forEach(function (it) {
        if (back[it.id].length || !fwd[it.id].length) { return; }
        layer[it.id] = Math.min.apply(null, fwd[it.id].map(function (x) { return layer[x]; })) - 1;
      });
    }
    // A stage reached only from any stage, and leading nowhere, goes beside the middle of the flow it can happen in,
    // its marker just before it, rather than at the start or in an empty corner.
    var middle = order.filter(function (it) {
      var onlyAny = back[it.id].length && back[it.id].every(function (x) { return items[x].kind === 'any'; });
      return it.kind === 'state' && !it.end && (back[it.id].length || fwd[it.id].length) && !onlyAny;
    }).map(function (it) { return layer[it.id]; }).sort(function (a, b) { return a - b; });
    order.forEach(function (it) {
      if (it.kind !== 'any') { return; }
      var t = it.forId;
      if (!middle.length || fwd[t].length || startIds.indexOf(t) >= 0 ||
          !back[t].every(function (x) { return items[x].kind === 'any'; })) { return; }
      layer[t] = Math.max(1, middle[(middle.length - 1) >> 1] + 1);
      back[t].forEach(function (x) { layer[x] = layer[t] - 1; });
    });
    // A stage with no paths at all: an end goes with the last stages, any other beside the start.
    var linked = order.filter(function (it) { return back[it.id].length || fwd[it.id].length; });
    var lastL = linked.reduce(function (m, it) { return Math.max(m, layer[it.id]); }, 0);
    var firstL = linked.reduce(function (m, it) { return Math.min(m, layer[it.id]); }, 0);
    var startL = startIds.length && (back[startIds[0]].length || fwd[startIds[0]].length) ? layer[startIds[0]] : firstL;
    order.forEach(function (it) {
      if (it.kind === 'bbox' || back[it.id].length || fwd[it.id].length) { return; }
      layer[it.id] = it.end ? lastL : startL;
    });
    // Dark boxes. A sub-process hangs just beneath a stage it works out (the one in the middle of its stages), on a
    // short straight line of its own. Any other box goes in the column nearest the middle of the stages it touches,
    // before them for what starts a path and after them for what a path sends, so its dotted lines stay short.
    var hungOn = dict();
    order.forEach(function (it) {
      if (it.kind !== 'bbox') { return; }
      var mine = edges.filter(function (ed) { return ed.f === it.id || ed.t === it.id; });
      if (!mine.length) { layer[it.id] = startL; return; }
      function other(ed) { return ed.f === it.id ? ed.t : ed.f; }
      var Ls = mine.map(function (ed) { return layer[other(ed)]; }), sorted = Ls.slice().sort(function (a, b) { return a - b; });
      var med = sorted[(sorted.length - 1) >> 1];
      if (it.box.kind === 'sub') {
        var free = mine.filter(function (ed) { return !hungOn[other(ed)]; })
          .sort(function (x, y) { return Math.abs(layer[other(x)] - med) - Math.abs(layer[other(y)] - med); })[0];
        if (free) {
          var st = items[other(free)];
          hungOn[st.id] = it; it.hangOn = st; free.hung = true; layer[it.id] = layer[st.id];
          // Its line runs across the flow: top to bottom its words sit in a gap along it; left to right the line is
          // upright, so the words sit level beside it, and the column keeps room for them.
          free.lab = free.lab ? sized(linkLabel(free.e.words)) : null;
          it.hangGap = Math.max(28, free.lab ? (LR ? free.lab.lv + 12 : free.lab.lu + 20) : 0);
          if (free.lab && LR) { it.ringHi = LGAP + free.lab.lu + 2; }
          if (LR) { it.rw = Math.max(it.rw, 2 * (it.kindW + 14)); it.w = it.rw; }  // the line comes down clear of the kind word
          mine.forEach(function (ed) { if (!ed.hung) { ed.rev = layer[ed.f] > layer[ed.t]; } });
          return;
        }
      }
      var starts = mine.some(function (ed) { return ed.f === it.id; }), best = null;
      for (var h = sorted[0] - 1; h <= sorted[sorted.length - 1] + 1; h++) {
        if (Ls.indexOf(h) >= 0) { continue; }
        var cost = Ls.reduce(function (c, L) { return c + Math.abs(h - L); }, 0);
        if (!best || cost < best.cost || (cost === best.cost && !starts)) { best = { h: h, cost: cost }; }
      }
      layer[it.id] = best.h;
      mine.forEach(function (ed) { ed.rev = layer[ed.f] > layer[ed.t]; });
    });
    var minL = Math.min.apply(null, order.map(function (it) { return layer[it.id]; }));
    order.forEach(function (it) { layer[it.id] -= minL; });

    // 3. Ranks: stages on even ranks, words on the odd rank after their path leaves, so words never meet a stage.
    var ranks = [];
    function put(it, r) { it.rank = r; (ranks[r] = ranks[r] || []).push(it); }
    order.forEach(function (it) { put(it, 2 * layer[it.id]); });
    var chains = [];
    edges.forEach(function (ed) {
      if (ed.hung) { return; }
      var a = ed.rev ? ed.t : ed.f, b = ed.rev ? ed.f : ed.t, ra = items[a].rank, rb = items[b].rank;
      var chain = [items[a]];
      for (var r = ra + 1; r < rb; r++) {
        var isLabel = r === ra + 1 && ed.lab;
        var d = { id: '\u0000d' + chains.length + '_' + r, kind: isLabel ? 'label' : 'dummy', w: isLabel ? ed.lab.w : 0,
                  h: isLabel ? ed.lab.h : 2, ed: ed, ringH: 0 };
        put(d, r); chain.push(d);
      }
      chain.push(items[b]); ed.chain = chain; chains.push(chain);
    });
    for (var ri = 0; ri < ranks.length; ri++) { ranks[ri] = ranks[ri] || []; }

    // 4. Order within each rank to cut crossings: barycentre sweeps, keeping the best, then neighbour swaps.
    var up = dict(), down = dict();
    function key(it) { return it.id; }
    chains.forEach(function (ch) {
      for (var i = 0; i + 1 < ch.length; i++) {
        (down[key(ch[i])] = down[key(ch[i])] || []).push(ch[i + 1]);
        (up[key(ch[i + 1])] = up[key(ch[i + 1])] || []).push(ch[i]);
      }
    });
    function setPos() { ranks.forEach(function (rk) { rk.forEach(function (it, i) { it.pos = i; }); }); }
    setPos();
    function crossings(r) {
      var segs = [];
      ranks[r].forEach(function (it) { (down[key(it)] || []).forEach(function (o) { segs.push([it.pos, o.pos]); }); });
      var c = 0;
      for (var i = 0; i < segs.length; i++) {
        for (var j = i + 1; j < segs.length; j++) {
          if ((segs[i][0] - segs[j][0]) * (segs[i][1] - segs[j][1]) < 0) { c++; }
        }
      }
      return c;
    }
    function total() { var c = 0; for (var r = 0; r + 1 < ranks.length; r++) { c += crossings(r); } return c; }
    function sweep(downwards) {
      var rs = [];
      for (var r = 0; r < ranks.length; r++) { rs.push(r); }
      if (!downwards) { rs.reverse(); }
      rs.forEach(function (r) {
        var nb = downwards ? up : down;
        ranks[r].forEach(function (it) {
          var ns = nb[key(it)] || [];
          it.bc = ns.length ? ns.reduce(function (s, o) { return s + o.pos; }, 0) / ns.length : it.pos;
        });
        ranks[r].sort(function (a, b) { return a.bc - b.bc || a.pos - b.pos; });
        ranks[r].forEach(function (it, i) { it.pos = i; });
      });
    }
    function transpose() {  // swap neighbours while that removes crossings
      var improved = true, guard = 0;
      while (improved && guard++ < 20) {
        improved = false;
        for (var r = 0; r < ranks.length; r++) {
          for (var i = 0; i + 1 < ranks[r].length; i++) {
            var a = ranks[r][i], b = ranks[r][i + 1];
            var before = (r > 0 ? crossings(r - 1) : 0) + crossings(r);
            ranks[r][i] = b; ranks[r][i + 1] = a; a.pos = i + 1; b.pos = i;
            var after = (r > 0 ? crossings(r - 1) : 0) + crossings(r);
            if (after < before) { improved = true; } else { ranks[r][i] = a; ranks[r][i + 1] = b; a.pos = i; b.pos = i + 1; }
          }
        }
      }
    }
    var best = total(), bestOrder = ranks.map(function (rk) { return rk.slice(); });
    for (var it = 0; it < 24 && best > 0; it++) {
      sweep(it % 2 === 0);
      if (it % 4 === 3) { transpose(); }
      var c = total();
      if (c < best) { best = c; bestOrder = ranks.map(function (rk) { return rk.slice(); }); }
    }
    ranks = bestOrder; setPos();
    if (best > 0) { transpose(); best = total(); }
    // In a small drawing a crossing left may need two moves at once: move each item to each place in its rank, let
    // the sweeps settle the rest, and keep whatever crosses less.
    if (best > 0 && chains.length <= 16 && g.states.length <= 6) {
      for (var rr = 0; rr < ranks.length && best > 0; rr++) {
        for (var ii = 0; ii < ranks[rr].length && best > 0; ii++) {
          for (var to = 0; to < ranks[rr].length && best > 0; to++) {
            if (to === ii) { continue; }
            var keep = ranks.map(function (rk) { return rk.slice(); }), one = ranks[rr].splice(ii, 1)[0];
            ranks[rr].splice(to, 0, one); setPos();
            var c2 = total(), tried = ranks.map(function (rk) { return rk.slice(); }), cBest = c2;
            for (var k2 = 0; k2 < 3 && cBest > 0; k2++) {
              if (k2 < 2) { sweep(k2 === 1); } else { transpose(); }
              var c3 = total();
              if (c3 < cBest) { cBest = c3; tried = ranks.map(function (rk) { return rk.slice(); }); }
            }
            if (cBest < best) { best = cBest; ranks = tried; setPos(); } else { ranks = keep; setPos(); }
          }
        }
      }
    }
    // A long path may cross least going round everything: try each one along the near edge, then the far edge.
    chains.forEach(function (ch) {
      var mids = ch.slice(1, -1);
      if (best === 0 || mids.length < 2) { return; }
      [0, 1].forEach(function (edge) {
        if (best === 0) { return; }
        var saved = ranks.map(function (rk) { return rk.slice(); });
        mids.forEach(function (d) {
          var rk = ranks[d.rank]; rk.splice(rk.indexOf(d), 1);
          if (edge) { rk.push(d); } else { rk.unshift(d); }
        });
        setPos();
        var c = total();
        if (c < best) { best = c; } else { ranks = saved; setPos(); }
      });
    });

    // A hung box sits next to its stage, on the side away from the arcs, with nothing between them.
    order.forEach(function (it) {
      if (!it.hangOn) { return; }
      var rk = ranks[it.rank];
      rk.splice(rk.indexOf(it), 1);
      rk.splice(rk.indexOf(it.hangOn) + (SIDE < 0 ? 1 : 0), 0, it);
    });
    setPos();
    // Where lines may meet a shape, across the flow, measured from its drawn centre.
    // A stage or marker has half-sizes along and across the flow; a stage is a rounded box, a marker a small circle.
    function halfAlong(itm) { return itm.kind === 'state' ? (LR ? itm.hw : itm.hh) : itm.R; }
    function halfAcross(itm) { return itm.kind === 'state' ? (LR ? itm.hh : itm.hw) : itm.R; }
    function cornerR(itm) { return itm.kind === 'state' ? itm.orad : itm.R; }
    // How far across the flow the outline stands from the centre, at `x` along it.
    function acrossAt(itm, x) { return outline(halfAcross(itm), halfAlong(itm), cornerR(itm), x); }
    // A stage's ports go along its straight side and a little into its corners; a marker's within 0.7 of its radius.
    function portReach(itm) { return itm.kind === 'state' ? Math.max(3, halfAcross(itm) - 0.1 * cornerR(itm)) : 0.7 * itm.R; }
    function growAcross(itm, d) { if (LR) { itm.bh += d; } else { itm.bw += d; } stageSize(itm); }
    function growAlong(itm, d) { if (LR) { itm.bw += d; } else { itm.bh += d; } stageSize(itm); }
    function portRange(itm, side) {
      if (itm.kind === 'state' || itm.kind === 'any') {
        var reach = portReach(itm);
        var near = (itm.rings.length ? 0.5 : 1) * reach, far = (itm.ringH2 ? 0.5 : 1) * reach;
        return SIDE < 0 ? [-near, far] : [-far, near];  // the side the arcs are on keeps clear of other lines
      }
      if (itm.kind === 'bbox') {
        if (LR) { return [-itm.rh / 2 + 6, itm.rh / 2 - 6]; }
        return side < 0 ? [-itm.rw / 2 + itm.kindW + 10, itm.rw / 2 - 8] : [-itm.rw / 2 + 8, itm.rw / 2 - 8];  // not through the kind word
      }
      return [0, 0];
    }
    // How far along the flow from its centre a line at `dv` across meets the shape's edge.
    function edgeU(itm, dv) {
      if (itm.kind === 'state' || itm.kind === 'any') { return outline(halfAlong(itm), halfAcross(itm), cornerR(itm), dv); }
      if (itm.kind === 'bbox') { return LR ? itm.rw / 2 : itm.rh / 2; }
      return 0;
    }
    // Paths back into the same stage: small arcs on the box's edge.
    // Left to right, at most two, side by side on top of the box: the first arc's words sit beside its top on the far
    // side, the second's on the near side, so the words of one never sit inside the other, and each block stands on the
    // level of its own arc's top, its numbers at the end nearest its arc and the words running away from it.
    // Top to bottom, every path has an arc of its own, standing out to the right of the box (and the left too, when the
    // right is full), one under another, and its words sit level just past the arc's tip, the number level with the arc.
    // The arcs keep to the middle of the box's side, clear of the lines that meet it at the top and bottom.
    var RA = 7, RISE = 14, RISE_MAX = 19, WGAP = 2;  // WGAP: the block's padding (LPAD) is the rest of the room between an arc and its words
    // Top to bottom: arcs stay RING_EDGE px inside the box's half-height from the middle, their blocks 4px apart, and a box
    // grows by at most RING_GROW to make room for them; past that, they share two arcs as left to right.
    var RING_EDGE = 4, RING_SEP = 4, RING_GROW = 24;
    function ringGeom(itm) {
      itm.ringH = 0; itm.ringLo = 0; itm.ringHi = 0;
      var n = itm.rings.length;
      if (!n) { return; }
      if (!LR) { ringGeomTB(itm); return; }
      var R = halfAcross(itm), T = R + RISE;
      itm.rings.forEach(function (rg, k) {
        var dir = k ? -1 : 1, x = n > 1 ? dir * (RA + 4) : 0, lv = rg.lab.lv, lu = rg.lab.lu;
        var near = x + dir * (RA + WGAP);  // the words' edge nearest the arc
        rg.geo = { x: x, T: T, lv: lv, lu: lu, cu: near + dir * lu / 2, cl: T - 9 + lv / 2 };
        rg.lab.mirror = dir < 0;  // the end of the words nearest the arc carries the number,
        rg.lab.near = 'end';      // level with the arc's top, not halfway up a tall row
        if (dir > 0) { itm.ringHi = Math.max(itm.ringHi, near + lu); } else { itm.ringLo = Math.max(itm.ringLo, -near + lu); }
        itm.ringH = Math.max(itm.ringH, T - 9 + lv + 2 - R);
      });
      itm.ringLo = Math.max(itm.ringLo, RA + 2 + (n > 1 ? RA + 4 : 0));
    }
    function ringGeomTB(itm) {
      // On the right, the side arcs go, while they fit along it; past that, shared between both sides (never the left
      // where a dark box hangs beside the stage), so the box grows as little as it can.
      function stack(list) {
        var total = list.reduce(function (t, rg) { return t + rg.lab.lv; }, 0) + RING_SEP * Math.max(0, list.length - 1);
        var top = -total / 2, far = 0;
        list.forEach(function (rg) { rg.along = top + rg.lab.lv / 2; top += rg.lab.lv + RING_SEP; far = Math.max(far, Math.abs(rg.along) + RA); });
        return { total: total, far: far };
      }
      var right = itm.rings.slice(), left = [], one = stack(right);
      if (one.far > halfAlong(itm) - RING_EDGE && itm.rings.length > 1 && !hungOn[itm.id]) {
        var hr = 0, hl = 0; right = [];
        itm.rings.forEach(function (rg) {
          if (hr <= hl) { right.push(rg); hr += rg.lab.lv + RING_SEP; } else { left.push(rg); hl += rg.lab.lv + RING_SEP; }
        });
      }
      var a = stack(right), b = stack(left), H0 = halfAlong(itm), H = Math.max(H0, Math.max(a.far, b.far) + RING_EDGE), av = halfAcross(itm), cr = cornerR(itm);
      function edgeAt(x, Hh) { return outline(av, Hh, cr, x); }  // where the outline stands across the flow, `x` along it
      // Where each arc's tip stands: RISE clear of the box's outline at the arc's outer foot, so an arc off the middle is no
      // taller than one on it. A block reaching nearer the middle than its arc would meet the outline there, so the tip
      // stands out further (rising at most RISE_MAX) and the block with it; if even that is not enough, the box grows.
      function tips(Hh) {
        var all = [];
        [[right, 1], [left, -1]].forEach(function (sd) {
          sd[0].forEach(function (rg) {
            var x = rg.along, foot = edgeAt(Math.abs(x) + RA, Hh), inner = Math.max(0, Math.abs(x) - rg.lab.lv / 2);
            var edge = edgeAt(inner, Hh) + 3;
            var T = Math.max(foot + RISE, edge - LGAP);
            all.push({ rg: rg, side: sd[1], T: T, ok: T <= foot + RISE_MAX });
          });
        });
        return all;
      }
      var placed = tips(H);
      for (var tries = 0; tries < 200 && placed.some(function (p) { return !p.ok; }); tries++) { H += 2; placed = tips(H); }
      itm.ringH2 = 0;
      if (H - H0 > RING_GROW && itm.rings.length > 2) { ringSharedTB(itm); return; }
      var grow = H - H0;
      if (grow > 0) { growAlong(itm, 2 * grow); }
      placed.forEach(function (p) {
        var rg = p.rg, x = rg.along, lv = rg.lab.lv, lu = rg.lab.lu;
        rg.geo = { x: x, T: p.T, lv: lv, lu: lu, cu: x, cl: p.T + LGAP + lu / 2, side: p.side };
        rg.lab.mirror = p.side < 0; rg.lab.near = null;  // on the left the number is at the block's right, next to its arc
        var reach = p.T + LGAP + lu + 2 - av;
        if (p.side > 0) { itm.ringH = Math.max(itm.ringH, reach); } else { itm.ringH2 = Math.max(itm.ringH2, reach); }
      });
      itm.ringLo = itm.ringHi = Math.max(a.total / 2, b.total / 2, RA + 2);
    }
    // So many paths back into one stage that each arc of its own would swell the circle: as left to right, they share
    // two arcs on its right, their words stacked in one block beside each, one row a path.
    function ringSharedTB(itm) {
      var half = Math.ceil(itm.rings.length / 2);
      itm.rings = [itm.rings.slice(0, half), itm.rings.slice(half)].map(function (part) {
        var all = [];
        part.forEach(function (x) { all = all.concat(x.e.list); });
        return { e: merged(all), lab: sized(stackLabels(part.map(function (x) { return x.lab; }))) };
      });
      var R = halfAcross(itm), T = R + RISE;
      itm.rings.forEach(function (rg, k) {
        var dir = k ? -1 : 1, x = dir * (RA + 4), lv = rg.lab.lv, lu = rg.lab.lu, mid = dir * (2 + lv / 2);
        rg.geo = { x: x, T: T, lv: lv, lu: lu, cu: mid, cl: T + LGAP + lu / 2 };
        rg.lab.mirror = false; rg.lab.near = dir > 0 ? 'start' : 'end';  // the first number level with its arc
        if (dir > 0) { itm.ringHi = Math.max(itm.ringHi, mid + lv / 2); } else { itm.ringLo = Math.max(itm.ringLo, -mid + lv / 2); }
        itm.ringH = Math.max(itm.ringH, T + LGAP + lu + 2 - R);
      });
      itm.ringLo = Math.max(itm.ringLo, 2 * RA + 6); itm.ringHi = Math.max(itm.ringHi, 2 * RA + 6);
    }
    // A marker's words sit on the side the arcs go, centred on it: above it left to right, beside it top to bottom.
    function anyGeom(itm) {
      var across = LR ? itm.capH : itm.capW, along = LR ? itm.capW : itm.capH;
      itm.ringH = ANY_GAP + across;
      itm.ringLo = itm.ringHi = Math.max(itm.R, along / 2);
      itm.capLevel = itm.R + ANY_GAP + across / 2;
    }
    // Shapes with many lines grow, so every line gets its own place to meet them.
    order.forEach(function (itm) {
      if (itm.kind !== 'state' && itm.kind !== 'bbox' && itm.kind !== 'any') { return; }
      var nOut = 0, nIn = startIds.indexOf(itm.id) >= 0 ? 1 : 0;
      chains.forEach(function (ch) { if (ch[0] === itm) { nOut++; } if (ch[ch.length - 1] === itm) { nIn++; } });
      var n = Math.max(nOut, nIn);
      if (itm.kind === 'state') {  // grows across the flow until every line has a port of its own on its straight side
        var span = function () { return (itm.rings.length ? 1.5 : 2) * portReach(itm); };
        for (var gi = 0; n > 1 && span() < PORT * (n - 1) + 16 && gi < 400; gi++) { growAcross(itm, 2); }
        ringGeom(itm);
      } else if (itm.kind === 'any') {
        var reach = itm.rings.length ? 1.05 : 1.4, need = PORT * (n - 1) + 16, grow = 0;
        if (n > 1 && reach * itm.R < need) { grow = need / reach - itm.R; }
        if (grow > 0) { itm.R += grow; }
        itm.w = itm.h = 2 * itm.R;
        anyGeom(itm);
      } else if (LR) {
        itm.rh = Math.max(itm.rh, PORT * (n - 1) + 16); itm.h = itm.rh + 2 * TAB;
      } else {
        itm.rw = Math.max(itm.rw, PORT * (n - 1) + itm.kindW + 22); itm.w = itm.rw;
      }
    });

    // 5. Across positions: each item moves towards its neighbours (median), without breaking order or spacing.
    function su(it) { return LR ? it.w : it.h; }
    function sv(it) { return (LR ? it.h : it.w) + (it.ringH || 0) + (it.ringH2 || 0); }
    function real(x) { return x.kind !== 'dummy' && x.kind !== 'label'; }
    // How far an item reaches across the flow before (aLo) and after (aHi) its v. Most are centred on it; top to bottom a
    // word block sits beside its upright line, which runs at its v, so it reaches only past it.
    function beside(it) { return !LR && it.kind === 'label'; }
    function aLo(it) { return beside(it) ? (it.left ? LGAP + it.w : 0) : sv(it) / 2; }
    function aHi(it) { return beside(it) ? (it.left ? 0 : LGAP + it.w) : sv(it) / 2; }
    function gapBetween(a, b) {
      if (a.hangOn === b) { return a.hangGap; }
      if (b.hangOn === a) { return b.hangGap; }
      if (real(a) && real(b)) { return 28; }
      if (a.kind === 'dummy' && b.kind === 'dummy') { return 12; }
      return 18;
    }
    // Top to bottom, the first path's words in a busy rank sit on the left of its line, where nothing else is, so the
    // lines beside it need not stand a whole block apart.
    if (!LR && !opts.allRight) {
      ranks.forEach(function (rk) {
        var it = rk[0];
        if (rk.length > 1 && it.kind === 'label' && it.ed.lab.rows.some(function (r) { return r.bw; })) { it.left = true; it.ed.lab.mirror = true; }
      });
    }
    ranks.forEach(function (rk) {
      var v = 0;
      rk.forEach(function (it, i) { if (i) { v += aHi(rk[i - 1]) + gapBetween(rk[i - 1], it) + aLo(it); } it.v = v; });
    });
    function place(rk, want, weight) {  // least-squares fit to `want`, keeping order and minimum gaps (pool adjacent violators)
      var off = [0];
      for (var i = 1; i < rk.length; i++) { off[i] = off[i - 1] + aHi(rk[i - 1]) + gapBetween(rk[i - 1], rk[i]) + aLo(rk[i]); }
      var blocks = [];
      rk.forEach(function (itm, k) {
        blocks.push({ val: want[k] - off[k], w: weight[k], n: 1 });
        while (blocks.length > 1 && blocks[blocks.length - 2].val > blocks[blocks.length - 1].val) {
          var q = blocks.pop(), p = blocks.pop();
          blocks.push({ val: (p.val * p.w + q.val * q.w) / (p.w + q.w), w: p.w + q.w, n: p.n + q.n });
        }
      });
      var k = 0;
      blocks.forEach(function (bl) { for (var j = 0; j < bl.n; j++, k++) { rk[k].v = bl.val + off[k]; } });
    }
    function hangV(it) {  // where a hung box sits: as close to its stage as the gap allows
      var s = it.hangOn;
      return s.v + (SIDE < 0 ? 1 : -1) * (sv(s) / 2 + it.hangGap + sv(it) / 2);
    }
    function median(xs) {
      xs = xs.slice().sort(function (a, b) { return a - b; });
      var m = xs.length >> 1;
      return xs.length % 2 ? xs[m] : (xs[m - 1] + xs[m]) / 2;
    }
    for (var pass = 0; pass < 12; pass++) {
      var rs = [];
      for (var r2 = 0; r2 < ranks.length; r2++) { rs.push(r2); }
      if (pass % 2) { rs.reverse(); }
      rs.forEach(function (r) {
        var rk = ranks[r]; if (!rk.length) { return; }
        var want = [], weight = [];
        rk.forEach(function (itm) {
          if (itm.hangOn) { want.push(hangV(itm)); weight.push(0.01); return; }
          var ns = pass < 10 ? ((pass % 2 ? down : up)[key(itm)] || []) : ((up[key(itm)] || []).concat(down[key(itm)] || []));
          if (!ns.length) { ns = (up[key(itm)] || []).concat(down[key(itm)] || []); }
          want.push(ns.length ? median(ns.map(function (o) { return o.v; })) : itm.v);
          weight.push(itm.kind === 'dummy' || itm.kind === 'label' ? 2 : 1);  // long paths pull straighter
        });
        place(rk, want, weight);
      });
    }
    // Last, in the order of the flow: a long path carries straight on from where it was, so a bundle of lines turns
    // once, near where it ends, rather than a little at every step.
    ranks.forEach(function (rk) {
      if (!rk.length || !carry) { return; }
      var want = [], weight = [];
      rk.forEach(function (itm) {
        if (itm.hangOn) { want.push(hangV(itm)); weight.push(0.01); return; }
        var ups = up[key(itm)] || [], ns = ups.concat(down[key(itm)] || []);
        if (!real(itm) && ups.length) {  // after a shape: level with the port it will likely leave from
          var from = ups[0], sibs = real(from) ? (down[key(from)] || []).slice().sort(function (a, b) { return a.v - b.v; }) : [itm];
          var k = sibs.indexOf(itm);
          want.push(real(from) ? boxV(from) + (k - (sibs.length - 1) / 2) * PORT : from.v); weight.push(4); return;
        }
        want.push(ns.length ? median(ns.map(function (o) { return o.v; })) : itm.v); weight.push(1);
      });
      place(rk, want, weight);
    });

    order.forEach(function (it) {  // last, each hung box moves up to its stage where nothing is in the way
      if (it.hangOn && pointFree(it, hangV(it))) { it.v = hangV(it); }
    });

    // 6. Ports: where each line leaves and meets a shape, spread across it in the order of the other end. The start
    // arrow takes a port of its own on the way in.
    function boxV(it) { return it.v - SIDE * ((it.ringH || 0) - (it.ringH2 || 0)) / 2; }  // centre of the drawn shape, beside its arcs
    var segsByGap = [], segOf = dict();
    chains.forEach(function (ch, ci) {
      for (var i = 0; i + 1 < ch.length; i++) {
        var s = { a: ch[i], b: ch[i + 1], chain: ch, i: i };
        (segsByGap[ch[i].rank] = segsByGap[ch[i].rank] || []).push(s);
        segOf[ci + ':' + i] = s;
      }
    });
    // Each port goes level with the other end of its line where the shape allows, else as near as it can, PORT apart
    // and in the order of the other ends; with no room for that, the ports spread evenly over the side.
    function fitPorts(itm, list, side, keyV, want) {
      var rg = portRange(itm, side), c = boxV(itm), lo = c + rg[0], hi = c + rg[1], n = list.length;
      if (!n) { return; }
      if (n === 1 || (n - 1) * PORT > hi - lo) {
        list.forEach(function (s, k) {
          s[keyV] = n > 1 ? lo + (hi - lo) * k / (n - 1) : Math.max(lo, Math.min(hi, want(s)));
        });
        return;
      }
      var blocks = [];
      list.forEach(function (s, k) {
        var w = Math.max(lo + k * PORT, Math.min(hi - (n - 1 - k) * PORT, want(s)));
        blocks.push({ val: w - k * PORT, n: 1 });
        while (blocks.length > 1 && blocks[blocks.length - 2].val > blocks[blocks.length - 1].val) {
          var q = blocks.pop(), p = blocks.pop();
          blocks.push({ val: (p.val * p.n + q.val * q.n) / (p.n + q.n), n: p.n + q.n });
        }
      });
      var k = 0;
      blocks.forEach(function (bl) { for (var j = 0; j < bl.n; j++, k++) { list[k][keyV] = bl.val + k * PORT; } });
    }
    order.forEach(function (itm) {
      if (!real(itm)) { return; }
      var outS = [], inS = [];
      segsByGap.forEach(function (list) {
        (list || []).forEach(function (s) { if (s.a === itm) { outS.push(s); } if (s.b === itm) { inS.push(s); } });
      });
      if (startIds.indexOf(itm.id) >= 0) { inS.push({ start: true, a: { v: boxV(itm) }, b: itm }); }
      outS.sort(function (x, y) { return x.b.v - y.b.v; });
      inS.sort(function (x, y) { return x.a.v - y.a.v; });
      itm.outPorts = outS; itm.inPorts = inS;
    });
    function farV(s, end) {  // where the other end of a segment is: its port once known, else its centre
      var o = s[end], k = end === 'b' ? 'vb' : 'va';
      return !real(o) ? o.v : s[k] !== undefined ? s[k] : o.start === undefined && o.kind ? boxV(o) : o.v;
    }
    function fitAll() {
      order.forEach(function (itm) {
        if (!real(itm)) { return; }
        fitPorts(itm, itm.outPorts, 1, 'va', function (s) { return farV(s, 'b'); });
        fitPorts(itm, itm.inPorts, -1, 'vb', function (s) { return s.start ? boxV(itm) : farV(s, 'a'); });
      });
    }
    for (var round = 0; round < 3; round++) { fitAll(); }
    segsByGap.forEach(function (list) {
      (list || []).forEach(function (s) {
        if (s.va === undefined) { s.va = s.a.v; }
        if (s.vb === undefined) { s.vb = s.b.v; }
      });
    });
    // Straighten: a line a few px off level moves its points or a port onto the level, so no line has a small jog.
    var SNAP = 24, JOG = 14;
    function portFree(itm, list, s, keyV, v, side) {  // a port may move if it stays on the shape, in order, with room
      var rg = portRange(itm, side), c = boxV(itm), i = list.indexOf(s);
      if (i < 0 || v < c + rg[0] - 0.01 || v > c + rg[1] + 0.01) { return false; }
      if (i > 0 && v - list[i - 1][keyV] < PORT - 0.5) { return false; }
      if (i + 1 < list.length && list[i + 1][keyV] - v < PORT - 0.5) { return false; }
      return true;
    }
    // Or it may move and push its neighbours along, if they stay on the shape and their own lines keep clear steps.
    function portPush(itm, list, s, keyV, v, side) {
      if (portFree(itm, list, s, keyV, v, side)) { s[keyV] = v; return true; }
      var rg = portRange(itm, side), c = boxV(itm), i = list.indexOf(s), want = list.map(function (x) { return x[keyV]; }), k;
      if (i < 0 || v < c + rg[0] - 0.01 || v > c + rg[1] + 0.01) { return false; }
      want[i] = v;
      for (k = i + 1; k < list.length; k++) { want[k] = Math.max(want[k], want[k - 1] + PORT); }
      for (k = i - 1; k >= 0; k--) { want[k] = Math.min(want[k], want[k + 1] - PORT); }
      if (want[0] < c + rg[0] - 0.01 || want[list.length - 1] > c + rg[1] + 0.01) { return false; }
      for (k = 0; k < list.length; k++) {
        if (k === i || Math.abs(want[k] - list[k][keyV]) < 0.01) { continue; }
        var x = list[k], other = keyV === 'va' ? x.vb : x.va;
        if (x.start || !okStep(Math.abs(other - want[k]))) { return false; }
      }
      list.forEach(function (x, k2) { x[keyV] = want[k2]; });
      return true;
    }
    // A point of a long path or a word block may move if its neighbours keep room enough: lines at least 8px apart,
    // and 10px clear of a shape or words.
    var loose = false;  // last resort for a step no move could clear: lines 7px apart rather than 8
    function tight(a, b) { return a.kind === 'dummy' && b.kind === 'dummy' ? (loose ? 7 : 8) : real(a) && real(b) ? gapBetween(a, b) : 10; }
    function pointFree(b, v) {
      var rk = ranks[b.rank], i = rk.indexOf(b), p = rk[i - 1], q = rk[i + 1];
      if (p && v - p.v < aHi(p) + tight(p, b) + aLo(b) - 0.01) { return false; }
      if (q && q.v - v < aHi(b) + tight(b, q) + aLo(q) - 0.01) { return false; }
      return true;
    }
    function okStep(d) { return d <= 0.5 || d >= JOG; }
    function straighten(ch, ci) {
      var at = null;
      for (var i = 0; i + 1 < ch.length; i++) {
        var s = segOf[ci + ':' + i], a = ch[i], b = ch[i + 1];
        if (at !== null) { s.va = at; }
        var off = Math.abs(s.va - s.vb);
        if (off > 0.5 && off <= SNAP) {
          if (!real(b) && pointFree(b, s.va)) { b.v = s.va; s.vb = s.va; }
          else if (real(b) && portPush(b, b.inPorts, s, 'vb', s.va, -1)) { s.vb = s.va; }
          else if (i === 0 && real(a) && portPush(a, a.outPorts, s, 'va', s.vb, 1)) { s.va = s.vb; }
        }
        if (Math.abs(s.va - s.vb) <= 0.5) { s.vb = s.va; }
        at = s.vb;
      }
    }
    // A jog still left: the straight run of points before it (or after it) moves onto the other level, if they all
    // have room and the turn at the run's far end stays a clear one; failing that, the run moves out to make the jog
    // a clear step of its own.
    function moveRun(ch, ci, i, back, target) {
      var s = segOf[ci + ':' + i], level = back ? s.va : s.vb, k, j, from, to, edge, last = ch.length - 2;
      if (back) {
        for (k = i; k > 0 && !real(ch[k]) && Math.abs(ch[k].v - level) <= 0.5; k--) { /* walk back along the run */ }
        from = k + 1; to = i; edge = segOf[ci + ':' + k];  // the segment that turns onto the run
      } else {
        for (k = i + 1; k < ch.length - 1 && !real(ch[k]) && Math.abs(ch[k].v - level) <= 0.5; k++) { /* and forward */ }
        from = i + 1; to = k - 1; edge = segOf[ci + ':' + to];  // the segment that turns off it
      }
      if (from > to || !okStep(Math.abs((back ? s.vb : s.va) - target))) { return false; }
      for (j = from; j <= to; j++) { if (!pointFree(ch[j], target)) { return false; } }
      var far = back ? edge.va : edge.vb, movePort = !okStep(Math.abs(far - target));
      if (movePort) {
        if (back ? !(k === 0 && real(ch[0]) && portPush(ch[0], ch[0].outPorts, edge, 'va', target, 1))
                 : !(to + 1 === last + 1 && real(ch[to + 1]) && portPush(ch[to + 1], ch[to + 1].inPorts, edge, 'vb', target, -1))) { return false; }
        if (back) { edge.va = target; } else { edge.vb = target; }
      }
      for (j = from; j <= to; j++) { ch[j].v = target; }
      for (j = from; j < to; j++) { segOf[ci + ':' + j].va = segOf[ci + ':' + j].vb = target; }
      if (back) { edge.vb = target; s.va = target; if (Math.abs(edge.va - target) <= 0.5) { edge.vb = edge.va; } }
      else { edge.va = target; s.vb = target; if (Math.abs(edge.vb - target) <= 0.5) { edge.va = edge.vb; } }
      return true;
    }
    function nudge(x, s, key, want) {  // move a stage that has only this line so its port is at `want`, if its neighbours give room
      var n = (x.inPorts || []).length + (x.outPorts || []).length, dv = want - s[key];
      if (n !== 1 || x.kind !== 'state' || x.hangOn || hungOn[x.id] || Math.abs(dv) > 2 * JOG || !pointFree(x, x.v + dv)) { return false; }
      x.v += dv; s[key] = want;
      return true;
    }
    function unjog(ch, ci) {
      for (var i = 0; i + 1 < ch.length; i++) {
        var s = segOf[ci + ':' + i], d = s.vb - s.va;
        if (okStep(Math.abs(d))) { continue; }
        var dir = d > 0 ? 1 : -1;
        if (moveRun(ch, ci, i, true, s.vb) || moveRun(ch, ci, i, false, s.va)) { continue; }
        for (var wide = JOG, done = false; !done && wide <= 3 * JOG; wide += JOG / 2) {
          done = moveRun(ch, ci, i, true, s.vb - dir * wide) || moveRun(ch, ci, i, false, s.va + dir * wide) ||
                 moveRun(ch, ci, i, true, s.vb + dir * wide) || moveRun(ch, ci, i, false, s.va - dir * wide);
        }
        if (done) { continue; }
        // or a stage with only this one line moves along the rank to meet it level (a box is shorter than a circle was,
        // so its ports reach less far across the flow); or a port at either end steps out to make the turn a clear one
        var b = ch[i + 1], a = ch[i];
        if (real(b) && i + 2 === ch.length && nudge(b, s, 'vb', s.va)) { continue; }
        if (real(a) && i === 0 && nudge(a, s, 'va', s.vb)) { continue; }
        if (real(b) && i + 2 === ch.length && portPush(b, b.inPorts, s, 'vb', s.va + dir * JOG, -1)) { continue; }
        if (real(a) && i === 0) { portPush(a, a.outPorts, s, 'va', s.vb - dir * JOG, 1); }
      }
    }
    // Twice over: the second time the ports level up with the points the first time moved.
    for (var twice = 0; twice < 2; twice++) {
      if (twice) { fitAll(); }
      for (var sweepS = 0; sweepS < 3; sweepS++) { chains.forEach(straighten); }
      for (var sweepU = 0; sweepU < 4; sweepU++) { chains.forEach(unjog); }  // one line's move can free its neighbour's
    }

    loose = true; chains.forEach(unjog); loose = false;
    order.forEach(function (itm) { (itm.inPorts || []).forEach(function (s) { if (s.start) { itm.startV = s.vb; } }); });

    // 7. Lanes: a path that changes level turns in the gap between ranks, each on its own lane, ordered so lanes do not
    // cross. The gap before a starting stage keeps room for the start dot.
    var TRACK = 10, DOT_ROOM = 34, gapSize = [], dotBefore = [];
    startIds.forEach(function (sid) { dotBefore[items[sid].rank] = true; });
    function assignLanes() {
    var clashes = [];
    segsByGap.forEach(function (list, r) {
      var bends = (list || []).filter(function (s) { return Math.abs(s.va - s.vb) > 0.5; });
      var downs = bends.filter(function (s) { return s.vb > s.va; }).sort(function (x, y) { return x.va - y.va || x.vb - y.vb; });
      var ups = bends.filter(function (s) { return s.vb < s.va; }).sort(function (x, y) { return y.va - x.va || y.vb - x.vb; });
      var n = downs.length + ups.length;
      // In each set the path that starts nearest the turn's far end takes the farthest lane, so its first leg never
      // crosses another's turn. Up-going lanes sit on the near half, down-going on the far half.
      ups.forEach(function (s, k) { s.track = ups.length - 1 - k; });
      downs.forEach(function (s, k) { s.track = ups.length + downs.length - 1 - k; });
      // Then neighbouring lanes swap where that crosses fewer lines, and never leave one line arriving on a level
      // before another has left it (the two would run on top of each other).
      var lanes = bends.slice().sort(function (x, y) { return x.track - y.track; });
      function between(v, p, q) { return v > Math.min(p, q) + 1 && v < Math.max(p, q) - 1; }
      function cost(x, y) {  // x on the nearer lane, y on the farther
        var c = 0;
        if (between(y.va, x.va, x.vb)) { c++; }  // y's first leg runs on past x's turn
        if (between(x.vb, y.va, y.vb)) { c++; }  // x's last leg runs back across y's turn
        if (Math.abs(x.vb - y.va) < 6) { c += 100; }  // x arrives on the level y is still on
        return c;
      }
      function costOf(list) {
        var c = 0;
        for (var x = 0; x < list.length; x++) { for (var y = x + 1; y < list.length; y++) { c += cost(list[x], list[y]); } }
        return c;
      }
      var laneCost = costOf(lanes);
      for (var passL = 0, changed = true; changed && laneCost > 0 && passL < 8; passL++) {  // move one lane at a time to its best place
        changed = false;
        for (var li = 0; li < lanes.length; li++) {
          var one = lanes[li], rest = lanes.slice(0, li).concat(lanes.slice(li + 1)), bestAt = li, bestC = laneCost;
          for (var at = 0; at <= rest.length; at++) {
            var c = costOf(rest.slice(0, at).concat([one], rest.slice(at)));
            if (c < bestC) { bestC = c; bestAt = at; }
          }
          if (bestC < laneCost) { lanes = rest.slice(0, bestAt).concat([one], rest.slice(bestAt)); laneCost = bestC; changed = true; }
        }
      }
      lanes.forEach(function (s, k) { s.track = k; });
      if (laneCost >= 100) {
        lanes.forEach(function (x, k) { lanes.slice(k + 1).forEach(function (y) { if (Math.abs(x.vb - y.va) < 6) { clashes.push([x, y]); } }); });
      }
      gapSize[r] = Math.max(r % 2 ? 26 : 30, 24 + TRACK * n);
      bends.forEach(function (s) { s.nTracks = n; });
    });
    return clashes;
    }
    // Two lines that swap levels in one gap can leave no order that keeps them apart: one of them then moves a
    // little further off before the lanes are drawn again.
    for (var tries = 0; tries < 3; tries++) {
      var clashes = assignLanes();
      if (!clashes.length) { break; }
      clashes.forEach(function (xy) {
        // Either order of the two lanes will do: p arriving on a level q has left, kept 6px or more apart.
        function part(p, q, gapV, sg) {
          var pc = p.chain, qc = q.chain, pb = pc[p.i + 1], qa = qc[q.i], t1 = q.va + sg * gapV, t2 = p.vb + sg * gapV;
          return moveRun(pc, chains.indexOf(pc), p.i, false, t1) || moveRun(qc, chains.indexOf(qc), q.i, true, t2) ||
            (real(pb) && p.i + 2 === pc.length && okStep(Math.abs(p.va - t1)) && portPush(pb, pb.inPorts, p, 'vb', t1, -1)) ||
            (real(qa) && q.i === 0 && okStep(Math.abs(q.vb - t2)) && portPush(qa, qa.outPorts, q, 'va', t2, 1));
        }
        var x = xy[0], y = xy[1];
        [8, 6.5].some(function (gapV) {
          return [1, -1].some(function (sg) { return part(x, y, gapV, sg) || part(y, x, gapV, sg); });
        });
      });
      chains.forEach(unjog);  // a move may leave a small step elsewhere on the line: clear it before the lanes again
    }
    for (var r4 = 0; r4 < ranks.length; r4++) {
      if (gapSize[r4] === undefined) { gapSize[r4] = r4 % 2 ? 26 : 30; }
      if (dotBefore[r4 + 1]) { gapSize[r4] += DOT_ROOM; }
    }
    function extLo(it) { return Math.max(su(it) / 2, it.ringLo || 0); }
    function extHi(it) { return Math.max(su(it) / 2, it.ringHi || 0); }
    var uPos = [], u = dotBefore[0] ? DOT_ROOM : 0;
    for (var r3 = 0; r3 < ranks.length; r3++) {
      var lo = 0, hi = 0;
      ranks[r3].forEach(function (itm) { lo = Math.max(lo, extLo(itm)); hi = Math.max(hi, extHi(itm)); });
      uPos[r3] = { start: u, size: lo + hi, lo: lo };
      ranks[r3].forEach(function (itm) { itm.u = u + lo; });
      u += lo + hi + gapSize[r3];
    }
    var minV = Infinity, maxV = -Infinity;
    ranks.forEach(function (rk) { rk.forEach(function (itm) { minV = Math.min(minV, itm.v - aLo(itm)); maxV = Math.max(maxV, itm.v + aHi(itm)); }); });
    var M = 16;
    function P(uu, vv) { return LR ? [uu + M, vv - minV + M] : [vv - minV + M, uu + M]; }
    // Points of each line, along u then v; a line through words keeps the gap they sit in.
    chains.forEach(function (ch, ci) {
      var pts = [], gap = null;
      for (var i = 0; i + 1 < ch.length; i++) {
        var a = ch[i], b = ch[i + 1], s = segOf[ci + ':' + i];
        var va = s.va, bend = Math.abs(va - s.vb) > 0.5, vb = bend ? s.vb : va;
        var ua = a.kind === 'dummy' ? a.u : a.kind === 'label' ? a.u + su(a) / 2 : a.u + edgeU(a, va - boxV(a));
        var ub = b.kind === 'dummy' ? b.u : b.kind === 'label' ? b.u - su(b) / 2 : b.u - edgeU(b, vb - boxV(b));
        if (!pts.length) { pts.push(P(ua, va)); }
        if (bend) {
          var g0 = uPos[a.rank].start + uPos[a.rank].size, gs = gapSize[a.rank] - (dotBefore[a.rank + 1] ? DOT_ROOM : 0);
          var lane = g0 + (gs - TRACK * (s.nTracks - 1)) / 2 + TRACK * s.track;
          pts.push(P(lane, va)); pts.push(P(lane, vb));
        }
        pts.push(P(ub, vb));
        if (b.kind === 'label' && LR) { pts.push(P(b.u + su(b) / 2, vb)); gap = [pts[pts.length - 2], pts[pts.length - 1]]; }
      }
      var owner = edges.filter(function (e) { return e.chain === ch; })[0];
      if (owner.rev) { pts.reverse(); if (gap) { gap = [gap[1], gap[0]]; } }
      owner.pts = pts; owner.gap = gap;
      var lbl = ch.filter(function (x) { return x.kind === 'label'; })[0];
      if (lbl) { var c = P(lbl.u, beside(lbl) ? lbl.v + (lbl.left ? -1 : 1) * (LGAP + lbl.w / 2) : lbl.v); owner.labelAt = { x: c[0], y: c[1] }; }
    });
    // A hung box's line: straight across the flow from the stage to the box. Top to bottom it is level and its words
    // sit in a gap along it; left to right it is upright and its words sit level just beside it.
    edges.forEach(function (ed) {
      if (!ed.hung) { return; }
      var s = items[ed.f], b = items[ed.t], d = SIDE < 0 ? 1 : -1;
      var v1 = boxV(s) + d * halfAcross(s), v2 = boxV(b) - d * (LR ? b.rh / 2 : b.rw / 2);
      ed.pts = [P(s.u, v1), P(s.u, v2)]; ed.gap = null;
      if (ed.lab) {
        var vm = (v1 + v2) / 2, hl = ed.lab.lu / 2, cm = P(LR ? s.u + LGAP + ed.lab.lu / 2 : s.u, vm);
        if (!LR) { ed.gap = [P(s.u, vm - d * hl), P(s.u, vm + d * hl)]; }
        ed.labelAt = { x: cm[0], y: cm[1] };
      }
    });
    var boxes = order.map(function (itm) {
      var c = P(itm.u, boxV(itm)), cu = itm.u, cv = boxV(itm);
      function fl(x) { return acrossAt(itm, x); }
      (itm.rings || []).forEach(function (rg) {  // the arc of a path back into this stage, and where its words sit
        var q = rg.geo;
        function Q(du, level) { return P(cu + du, cv + SIDE * (q.side || 1) * level); }
        rg.pts = [Q(q.x - RA, fl(q.x - RA)), Q(q.x - RA, q.T), Q(q.x + RA, q.T), Q(q.x + RA, fl(q.x + RA))];
        rg.gap = null;
        var at = Q(q.cu, q.cl); rg.at = { x: at[0], y: at[1] };
      });
      if (itm.kind === 'any') { var cp = P(cu, cv + SIDE * itm.capLevel); itm.capAt = { x: cp[0], y: cp[1] }; }
      return { it: itm, x: c[0] - itm.w / 2, y: c[1] - itm.h / 2, cx: c[0], cy: c[1] };
    });
    // The start dot sits just before its stage, its short arrow on a port of its own.
    startIds.forEach(function (sid, k) {
      var it = items[sid], v = it.startV === undefined ? boxV(it) : it.startV, ue = it.u - edgeU(it, v - boxV(it)), du = ue - 26;
      var dot = { id: '\u0000start' + (k ? k : ''), kind: 'startdot', w: 10, h: 10, R: 5, ringH: 0 }, c = P(du, v);
      boxes.push({ it: dot, x: c[0] - 5, y: c[1] - 5, cx: c[0], cy: c[1] });
      edges.push({ e: { n: 0, start: true, ns: [] }, lab: null, f: dot.id, t: sid, pts: [P(du + 5, v), P(ue, v)], gap: null });
    });
    var W = LR ? u - gapSize[ranks.length - 1] + 2 * M : (maxV - minV) + 2 * M;
    var H = LR ? (maxV - minV) + 2 * M : u - gapSize[ranks.length - 1] + 2 * M;
    var drawn = edges.map(function (ed) { return ed.pts; });
    order.forEach(function (itm) { (itm.rings || []).forEach(function (rg) { drawn.push(rg.pts); }); });
    var dotted = 0, kinds = dict(), nBox = 0;
    edges.forEach(function (ed) {
      if (!ed.e.link) { return; }
      for (var i = 0; i + 1 < ed.pts.length; i++) { dotted += Math.abs(ed.pts[i][0] - ed.pts[i + 1][0]) + Math.abs(ed.pts[i][1] - ed.pts[i + 1][1]); }
    });
    order.forEach(function (itm) { if (itm.kind === 'bbox') { nBox++; kinds[itm.idx] = true; } });
    var jogIds = [];  // the stages at the ends of lines that step across the flow by too little to read as a turn
    edges.forEach(function (ed) {
      if (!ed.pts || !jogCount([ed.pts])) { return; }
      [ed.f, ed.t].forEach(function (id) { if (items[id] && items[id].kind === 'state' && jogIds.indexOf(id) < 0) { jogIds.push(id); } });
    });
    return { boxes: boxes, edges: edges, w: Math.ceil(W), h: Math.ceil(H), crossings: crossCount(drawn), dir: LR ? 'LR' : 'TB',
             dotted: Math.round(dotted), copies: nBox - Object.keys(kinds).length, jogs: jogCount(drawn),
             jogIds: jogIds, opts: opts, split: split, carry: carry };
  }
  function jogCount(drawn) {  // steps across a line too short to read as a turn
    var n = 0;
    drawn.forEach(function (pts) {
      for (var i = 0; i + 1 < pts.length; i++) {
        var d = Math.abs(pts[i][0] - pts[i + 1][0]) + Math.abs(pts[i][1] - pts[i + 1][1]);
        if (i > 0 && i + 2 < pts.length && d > 0.5 && d < 14) { n++; }
      }
    });
    return n;
  }

  /* ---------- drawing ---------- */
  function el(tag, attrs, parent) {
    var n = document.createElementNS(NS, tag);
    for (var k in attrs) { if (attrs[k] !== undefined && attrs[k] !== null) { n.setAttribute(k, attrs[k]); } }
    if (parent) { parent.appendChild(n); }
    return n;
  }
  function roundedPath(pts, r) {
    var d = 'M' + pts[0][0].toFixed(1) + ' ' + pts[0][1].toFixed(1);
    for (var i = 1; i < pts.length; i++) {
      var p = pts[i];
      if (i < pts.length - 1) {
        var a = pts[i - 1], b = pts[i + 1];
        var l1 = Math.hypot(p[0] - a[0], p[1] - a[1]), l2 = Math.hypot(b[0] - p[0], b[1] - p[1]);
        var rr = Math.min(r, l1 / 2, l2 / 2);
        if (rr < 0.5) { d += ' L' + p[0].toFixed(1) + ' ' + p[1].toFixed(1); continue; }
        var p1 = [p[0] - (p[0] - a[0]) / l1 * rr, p[1] - (p[1] - a[1]) / l1 * rr];
        var p2 = [p[0] + (b[0] - p[0]) / l2 * rr, p[1] + (b[1] - p[1]) / l2 * rr];
        d += ' L' + p1[0].toFixed(1) + ' ' + p1[1].toFixed(1) + ' Q' + p[0].toFixed(1) + ' ' + p[1].toFixed(1) + ' ' + p2[0].toFixed(1) + ' ' + p2[1].toFixed(1);
      } else { d += ' L' + p[0].toFixed(1) + ' ' + p[1].toFixed(1); }
    }
    return d;
  }
  // The line in two parts, with a gap where its words sit: one path element, so it still animates as one.
  function gapPath(pts, gap, r) {
    if (!gap) { return roundedPath(pts, r); }
    function same(p, q) { return Math.abs(p[0] - q[0]) < 0.01 && Math.abs(p[1] - q[1]) < 0.01; }
    for (var i = 0; i + 1 < pts.length; i++) {
      if (same(pts[i], gap[0]) && same(pts[i + 1], gap[1])) {
        return roundedPath(pts.slice(0, i + 1), r) + ' ' + roundedPath(pts.slice(i + 1), r);
      }
    }
    for (var j = 0; j + 1 < pts.length; j++) {  // the gap inside one straight stretch (a hook's far side)
      var p = pts[j], q = pts[j + 1];
      var onSeg = function (x) {
        return Math.min(p[0], q[0]) - 0.01 <= x[0] && x[0] <= Math.max(p[0], q[0]) + 0.01 &&
               Math.min(p[1], q[1]) - 0.01 <= x[1] && x[1] <= Math.max(p[1], q[1]) + 0.01;
      };
      if (onSeg(gap[0]) && onSeg(gap[1])) {
        return roundedPath(pts.slice(0, j + 1).concat([gap[0]]), r) + ' ' + roundedPath([gap[1]].concat(pts.slice(j + 1)), r);
      }
    }
    return roundedPath(pts, r);
  }
  function text(parent, x, y, s, attrs) {
    var t = el('text', Object.assign({ x: x.toFixed(1), y: y.toFixed(1) }, attrs || {}), parent);
    t.textContent = s; return t;
  }

  // Where the view goes so a flow's step is in it, never changing the zoom. `r` is the step's box in the drawing's
  // own units, `start` the point it starts from; `room` is the part of the view nothing covers ({ l, t, r, b } in px).
  // A step already in the room, KEEP px clear of its edges, leaves the view where it is. Otherwise the smallest move
  // that brings it in; a step larger than the room brings in the side it starts from. Gives { tx, ty }.
  var KEEP = 40;
  function panInto(r, start, room, scale, tx, ty) {
    function axis(lo, hi, s0, a, b, t) {  // lo..hi: the step on screen; a..b: where it may sit
      var m = Math.min(KEEP, Math.max(0, (b - a) / 6)), A = a + m, B = b - m;
      if (lo >= A && hi <= B) { return t; }
      if (hi - lo <= B - A) { return lo < A ? t + (A - lo) : t - (hi - B); }
      if (s0 >= A && s0 <= B) { return t; }  // larger than the room, and where it starts is already in view
      return s0 - lo <= hi - s0 ? t + (A - lo) : t - (hi - B);  // its starting side, as much of it as fits
    }
    var x0 = r.x * scale + tx, y0 = r.y * scale + ty, sp = start || { x: r.x, y: r.y };
    return { tx: axis(x0, x0 + r.w * scale, sp.x * scale + tx, room.l, room.r, tx),
             ty: axis(y0, y0 + r.h * scale, sp.y * scale + ty, room.t, room.b, ty) };
  }

  // As panInto, with a second box that must be in view too (the note on a step's line): the step and it together
  // where they fit, and the note at least where they do not.
  function panWith(box, also, room, scale, tx, ty) {
    if (!also) { return panInto(box, box.start, room, scale, tx, ty); }
    var x = Math.min(box.x, also.x), y = Math.min(box.y, also.y);
    var both = { x: x, y: y, w: Math.max(box.x + box.w, also.x + also.w) - x, h: Math.max(box.y + box.h, also.y + also.h) - y };
    var to = panInto(both, box.start, room, scale, tx, ty);
    return panInto(also, null, room, scale, to.tx, to.ty);
  }

  // The largest scale that shows a layout whole in a view, never past actual size.
  function fitScale(l, port) { return Math.min(port.w / l.w, port.h / l.h, 1); }
  // Which way round a drawing opens, from the scale each way fits at: the larger; on a tie, left to right on a wide
  // screen and top to bottom on a phone (taller than it is wide).
  function openingDir(lrScale, tbScale, onPhone) {
    if (Math.abs(lrScale - tbScale) < 1e-6) { return onPhone ? 'TB' : 'LR'; }
    return tbScale > lrScale ? 'TB' : 'LR';
  }

  // How tall a drawing's view opens: as tall as the drawing is when it fits the stage's width `w`, up to most of the
  // screen (`ih` high), so a tall drawing opens whole at the largest size the screen allows. On a wide screen the
  // toolbar, a flow's step bar and the status line sit around the view: CHROME_ROOM px is kept for them, so they and
  // the drawing fit the screen together. On a phone, `under` is the step bar and status already measured.
  // `extra` is room the toolbar row would have taken, when the toolbar stands at the side instead (see toolbarMode).
  var CHROME_ROOM = 190, EMBED_IH = 1300;  // EMBED_IH: the screen height a drawing in a chat panel is judged against (see Viewer)
  var PANEL_FLOOR = 0.9;  // a drawing in a chat panel opens no smaller than this: the stages' names (12.5 px) are then 11 px or more
  // `floor`, where given, is the smallest scale the drawing is shown at (a chat panel never shrinks the words below readable: the
  // drawing is taller than it is wide at that scale, and the reader moves about it).
  function openHeight(l, w, ih, onPhone, under, extra, floor) {
    var avail = onPhone ? Math.max(200, ih * 0.82 - under) : Math.max(240, Math.min(ih * 0.85, ih - CHROME_ROOM)) + (extra || 0);
    var s = Math.max(Math.min(1, w / l.w), floor || 0);
    return Math.min(avail, Math.max(onPhone ? Math.min(ih * 0.55, avail) : 140, l.h * s + 16));  // a phone gives the drawing most of the screen
  }

  // Where the toolbar stands, always shown: SIDE, a column down the left edge of the view, when the viewport is wider than it is
  // tall (landscape); BOTTOM, a row along the foot of the view, when it is taller (portrait). A phone always has the row.
  function toolbarMode(landscape, onPhone) {
    return landscape && !onPhone ? 'side' : 'bottom';
  }
  // The scale a layout `l` (anything with w and h) fits at with the toolbar each way, in a stage `W` wide on a screen `ih`
  // high; `dims` holds the column's width (bw) and the row's height (th). The column takes width and gives back the row's
  // height; a control that does not fit goes into More either way, so no scale is lost to a toolbar that is too short.
  // `full` ({ h, mode }) is the view's height and mode in full screen, where the screen decides the height rather than openHeight.
  function modeScales(l, W, ih, dims, onPhone, full) {
    var bottom, side;
    if (full && full.h) {
      bottom = { w: W, h: full.mode === 'side' ? full.h - dims.th : full.h };
      side = { w: W - dims.bw, h: full.mode === 'side' ? full.h : full.h + dims.th };
    } else {
      bottom = { w: W, h: openHeight(l, W, ih, onPhone, 0, 0) };
      side = { w: W - dims.bw, h: openHeight(l, W - dims.bw, ih, onPhone, 0, dims.th) };
    }
    [bottom, side].forEach(function (p) { p.w = Math.max(1, p.w); p.h = Math.max(1, p.h); });
    return { bottom: fitScale(l, bottom), side: fitScale(l, side) };
  }
  function toolbarAria(mode) { return mode === 'side' ? 'vertical' : 'horizontal'; }
  var BAR_BW = 46, BAR_TH = 43;  // a column's width and a row's height, until measured
  // Which controls go into More so the rest, and More, fit `room` along the toolbar (px). `sizes` holds each control's
  // length along it (0 for one that is hidden); `spillOrder` is the order they go in. Used for the column, whose height
  // is fixed by the view; the row spills by measuring what overflows.
  // `together` lists controls that go as one (Back, Play and Forward: never one or two of the three): the first of them to come up
  // takes the rest with it.
  function spillFor(order, spillOrder, sizes, more, room, gap, together) {
    var live = order.filter(function (k) { return sizes[k] > 0; }), out = [];
    function used() {
      var sum = more, n = 1;
      live.forEach(function (k) { if (out.indexOf(k) < 0) { sum += sizes[k]; n++; } });
      return sum + gap * (n - 1);
    }
    for (var i = 0; i < spillOrder.length && used() > room; i++) {
      spillUnit(spillOrder[i], together).forEach(function (k) { if (live.indexOf(k) >= 0 && out.indexOf(k) < 0) { out.push(k); } });
    }
    return out;
  }
  function spillUnit(k, together) { return together && together.indexOf(k) >= 0 ? together : [k]; }

  /* ---------- the frame: a finding's words, inside its drawing ----------
     A finding's drawing carries the words of its card (data.card). They are laid out AROUND the machine, in the machine's own
     coordinates (the machine stays where it is; the frame stands at negative coordinates above and left of it as needed),
     and drawn inside the one group the view pans and zooms, so every word zooms with the drawing.
       - the top: the severity, the issue number and the title; then Summary, Why it matters, If it is not fixed and
         Where in the code. Wide drawing (landscape): those four stand in a column on the right of the machine; tall
         drawing: under the title. Whichever makes the whole fit larger.
       - What to do: a green dashed callout joined by a leader line to the problem stage or path (the leader is routed
         through clear space, so it touches nothing but what it points at); where no clear way exists the stage is ringed.
       - the foot: How sure we are, and a folded Technical detail that unfolds in place.
       - words a reader may not know: the first place each appears has a dotted underline; pressing it opens its meaning
         right under that line, and pressing it again (or Escape) closes it.
     The machine comes first (see frSolveArr): the text size and the way round are chosen together so that the machine opens
     at FR_KEEP or more of the size it opens at with no frame, and the words as large as that allows, up to FR_BODY px on
     screen and at least FR_MIN_PX; where both cannot hold, the machine wins and the words are sized to fold to their
     headings. Never past FR_CAP, five times the machine's own label size (12.5). Text that would be under FR_LOD px on
     screen folds to its heading (the viewer toggles one class as the reader zooms). All of this is pure (given a way to
     measure text): the tests and the geometry check run it without a browser. */
  var FR_BODY = 14.5, FR_CAP = 5 * 12.5, FR_LOD = 8, FR_MIN_PX = 11, FR_FOLD_PX = FR_LOD * 0.94, FR_KEEP = 0.88, FR_HARD = 0.862, FR_FLOOR_PX = 5.5, FR_MIN_FS = 4, FR_GREEN = '#0F6E56', FR_GREY = '#5F6368', FR_LINE = '#9AA0A6';
  var LEAD_CLEAR = 8, LEAD_OWN = 3, ROUTE_CELLS = 90000, ROUTE_TURN = 3, ROUTE_STEPS = 700000, ROUTE_EDGE = 16;
  var FR_RING_NOTE = 'Where: the place ringed in green, dashed, in the drawing.';
  var FR_FIELDS = ['title', 'summary', 'why', 'impact', 'todo', 'sure', 'said', 'suggestion', 'ruling'];
  function frField(card, f) {
    return f === 'said' || f === 'suggestion' || f === 'ruling' ? ((card.tech || {})[f] || '') : (card[f] || '');
  }
  function frWordChar(ch) { return /[A-Za-z0-9_]/.test(ch); }
  // A term is found only as whole words: never inside a name, a path or a dotted reference.
  function frBoundary(text, s, e) {
    var a = s > 0 ? text.charAt(s - 1) : '', b = e < text.length ? text.charAt(e) : '';
    if (a && (frWordChar(a) || a === '/' || a === '\\')) { return false; }
    if (b && (frWordChar(b) || b === '/' || b === '\\')) { return false; }
    if (b === '.' || b === ':') { var c = text.charAt(e + 1); if (c && frWordChar(c)) { return false; } }
    return true;
  }
  // The first place each term appears in the frame's words, in the order the frame shows them: { field: [{ s, e, k }] }.
  function frMarks(card) {
    if (card.marks) { return card.marks; }
    var terms = card.terms || [], placed = dict(), out = dict();
    function longest(t) { return (t.forms || []).reduce(function (m, f) { return Math.max(m, f.length); }, 0); }
    var order = terms.map(function (t, i) { return i; }).sort(function (a, b) { return longest(terms[b]) - longest(terms[a]); });
    FR_FIELDS.forEach(function (f) {
      var text = frField(card, f), low = text.toLowerCase(), spans = [];
      order.forEach(function (k) {
        if (placed[k]) { return; }
        var best = null;
        (terms[k].forms || []).forEach(function (form) {
          var lf = form.toLowerCase(), at = 0, i;
          while (lf && (i = low.indexOf(lf, at)) >= 0) {
            at = i + 1;
            if (!frBoundary(text, i, i + lf.length)) { continue; }
            if (spans.some(function (x) { return i < x.e && x.s < i + lf.length; })) { continue; }
            if (!best || i < best.s) { best = { s: i, e: i + lf.length, k: k }; }
            break;
          }
        });
        if (best) { spans.push(best); placed[k] = true; }
      });
      out[f] = spans.sort(function (a, b) { return a.s - b.s; });
    });
    card.marks = out;
    return out;
  }
  // A text onto lines no wider than `width`: [start, end] ranges of the text. A word wider than a line is broken, never cut.
  function frLines(text, width, size, weight) {
    var out = [], re = /\S+/g, m, ls = -1, le = -1;
    while ((m = re.exec(text))) {
      var ws = m.index, we = ws + m[0].length;
      if (ls < 0) { ls = ws; le = we; }
      else if (measure(text.slice(ls, we), size, weight) <= width) { le = we; }
      else { out.push([ls, le]); ls = ws; le = we; }
      while (le - ls > 1 && measure(text.slice(ls, le), size, weight) > width) {
        var k = ls + 1;
        while (k < le && measure(text.slice(ls, k + 1), size, weight) <= width) { k++; }
        out.push([ls, k]); ls = k;
      }
    }
    if (ls >= 0 && le > ls) { out.push([ls, le]); }
    return out;
  }
  // One line's pieces: plain, and the terms among them.
  function frRuns(text, a, b, spans) {
    var runs = [], at = a;
    spans.forEach(function (sp) {
      var s = Math.max(sp.s, a), e = Math.min(sp.e, b);
      if (e <= s) { return; }
      if (s > at) { runs.push({ t: text.slice(at, s), s: at, e: s, k: null }); }
      runs.push({ t: text.slice(s, e), s: s, e: e, k: sp.k });
      at = e;
    });
    if (at < b) { runs.push({ t: text.slice(at, b), s: at, e: b, k: null }); }
    return runs;
  }
  function frDims(fs) {
    var ts = fs * 1.35, hs = fs * 0.86;
    return { fs: fs, ts: ts, hs: hs, ps: fs * 0.8, lh: fs * 1.38, tlh: ts * 1.28, hlh: hs * 1.4, pad: fs, gap: fs * 0.9, hgap: fs * 0.3 };
  }
  function frCtx(base, bare) {
    return { d: base.d, card: base.card, marks: bare ? dict() : base.marks, open: bare ? dict() : base.open, prims: [], items: [],
             anchors: dict(), reveals: dict(), within: base.within || null };
  }
  function frMove(o, dx, dy) {
    if (o.pts) { o.pts = o.pts.map(function (q) { return [q[0] + dx, q[1] + dy]; }); }
    if (o.lines) { o.lines = o.lines.map(function (q) { return { x: q.x + dx, y: q.y + dy, text: q.text, w: q.w }; }); }
    if (o.x !== undefined) { o.x += dx; }
    if (o.y !== undefined) { o.y += dy; }
    if (o.cx !== undefined) { o.cx += dx; o.cy += dy; }
    return o;
  }
  function frPlace(dst, src, dx, dy) {
    src.prims.forEach(function (p) { dst.prims.push(frMove(p, dx, dy)); });
    src.items.forEach(function (p) { dst.items.push(frMove(p, dx, dy)); });
    Object.keys(src.anchors).forEach(function (k) { dst.anchors[k] = src.anchors[k] + dy; });
    Object.keys(src.reveals).forEach(function (k) { dst.reveals[k] = frMove(src.reveals[k], dx, dy); });
  }
  function frItem(c, kind, sec, x, y, w, h) {
    var it = { id: sec + ' ' + kind, kind: kind, sec: sec, x: x, y: y, w: w, h: h };
    if (c.within) { it.within = c.within; }
    c.items.push(it);
    return it;
  }
  // A run of words at (x, y): lines of height lh, the first place of each term marked and pressable; a term pressed
  // open puts its meaning in a box right under the line it begins on. Gives the y below the last line.
  function frText(c, x, y, width, text, field, o) {
    var d = c.d, size = o.size || d.fs, weight = o.weight || 400, lh = o.lh || d.lh, part = o.part || 'body';
    var spans = field && c.marks[field] ? c.marks[field] : [], seen = dict();
    frLines(text, width, size, weight).forEach(function (rg) {
      var base = y + (lh - size) / 2 + size * 0.8, runs = frRuns(text, rg[0], rg[1], spans), openHere = false;
      c.prims.push({ k: 'text', x: x, y: base, size: size, weight: weight, fill: o.fill || '#202124', runs: runs, sec: o.sec, part: part });
      frItem(c, 'text', o.sec, x, base - size * 0.8, measure(text.slice(rg[0], rg[1]), size, weight), size);
      runs.forEach(function (r) {
        if (r.k === null) { return; }
        var rx = x + measure(text.slice(rg[0], r.s), size, weight), rw = measure(text.slice(r.s, r.e), size, weight);
        c.prims.push({ k: 'hit', act: 'term', term: r.k, open: c.open.term === r.k, x: rx, y: base - size * 0.85, w: rw, h: size * 1.2,
                       label: 'What “' + c.card.terms[r.k].term + '” means', sec: o.sec, part: part });
        if (!seen[r.k]) { seen[r.k] = true; c.anchors['t' + r.k] = base; openHere = openHere || c.open.term === r.k; }
      });
      y += lh;
      if (openHere) { y = frPopup(c, x, y, width, c.card.terms[c.open.term], o); }
    });
    return y;
  }
  function frPopup(c, x, y, width, term, o) {
    var d = c.d, pad = d.fs * 0.6, sub = frCtx(c, true), ix = x + d.fs * 0.8, iw = width - d.fs * 0.8, top = y + d.fs * 0.15, yy = top + pad;
    sub.within = 'popup';
    var inner = { sec: o.sec, part: o.part || 'body' };
    yy = frText(sub, ix + pad, yy, iw - 2 * pad, term.term, null, Object.assign({ weight: 700 }, inner));
    yy = frText(sub, ix + pad, yy, iw - 2 * pad, term.meaning, null, inner);
    if (term.here) { yy = frText(sub, ix + pad, yy, iw - 2 * pad, 'Here: ' + term.here, null, inner); }
    var h = yy - top + pad * 0.5;
    c.prims.push({ k: 'box', x: ix, y: top, w: iw, h: h, rx: 5, fill: '#F1F3F4', stroke: FR_LINE, sw: 1, sec: o.sec, part: o.part || 'body' });
    frItem(c, 'popup', o.sec, ix, top, iw, h);
    frPlace(c, sub, 0, 0);
    c.reveals.term = { x: ix, y: top, w: iw, h: h };
    return top + h + d.fs * 0.3;
  }
  function frHead(c, x, y, label, sec, fill, more) {
    var d = c.d, base = y + (d.hlh - d.hs) / 2 + d.hs * 0.8, w = measure(label, d.hs, 700);
    c.prims.push({ k: 'text', x: x, y: base, size: d.hs, weight: 700, fill: fill || FR_GREY, runs: [{ t: label, s: 0, e: label.length, k: null }], sec: sec, part: 'head' });
    if (more !== false) { c.prims.push({ k: 'more', x: x + w + d.fs * 0.3, y: base, size: d.hs, sec: sec, part: 'head' }); }
    frItem(c, 'text', sec, x, base - d.hs * 0.8, w, d.hs);
    return y + d.hlh + d.hgap;
  }
  function frSection(c, x, y, width, sec, label, field) {
    var text = frField(c.card, field);
    if (!text) { return y; }
    y = frHead(c, x, y, label, sec);
    return frText(c, x, y, width, text, field, { sec: sec, part: 'body' }) + c.d.gap;
  }
  function frWhere(c, x, y, width) {
    var d = c.d, list = c.card.where || [];
    if (!list.length) { return y; }
    y = frHead(c, x, y, 'Where in the code', 'where');
    list.forEach(function (w) { y = frLink(c, x, y, width, w, 'where') + d.fs * 0.1; });
    return y + d.gap;
  }
  // One link for a place, however many lines its words wrap to: { t: words, h: where it goes }. Gives the y below it.
  function frLink(c, x, y, width, w, sec) {
    var d = c.d, lines = [];
    frLines(w.t, width, d.fs, 400).forEach(function (rg) {
      var base = y + (d.lh - d.fs) / 2 + d.fs * 0.8, part = w.t.slice(rg[0], rg[1]), pw = measure(part, d.fs, 400);
      lines.push({ x: x, y: base, text: part, w: pw });
      frItem(c, 'text', sec, x, base - d.fs * 0.8, pw, d.fs);
      y += d.lh;
    });
    c.prims.push({ k: 'link', x: x, y: lines[0].y, size: d.fs, text: w.t, lines: lines, href: w.h, sec: sec, part: 'body' });
    return y;
  }
  function frHeader(c, x, y, width) {
    var d = c.d, card = c.card, ph = d.ps * 1.7, pw = measure(card.sevLabel, d.ps, 700) + d.ps * 1.4;
    c.prims.push({ k: 'pill', x: x, y: y, w: pw, h: ph, fill: card.sevColour || C.sev[card.sev] || FR_GREY, text: card.sevLabel, size: d.ps, sec: 'title', part: 'head' });
    frItem(c, 'pill', 'title', x, y, pw, ph);
    if (card.n) {
      var label = 'Issue ' + card.n + '.', lx = x + pw + d.fs * 0.6, base = y + ph / 2 + d.fs * 0.35;
      c.prims.push({ k: 'text', x: lx, y: base, size: d.fs, weight: 700, fill: FR_GREY, runs: [{ t: label, s: 0, e: label.length, k: null }], sec: 'title', part: 'head' });
      frItem(c, 'text', 'title', lx, base - d.fs * 0.8, measure(label, d.fs, 700), d.fs);
    }
    return frText(c, x, y + ph + d.fs * 0.5, width, card.title, 'title', { size: d.ts, weight: 700, lh: d.tlh, sec: 'title', part: 'head' }) + d.gap * 0.4;
  }
  // The green callout, laid out from its own corner (0, 0): { sub, w, h }.
  // `ringed`: no line could be drawn from it to the problem without touching the machine, so the problem wears a ring of its
  // own colour and dash in the drawing, and the callout says so in words.
  function frCallout(c, w, ringed) {
    var d = c.d, pad = d.fs * 0.7, sub = frCtx(c), y = pad;
    sub.within = 'callout';
    y = frHead(sub, pad, y, 'What to do', 'todo', FR_GREEN);
    y = frText(sub, pad, y, w - 2 * pad, c.card.todo, 'todo', { sec: 'todo', part: 'body' });
    if (ringed) { y = frText(sub, pad, y + d.fs * 0.15, w - 2 * pad, FR_RING_NOTE, null, { sec: 'todo', part: 'body', fill: FR_GREEN, weight: 700 }); }
    var h = y + pad * 0.6;
    sub.prims.unshift({ k: 'box', x: 0, y: 0, w: w, h: h, rx: 6, fill: '#F1F8F5', stroke: FR_GREEN, dash: '6 4', sw: 1.6, sec: 'todo', part: 'head' });
    sub.within = null;
    frItem(sub, 'callout', 'todo', 0, 0, w, h);
    return { sub: sub, w: w, h: h };
  }
  function frFoot(c, x, y, width) {
    var d = c.d, t = c.card.tech || {};
    y = frSection(c, x, y, width, 'sure', 'How sure we are', 'sure');
    var open = !!c.open.tech, label = 'Technical detail ' + (open ? '▾' : '▸'), rh = d.lh + d.fs * 0.5, w = measure(label, d.fs, 700) + d.fs * 1.2;
    c.prims.push({ k: 'hit', act: 'tech', open: open, x: x, y: y, w: w, h: rh, label: 'Technical detail', sec: 'tech', part: 'head' });
    c.prims.push({ k: 'text', x: x + d.fs * 0.6, y: y + rh / 2 + d.fs * 0.35, size: d.fs, weight: 700, fill: '#202124',
                   runs: [{ t: label, s: 0, e: label.length, k: null }], sec: 'tech', part: 'head' });
    frItem(c, 'text', 'tech', x, y, w, rh);
    c.anchors.tech = y;
    y += rh;
    if (open) {
      var top = y;
      y += d.hgap;
      [['Check', (t.check || '') + (t.id ? ' · ' + t.id : ''), null], ['Machine', t.machine, null], ['What the tool said', t.said, 'said'], ['Path', t.path, null],
       ['Suggested fix', t.suggestion, 'suggestion'], ['Verifier’s ruling', t.ruling, 'ruling']].forEach(function (r) {
        if (!r[1]) { return; }
        y = frHead(c, x, y, r[0], 'tech', null, false);
        y = (typeof r[1] === 'object' ? frLink(c, x, y, width, r[1], 'tech') : frText(c, x, y, width, r[1], r[2], { sec: 'tech', part: 'body' })) + d.fs * 0.3;
      });
      c.reveals.tech = { x: x, y: top, w: width, h: y - top };
    }
    return y;
  }

  /* The problem the callout points at: the worst flagged stage, else the worst flagged path, else the last path of the way
     to the problem. { kind, id, rect, rad, sev }, the rectangle in the machine's own coordinates (a path: its words). */
  function frTarget(g, lay) {
    var best = null;
    function consider(kind, id, sev) { if (sev && (!best || SEV_RANK[sev] < SEV_RANK[best.sev])) { best = { kind: kind, id: id, sev: sev }; } }
    (g.states || []).forEach(function (s) { consider('state', s.id, s.sev); });
    (g.edges || []).forEach(function (e) { consider('edge', e.n, e.sev); });
    if (!best && g.path && g.path.length) { best = { kind: 'edge', id: g.path[g.path.length - 1], sev: null }; }
    if (!best) { return null; }
    var i, it;
    if (best.kind === 'state') {
      for (i = 0; i < lay.boxes.length; i++) {
        it = lay.boxes[i].it;
        if (it.kind === 'state' && it.id === best.id) {
          best.rect = { x: lay.boxes[i].cx - it.hw, y: lay.boxes[i].cy - it.hh, w: 2 * it.hw, h: 2 * it.hh }; best.rad = it.orad;
          return best;
        }
      }
      return null;
    }
    function words(at, lab) { return { x: at.x - lab.w / 2, y: at.y - lab.h / 2, w: lab.w, h: lab.h }; }
    for (i = 0; i < lay.edges.length; i++) {
      var ed = lay.edges[i], e = ed.e || {};
      if (e.start || e.link || e.fail || (e.ns || []).indexOf(best.id) < 0) { continue; }
      if (ed.labelAt && ed.lab) { best.rect = words(ed.labelAt, ed.lab); best.rad = 0; return best; }
      var mid = ed.pts[Math.floor(ed.pts.length / 2)];
      best.rect = { x: mid[0] - 4, y: mid[1] - 4, w: 8, h: 8 }; best.rad = 0;
      return best;
    }
    for (i = 0; i < lay.boxes.length; i++) {
      it = lay.boxes[i].it;
      var rings = it.rings || [];
      for (var j = 0; j < rings.length; j++) {
        if ((rings[j].e.ns || []).indexOf(best.id) >= 0) { best.rect = words(rings[j].at, rings[j].lab); best.rad = 0; return best; }
      }
    }
    return null;
  }
  // A clear way from the problem out to the top or foot of the machine, so the callout can stand outside it: a path of
  // orthogonal steps over a grid, LEAD_CLEAR from every other stage, box, word block and line (LEAD_OWN from the path
  // pointed at, which it may stand beside). Fewest steps, then fewest turns. { pts, side, xe } or null.
  function frRoute(lay, tgt, clear) {
    var W = lay.w, H = lay.h, X = ROUTE_EDGE, cs = Math.max(4, Math.ceil(Math.sqrt((W + 2 * X) * (H + 2 * X) / ROUTE_CELLS)));
    var gx = -X, gy = -X, cols = Math.ceil((W + 2 * X) / cs), rows = Math.ceil((H + 2 * X) / cs), blocked = new Uint8Array(cols * rows);
    function cx(c) { return gx + (c + 0.5) * cs; }
    function cy(r) { return gy + (r + 0.5) * cs; }
    function blockRect(r, m) {
      var c0 = Math.max(0, Math.ceil((r.x - m - gx) / cs - 0.5)), c1 = Math.min(cols - 1, Math.floor((r.x + r.w + m - gx) / cs - 0.5));
      var r0 = Math.max(0, Math.ceil((r.y - m - gy) / cs - 0.5)), r1 = Math.min(rows - 1, Math.floor((r.y + r.h + m - gy) / cs - 0.5));
      for (var rr = r0; rr <= r1; rr++) { for (var c = c0; c <= c1; c++) { blocked[rr * cols + c] = 1; } }
    }
    function blockSeg(p, q, m) {
      var c0 = Math.max(0, Math.floor((Math.min(p[0], q[0]) - m - gx) / cs - 0.5)), c1 = Math.min(cols - 1, Math.ceil((Math.max(p[0], q[0]) + m - gx) / cs - 0.5));
      var r0 = Math.max(0, Math.floor((Math.min(p[1], q[1]) - m - gy) / cs - 0.5)), r1 = Math.min(rows - 1, Math.ceil((Math.max(p[1], q[1]) + m - gy) / cs - 0.5));
      var dx = q[0] - p[0], dy = q[1] - p[1], L2 = dx * dx + dy * dy;
      for (var rr = r0; rr <= r1; rr++) {
        for (var c = c0; c <= c1; c++) {
          var t = L2 ? Math.max(0, Math.min(1, ((cx(c) - p[0]) * dx + (cy(rr) - p[1]) * dy) / L2)) : 0;
          if (Math.hypot(cx(c) - (p[0] + t * dx), cy(rr) - (p[1] + t * dy)) < m) { blocked[rr * cols + c] = 1; }
        }
      }
    }
    function blockLine(pts, m) { for (var i = 0; pts && i + 1 < pts.length; i++) { blockSeg(pts[i], pts[i + 1], m); } }
    function words(at, lab) { return { x: at.x - lab.w / 2, y: at.y - lab.h / 2, w: lab.w, h: lab.h }; }
    function mine(ns) { return tgt.kind === 'edge' && (ns || []).indexOf(tgt.id) >= 0; }
    lay.edges.forEach(function (ed) {
      var e = ed.e || {}, own = !e.start && !e.link && !e.fail && mine(e.ns);
      blockLine(ed.pts, own ? LEAD_OWN : clear);
      if (ed.labelAt && ed.lab && !own) { blockRect(words(ed.labelAt, ed.lab), clear); }
    });
    lay.boxes.forEach(function (b) {
      var it = b.it;
      if (it.kind === 'state' && !(tgt.kind === 'state' && it.id === tgt.id)) { blockRect({ x: b.cx - it.hw, y: b.cy - it.hh, w: 2 * it.hw, h: 2 * it.hh }, clear); }
      if (it.kind === 'startdot' || it.kind === 'any') { blockRect({ x: b.cx - it.R, y: b.cy - it.R, w: 2 * it.R, h: 2 * it.R }, clear); }
      if (it.kind === 'any' && it.capAt) { blockRect({ x: it.capAt.x - it.capW / 2, y: it.capAt.y - it.capH / 2, w: it.capW, h: it.capH }, clear); }
      if (it.kind === 'bbox') { blockRect({ x: b.cx - it.rw / 2, y: b.cy - it.rh / 2 - 16, w: Math.max(it.rw, it.kindW || 0), h: it.rh + 16 }, clear); }
      (it.rings || []).forEach(function (rg) {
        var own = mine(rg.e.ns);
        blockLine(rg.pts, own ? LEAD_OWN : clear);
        if (!own) { blockRect(words(rg.at, rg.lab), clear); }
      });
    });
    // Where it can leave the problem: straight out from the middle stretch of each side (not the rounded corners)
    var T = tgt.rect, rad = tgt.rad || 0, starts = [], c, r;
    function start(c0, r0, dir, px, py) {
      if (c0 >= 0 && c0 < cols && r0 >= 0 && r0 < rows && !blocked[r0 * cols + c0]) { starts.push({ c: c0, r: r0, dir: dir, p: [px, py] }); }
    }
    var c0 = Math.max(0, Math.floor((T.x - 4 * cs - gx) / cs)), c1 = Math.min(cols - 1, Math.ceil((T.x + T.w + 4 * cs - gx) / cs));
    var r0 = Math.max(0, Math.floor((T.y - 4 * cs - gy) / cs)), r1 = Math.min(rows - 1, Math.ceil((T.y + T.h + 4 * cs - gy) / cs));
    for (r = r0; r <= r1; r++) {
      for (c = c0; c <= c1; c++) {
        var x = cx(c), y = cy(r), inX = x >= T.x + rad + 1 && x <= T.x + T.w - rad - 1, inY = y >= T.y + rad + 1 && y <= T.y + T.h - rad - 1;
        if (inX && y < T.y - 2 && y >= T.y - 2 - cs) { start(c, r, 0, x, T.y); }
        if (inX && y > T.y + T.h + 2 && y <= T.y + T.h + 2 + cs) { start(c, r, 2, x, T.y + T.h); }
        if (inY && x < T.x - 2 && x >= T.x - 2 - cs) { start(c, r, 3, T.x, y); }
        if (inY && x > T.x + T.w + 2 && x <= T.x + T.w + 2 + cs) { start(c, r, 1, T.x + T.w, y); }
      }
    }
    if (!starts.length) { return null; }
    var DX = [0, 1, 0, -1], DY = [-1, 0, 1, 0], cost = new Float32Array(cols * rows * 4).fill(Infinity), from = new Int32Array(cols * rows * 4).fill(-1);
    var heapF = [], heapV = [];
    function push(f, v) {
      var i = heapF.length;
      heapF.push(f); heapV.push(v);
      while (i > 0) {
        var p = (i - 1) >> 1;
        if (heapF[p] <= heapF[i]) { break; }
        var tf = heapF[p], tv = heapV[p]; heapF[p] = heapF[i]; heapV[p] = heapV[i]; heapF[i] = tf; heapV[i] = tv; i = p;
      }
    }
    function pop() {
      var top = heapV[0], lf = heapF.pop(), lv = heapV.pop();
      if (heapF.length) {
        heapF[0] = lf; heapV[0] = lv;
        var i = 0, n = heapF.length;
        for (;;) {
          var a = 2 * i + 1, b = a + 1, m = i;
          if (a < n && heapF[a] < heapF[m]) { m = a; }
          if (b < n && heapF[b] < heapF[m]) { m = b; }
          if (m === i) { break; }
          var tf = heapF[m], tv = heapV[m]; heapF[m] = heapF[i]; heapV[m] = heapV[i]; heapF[i] = tf; heapV[i] = tv; i = m;
        }
      }
      return top;
    }
    function h(row) { return Math.min(row, rows - 1 - row); }
    starts.forEach(function (s) {
      var v = (s.r * cols + s.c) * 4 + s.dir;
      cost[v] = 0; push(h(s.r), v);
    });
    var goal = -1, steps = 0;
    while (heapF.length && steps++ < ROUTE_STEPS) {
      var v = pop(), dir = v & 3, cell = v >> 2, row = Math.floor(cell / cols), col = cell - row * cols;
      if (row === 0 || row === rows - 1) { goal = v; break; }
      for (var nd = 0; nd < 4; nd++) {
        if (nd === ((dir + 2) & 3)) { continue; }
        var nc = col + DX[nd], nr = row + DY[nd];
        if (nc < 0 || nc >= cols || nr < 0 || nr >= rows || blocked[nr * cols + nc]) { continue; }
        var nv = (nr * cols + nc) * 4 + nd, g2 = cost[v] + 1 + (nd === dir ? 0 : ROUTE_TURN);
        if (g2 < cost[nv]) { cost[nv] = g2; from[nv] = v; push(g2 + h(nr), nv); }
      }
    }
    if (goal < 0) { return null; }
    var cells = [], v2 = goal;
    while (v2 >= 0) { cells.push(v2); v2 = from[v2]; }
    cells.reverse();
    var first = starts.filter(function (s) { return (s.r * cols + s.c) * 4 + s.dir === cells[0]; })[0];
    var pts = [first.p];
    cells.forEach(function (w) {
      var cell2 = w >> 2, rr = Math.floor(cell2 / cols), cc = cell2 - rr * cols;
      pts.push([cx(cc), cy(rr)]);
    });
    var out = [pts[0]];  // only the corners
    for (var i = 1; i < pts.length; i++) {
      var a = out[out.length - 1], b = pts[i], n = pts[i + 1];
      if (n && ((a[0] === b[0] && b[0] === n[0]) || (a[1] === b[1] && b[1] === n[1]) ||
                (Math.abs(a[0] - b[0]) < 0.01 && Math.abs(b[0] - n[0]) < 0.01) || (Math.abs(a[1] - b[1]) < 0.01 && Math.abs(b[1] - n[1]) < 0.01))) { continue; }
      out.push(b);
    }
    var last = out[out.length - 1];
    return { pts: out, side: last[1] < H / 2 ? 'top' : 'bottom', xe: last[0] };
  }
  function frRouteFor(g, lay) {  // worked out once for a layout
    if (!lay.frameRoute) {
      var tgt = frTarget(g, lay);
      // Measured on the fixture report: where no way exists at LEAD_CLEAR none exists at 4.5 either (the lines of those
      // machines stand 5 to 7px apart), and a line that fits only at 2.5 is a line that looks like it touches. So no looser try:
      // the problem is ringed, and the callout says so.
      lay.frameRoute = { target: tgt, route: tgt ? frRoute(lay, tgt, LEAD_CLEAR) : null };
    }
    return lay.frameRoute;
  }

  /* The frame laid out one way, 'wide' (the four sections in a column on the right of the machine) or 'tall' (stacked
     above it): { fs, arr, x0, y0, w, h, prims, items, anchors, reveal, leader, callout, ring }. `info` is frRouteFor's. */
  function frArrange(card, lay, info, o, arr) {
    var fs = o.fs, d = frDims(fs), W = lay.w, H = lay.h, wide = arr === 'wide';
    var base = { d: d, card: card, marks: frMarks(card), open: o.open || dict(), within: null };
    var Wcol = (o.colw || 30) * fs, G = 2 * fs, Wi = Math.max(wide ? W + G + Wcol : W, 26 * fs);
    var xl = wide ? 0 : (W - Wi) / 2, Wt = Math.min(Wi, 50 * fs), xb = wide ? xl + Wi - Wcol : xl, Wb = wide ? Wcol : Wt;
    var route = info && info.route, target = info && info.target, above = !!route && route.side === 'top';
    // Beside the machine the title, the sections and the foot all stand in the column, so the machine loses width and no height.
    var head = frCtx(base), hh = wide ? frHeader(head, xb, 0, Wcol) : frHeader(head, xl, 0, Wt);
    var secs = frCtx(base), sy = 0;
    sy = frSection(secs, xb, sy, Wb, 'sum', 'Summary', 'summary');
    sy = frSection(secs, xb, sy, Wb, 'why', 'Why it matters', 'why');
    sy = frSection(secs, xb, sy, Wb, 'impact', 'If it is not fixed', 'impact');
    sy = frWhere(secs, xb, sy, Wb);
    var secH = sy > 0 ? sy - d.gap : 0;
    var cw = Math.min(Wi, 28 * fs), co = frCallout(base, cw, !route && !!target), gapC = Math.max(1.8 * fs, ROUTE_EDGE + 12);
    var cx0 = xl;
    if (route) {
      cx0 = Math.max(xl, Math.min(xl + Wi - cw, route.xe - cw / 2));
      cx0 = Math.max(xl, Math.min(cx0, route.xe - fs, xl + Wi - cw));
      cx0 = Math.min(Math.max(cx0, route.xe - cw + fs), xl + Wi - cw);
    }
    var out = frCtx(base), y = 0, my, yb, callTop = 0, ybM = 0;
    var foot = frCtx(base), fh = wide ? frFoot(foot, xb, 0, Wcol) : frFoot(foot, xl, 0, Wt);
    if (!wide) {
      frPlace(out, head, 0, y);
      y += hh;
      if (secH) { frPlace(out, secs, 0, y); y += secH + d.gap; }
      if (above) { callTop = y; frPlace(out, co.sub, cx0, y); y += co.h + gapC; }
      my = y; yb = my + H; ybM = yb;
    } else {
      if (above) { callTop = y; frPlace(out, co.sub, cx0, y); y += co.h + gapC; }
      my = y;
      var colH = hh + (secH ? secH + d.gap : 0) + fh;
      frPlace(out, head, 0, my);
      if (secH) { frPlace(out, secs, 0, my + hh); }
      frPlace(out, foot, 0, my + hh + (secH ? secH + d.gap : 0));
      yb = my + Math.max(H, colH); ybM = my + H;
    }
    var leadTo = null;
    if (above) { leadTo = callTop + co.h; }
    else {
      // under the machine; where the column stands in its way, under the column too
      var under = wide && cx0 + cw > xb - fs ? yb : ybM;
      callTop = under + (route ? gapC : d.gap);
      frPlace(out, co.sub, cx0, callTop);
      leadTo = callTop;
      yb = Math.max(yb, callTop + co.h);
    }
    y = wide ? yb : yb + d.gap;
    if (!wide) {
      frPlace(out, foot, 0, y);
      y += fh;
    }
    var fr = { fs: fs, arr: arr, colw: wide ? (o.colw || 30) : 0, x0: xl - d.pad, y0: -my - d.pad, w: Wi + 2 * d.pad, h: y + 2 * d.pad, prims: out.prims, items: out.items,
               anchors: out.anchors, reveals: out.reveals, leader: null, callout: { x: cx0, y: leadTo - (above ? co.h : 0) - my, w: cw, h: co.h }, ring: null, target: target };
    fr.prims.forEach(function (p) { frMove(p, 0, -my); });
    fr.items.forEach(function (p) { frMove(p, 0, -my); });
    Object.keys(fr.anchors).forEach(function (k) { fr.anchors[k] -= my; });
    Object.keys(fr.reveals).forEach(function (k) { frMove(fr.reveals[k], 0, -my); });
    fr.prims.unshift({ k: 'border', x: fr.x0, y: fr.y0, w: fr.w, h: fr.h, rx: fs * 0.8, sec: 'frame', part: 'head' });
    if (route && target) {
      fr.leader = route.pts.concat([[route.xe, leadTo - my]]);
      fr.prims.push({ k: 'leader', pts: fr.leader, sec: 'todo', part: 'head' });
    } else if (target) {  // no clear way out: the problem itself is ringed in the callout's colour
      var T = target.rect, m = 7;
      fr.ring = { x: T.x - m, y: T.y - m, w: T.w + 2 * m, h: T.h + 2 * m, rx: (target.rad || 0) + m };
      fr.prims.push({ k: 'ring', x: fr.ring.x, y: fr.ring.y, w: fr.ring.w, h: fr.ring.h, rx: fr.ring.rx, sec: 'todo', part: 'head' });
    }
    return fr;
  }
  // The frame at the better of its two arrangements: the one that lets the whole fit larger (`scaleOf` gives the scale
  // a { w, h } fits at); a tie goes to text above a wide machine and beside a tall one. `o.arr` holds one arrangement.
  function frBest(card, lay, o, scaleOf) {
    if (o.arr) { return frArrange(card, lay, o.route, o, o.arr); }  // (`o.colw` is the column's width, in text sizes)
    var a = frArrange(card, lay, o.route, o, 'wide'), b = frArrange(card, lay, o.route, o, 'tall');
    var sa = scaleOf(a), sb = scaleOf(b);
    if (Math.abs(sa - sb) < 1e-6) { return lay.w >= lay.h ? b : a; }
    return sb > sa ? b : a;
  }
  /* The machine and the words share one view, and the machine comes first. A drawing opens whole, so every unit of room the
     words take is room the machine loses. The text size is therefore solved against what the machine alone would get (`ref`,
     the scale it fits at with no frame, the better way round): the words are made as large as they can be, up to FR_BODY px on
     screen, while the machine keeps FR_KEEP of that scale. If the words can then be at least FR_MIN_PX they are read as they
     open; if not, the machine wins and the text is sized to fold to its headings (FR_FOLD_PX), unfolding as the reader zooms.
     The largest text size that holds is found by bisection (the machine's scale only falls, and the words' size on screen
     only rises, as the text grows). */
  function frSolveArr(card, lay, scaleOf, o, arr, need) {
    function at(fs) {
      var f = frArrange(card, lay, o.route, Object.assign({}, o, { fs: fs }), arr), s = Math.max(0.02, scaleOf(f));
      return { f: f, s: s, px: fs * s };
    }
    function largest(ok) {  // the largest text size in [FR_MIN_FS, FR_CAP] that holds, or the smallest when none does
      var hi = FR_CAP, top = at(hi);
      if (ok(top)) { return top; }
      var lo = FR_MIN_FS, best = at(lo);
      for (var i = 0; i < 9; i++) {
        var mid = (lo + hi) / 2, p = at(mid);
        if (ok(p)) { lo = mid; best = p; } else { hi = mid; }
      }
      return best;
    }
    var p = largest(function (q) { return q.s >= need && q.px <= FR_BODY; }), folded = false;
    if (p.px < FR_MIN_PX) {
      p = largest(function (q) { return q.s >= need && q.px <= FR_FOLD_PX; }); folded = true;
      if (p.px < FR_FLOOR_PX) {
        // Folded words that small cannot be seen. The machine may give up the last of its margin (down to FR_HARD of its own
        // size, still past the 85% line) so that the headings are at least FR_FLOOR_PX; where even that cannot be had, the
        // machine keeps FR_HARD and the headings are as large as it leaves.
        var hardNeed = need * FR_HARD / FR_KEEP, fl = at(FR_MIN_FS), lo2 = FR_MIN_FS, hi2 = FR_CAP, i2, m2, q2;
        for (i2 = 0; i2 < 12; i2++) { m2 = (lo2 + hi2) / 2; q2 = at(m2); if (q2.px >= FR_FLOOR_PX) { hi2 = m2; } else { lo2 = m2; } }
        q2 = at(hi2);
        if (q2.s >= hardNeed) { p = q2; }
        else {
          lo2 = FR_MIN_FS;
          for (i2 = 0; i2 < 12; i2++) { m2 = (lo2 + hi2) / 2; q2 = at(m2); if (q2.s >= hardNeed) { lo2 = m2; fl = q2; } else { hi2 = m2; } }
          p = fl;
        }
      }
    }
    return { f: p.f, s: p.s, px: p.px, folded: folded };
  }
  // How good a choice is, as a comparable list: words that read with the machine kept first (larger words, then larger
  // machine), then a machine kept with its words folded, then a machine that was not kept.
  function frRank(sc) {
    var kept = sc.s >= sc.need * FR_HARD / FR_KEEP - 1e-9;
    return [kept && !sc.folded ? 2 : (kept ? 1 : 0), kept && !sc.folded ? Math.round(sc.px * 2) : (kept ? Math.round(Math.min(sc.px, FR_FLOOR_PX) * 2) : 0), sc.s];
  }
  function frCompare(a, b) {  // > 0 when `a` is the better
    var x = frRank(a), y = frRank(b);
    for (var i = 0; i < x.length; i++) { if (Math.abs(x[i] - y[i]) > 1e-9) { return x[i] - y[i]; } }
    return 0;
  }
  // `o.lock` is a text size to keep (the frame opened or closed something: the words must not change size under the reader),
  // with `o.arr` the arrangement it had. `o.ref` is the machine's own best scale (default: this layout's alone).
  function frameSolve(card, lay, scaleOf, o) {
    o = Object.assign({}, o || {});
    if (o.lock) {
      var kept = frBest(card, lay, Object.assign({}, o, { fs: o.lock }), scaleOf), ks = scaleOf(kept);
      kept.score = { s: ks, px: o.lock * ks, need: FR_KEEP * (o.ref || scaleOf({ w: lay.w, h: lay.h })), folded: o.lock * ks < FR_LOD };
      return kept;
    }
    var ref = o.ref || scaleOf({ w: lay.w, h: lay.h }), need = FR_KEEP * ref, best = null;
    // The ways the words can stand: above the machine, or in a column on its right, the column narrow or wide (a wide column
    // is shorter, which a machine tall for its room needs). The first of equals wins: above a wide machine, beside a tall one.
    var ways = [['tall', 0], ['wide', 30], ['wide', 44], ['wide', 60]];
    if (lay.w < lay.h) { ways.push(ways.shift()); }
    ways.forEach(function (w) {
      if (o.arr && o.arr !== w[0]) { return; }
      var r = frSolveArr(card, lay, scaleOf, Object.assign({}, o, { colw: w[1] }), w[0], need), sc = { s: r.s, px: r.px, need: need, folded: r.folded };
      if (!best || frCompare(sc, best.score) > 0) { best = r.f; best.score = sc; }
    });
    return best;
  }
  function frDrawText(parent, p, cls) {
    // The words in the frame are drawn for the eye: a screen reader gets them from the card's own copy (see viewer.css), once.
    var t = el('text', { x: p.x.toFixed(1), y: p.y.toFixed(1), 'font-size': p.size.toFixed(2), 'font-weight': p.weight, fill: p.fill, 'class': cls,
                         'data-sec': p.sec, 'aria-hidden': 'true', style: 'white-space:pre' }, parent);
    if (p.runs.length === 1 && p.runs[0].k === null) { t.textContent = p.runs[0].t; return t; }
    p.runs.forEach(function (r) { el('tspan', r.k === null ? {} : { 'class': 'smv-term' }, t).textContent = r.t; });
    return t;
  }
  function drawFrame(parent, fr) {
    var gr = el('g', { 'class': 'smv-frame', 'data-fs': fr.fs.toFixed(2), 'data-arr': fr.arr }, parent);
    fr.prims.forEach(function (p) {
      var cls = p.part === 'body' ? 'smv-fr-body' : 'smv-fr-head', n;
      if (p.k === 'border') {
        el('rect', { 'class': 'smv-fr-border', x: p.x.toFixed(1), y: p.y.toFixed(1), width: p.w.toFixed(1), height: p.h.toFixed(1), rx: p.rx.toFixed(1),
                     fill: 'none', stroke: FR_LINE, 'stroke-width': 1.25, 'pointer-events': 'none' }, gr);
      } else if (p.k === 'box') {
        el('rect', { 'class': cls, x: p.x.toFixed(1), y: p.y.toFixed(1), width: p.w.toFixed(1), height: p.h.toFixed(1), rx: p.rx, fill: p.fill, stroke: p.stroke,
                     'stroke-width': p.sw, 'stroke-dasharray': p.dash || null, 'data-sec': p.sec, 'aria-hidden': 'true' }, gr);
      } else if (p.k === 'pill') {
        n = el('g', { 'class': cls, 'data-sec': p.sec, 'aria-hidden': 'true' }, gr);
        el('rect', { x: p.x.toFixed(1), y: p.y.toFixed(1), width: p.w.toFixed(1), height: p.h.toFixed(1), rx: (p.h / 2).toFixed(1), fill: p.fill }, n);
        text(n, p.x + p.w / 2, p.y + p.h / 2 + p.size * 0.36, p.text, { 'text-anchor': 'middle', 'font-size': p.size.toFixed(2), 'font-weight': 700, fill: '#FFFFFF' });
      } else if (p.k === 'text') {
        frDrawText(gr, p, cls);
      } else if (p.k === 'more') {  // shown only where the words under a heading have folded away
        n = text(gr, p.x, p.y, '▸', { 'class': 'smv-fr-more', 'font-size': p.size.toFixed(2), 'font-weight': 700, fill: FR_GREY, 'data-sec': p.sec, 'aria-hidden': 'true' });
      } else if (p.k === 'link') {  // one link for the place, over as many lines as its path wraps to; its focus ring is a box round them all
        n = el('a', { href: p.href, 'class': 'smv-fr-link ' + cls, 'aria-label': 'Open ' + p.text + ' in the code' }, gr);
        var ls = p.lines || [{ x: p.x, y: p.y, text: p.text, w: measure(p.text, p.size, 400) }];
        var fx = Math.min.apply(null, ls.map(function (q) { return q.x; })) - 3, fw = Math.max.apply(null, ls.map(function (q) { return q.w; })) + 6;
        var fy = ls[0].y - p.size * 0.95, fh = ls[ls.length - 1].y + p.size * 0.3 - fy;
        el('rect', { 'class': 'smv-fr-focus', x: fx.toFixed(1), y: fy.toFixed(1), width: fw.toFixed(1), height: fh.toFixed(1), rx: 3 }, n);
        ls.forEach(function (q) { text(n, q.x, q.y, q.text, { 'font-size': p.size.toFixed(2), fill: C.focus, 'data-sec': p.sec }); });
      } else if (p.k === 'hit') {
        el('rect', { 'class': 'smv-fr-act ' + cls, x: p.x.toFixed(1), y: p.y.toFixed(1), width: p.w.toFixed(1), height: p.h.toFixed(1), rx: 3, fill: 'rgba(0,0,0,0)',
                     tabindex: 0, role: 'button', 'data-act': p.act, 'data-term': p.term === undefined ? null : p.term, 'data-sec': p.sec,
                     'aria-expanded': p.open ? 'true' : 'false', 'aria-label': p.label }, gr);
      } else if (p.k === 'leader') {
        el('path', { 'class': 'smv-fr-leader', d: roundedPath(p.pts, 5), fill: 'none', stroke: FR_GREEN, 'stroke-width': 1.6, 'stroke-linejoin': 'round', 'data-sec': p.sec }, gr);
        el('circle', { 'class': 'smv-fr-leader', cx: p.pts[0][0].toFixed(1), cy: p.pts[0][1].toFixed(1), r: 3.4, fill: FR_GREEN }, gr);
      } else if (p.k === 'ring') {
        el('rect', { 'class': 'smv-fr-ring', x: p.x.toFixed(1), y: p.y.toFixed(1), width: p.w.toFixed(1), height: p.h.toFixed(1), rx: p.rx.toFixed(1), fill: 'none',
                     stroke: FR_GREEN, 'stroke-width': 1.6, 'stroke-dasharray': '6 4', 'pointer-events': 'none', 'aria-hidden': 'true' }, gr);
      }
    });
    // First in the order of the drawing (so first for a keyboard and a screen reader: the title's links, then the stages), and
    // under the machine, which it never touches.
    if (parent.insertBefore && parent.firstChild !== gr) { parent.insertBefore(gr, parent.firstChild); }
    return gr;
  }

  function draw(g, lay, opts) {
    var uid = opts.uid, ext = opts.ext || { x0: 0, y0: 0, w: lay.w, h: lay.h };
    var onPath = opts.path ? new Set(opts.path) : null;
    var svg = el('svg', { 'class': 'sm smv-svg', viewBox: ext.x0 + ' ' + ext.y0 + ' ' + ext.w + ' ' + ext.h, width: ext.w, height: ext.h,
                          role: 'group', 'aria-label': 'Drawing of ' + g.title + ': ' + g.states.length + ' stages and ' + g.edges.length + ' paths' });
    var defs = el('defs', {}, svg);
    function marker(id, colour) {
      var m = el('marker', { id: id, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 9, markerHeight: 9,
                             markerUnits: 'userSpaceOnUse', orient: 'auto-start-reverse' }, defs);
      el('path', { d: 'M0.5 1 L9 5 L0.5 9 Z', fill: colour }, m);
      return 'url(#' + id + ')';
    }
    var markers = dict();
    function arrow(colour) { if (!markers[colour]) { markers[colour] = marker(uid + '-a' + Object.keys(markers).length, colour); } return markers[colour]; }
    var view = el('g', { 'class': 'smv-view' }, svg);
    var lineLayer = el('g', {}, view), labelLayer = el('g', {}, view), boxLayer = el('g', {}, view), portLayer = el('g', {}, view);
    function edgeStyle(e) {
      var sev = e.sev, colour = sev ? C.sev[sev] : C.line, width = sev && SEV_RANK[sev] <= 2 ? 2.25 : 1.5, txt = C.text;
      if (onPath) {
        if ((e.ns || [e.n]).some(function (n) { return onPath.has(n); })) { width += 0.75; if (!sev || SEV_RANK[sev] > 2) { colour = C.focus; } }
        else { colour = C.quiet; txt = C.quietText; width = 1.25; }
      }
      return { colour: colour, width: width, txt: txt };
    }
    function edgeGroup(e, layer) {  // one line; in numbers only it may carry several paths, each its own button in the label
      var words = e.list.map(function (x) { return x.n + '. ' + (x.sentence || x.label || ''); }).join('\n');
      var grp = el('g', { 'class': 'edge', 'data-n': e.n, 'data-ns': e.ns.join(' '), 'aria-hidden': 'true' }, layer);
      el('title', {}, grp).textContent = words;
      return grp;
    }
    function line(grp, pts, gap, st, dashed) {
      el('path', { d: roundedPath(pts, 7), fill: 'none', stroke: 'transparent', 'stroke-width': 12, 'class': 'hit' }, grp);
      el('path', { d: gapPath(pts, gap, 7), fill: 'none', stroke: st.colour, 'stroke-width': st.width,
                   'stroke-dasharray': dashed ? '5 4' : null, 'marker-end': arrow(st.colour), 'stroke-linejoin': 'round' }, grp);
    }
    // Words always read level, whichever way the drawing runs: a block is only ever moved into place, never turned.
    function labelGroup(layer, lab, at, attrs) {
      var tr = 'translate(' + (at.x - lab.lu / 2).toFixed(1) + ' ' + (at.y - lab.lv / 2).toFixed(1) + ')';
      return el('g', Object.assign({ transform: tr }, attrs), layer);
    }
    function drawLabel(layer, lab, e, at) {
      var gl = labelGroup(layer, lab, at, { 'class': 'smv-label', 'data-ns': e.ns.join(' ') });
      lab.rows.forEach(function (row) {
        var re = row.e, rs = edgeStyle(re);
        var rg = el('g', { 'class': 'edge-row', 'data-n': re.n, tabindex: 0, role: 'button',
                           'aria-label': 'Path ' + re.n + ': ' + (re.sentence || re.label || '') + (re.sev ? '. Open problem: ' + re.sev : '') }, gl);
        el('title', {}, rg).textContent = re.n + '. ' + (re.sentence || re.label || '');
        var rgeo = rowGeom(row, lab), by = rgeo.by;
        el('rect', { x: rgeo.bx, y: by, width: row.bw, height: BADGE, rx: 4, fill: rs.colour }, rg);
        text(rg, rgeo.bx + row.bw / 2, by + BADGE / 2 + 4, String(re.n), { 'text-anchor': 'middle', 'font-size': 11.5, 'font-weight': 700, fill: '#FFFFFF' });
        var ty = row.y + (row.h - row.text.length * LLH) / 2 + 11.5;
        row.text.forEach(function (ln, i) {
          var x = rgeo.tx[i];
          if (i === 0 && row.tag) {
            text(rg, x, ty, row.tag, { 'class': 'tag', 'font-size': 10, 'font-weight': 700, fill: C.sev[re.sev], 'letter-spacing': '0.03em' });
            x += row.tagW;
          }
          text(rg, x, ty + i * LLH, ln, { 'class': 'w', 'font-size': LFS, fill: rs.txt });
        });
      });
    }
    lay.edges.forEach(function (ed) {
      if (ed.e.start) {
        el('path', { d: roundedPath(ed.pts, 6), fill: 'none', stroke: C.start, 'stroke-width': 1.5, 'marker-end': arrow(C.start) }, lineLayer);
        return;
      }
      if (ed.e.fail) {  // where a path can fail: a quiet dashed line to the stage a failure leads to, with its words
        var fg = el('g', { 'class': 'smv-fail', 'data-fail': ed.e.failNs.join(' '), 'aria-hidden': 'true' }, lineLayer);
        el('title', {}, fg).textContent = ed.e.words.charAt(0).toUpperCase() + ed.e.words.slice(1);
        el('path', { d: gapPath(ed.pts, ed.gap, 7), fill: 'none', stroke: C.line, 'stroke-width': 1.25, 'stroke-dasharray': '6 3',
                     'marker-end': arrow(C.line) }, fg);
        if (ed.labelAt) {
          var fw = labelGroup(labelLayer, ed.lab, ed.labelAt, { 'class': 'smv-label smv-fail-words', 'data-fail': ed.e.failNs.join(' ') });
          ed.lab.rows.forEach(function (row) {
            row.text.forEach(function (ln, i) {
              text(fw, row.x, row.y + (row.h - row.text.length * LLH) / 2 + 11.5 + i * LLH, ln,
                   { 'font-size': LFS, 'font-style': 'italic', fill: C.linkText });
            });
          });
        }
        return;
      }
      if (ed.e.link) {  // a dotted line to or from a dark box, with its words
        var lg = el('g', { 'class': 'smv-link', 'data-box': ed.box, 'data-anchor': ed.anchor, 'aria-hidden': 'true' }, lineLayer);
        el('title', {}, lg).textContent = ed.e.words;
        el('path', { d: gapPath(ed.pts, ed.gap, 7), fill: 'none', stroke: C.line, 'stroke-width': 1.25, 'stroke-dasharray': '2 3',
                     'marker-end': arrow(C.line) }, lg);
        if (ed.labelAt) {
          var ll = labelGroup(labelLayer, ed.lab, ed.labelAt, { 'class': 'smv-label smv-link-words', 'data-box': ed.box, 'data-anchor': ed.anchor });
          ed.lab.rows.forEach(function (row) {
            row.text.forEach(function (ln, i) {
              text(ll, row.x, row.y + (row.h - row.text.length * LLH) / 2 + 11.5 + i * LLH, ln,
                   { 'font-size': LFS, 'font-style': 'italic', fill: C.linkText });
            });
          });
        }
        var ends = [];
        if (ed.fromBox) { ends.push(ed.pts[0]); }
        if (ed.toBox) { ends.push(ed.pts[ed.pts.length - 1]); }
        ends.forEach(function (p) {
          el('circle', { 'class': 'smv-port', cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: 3.5, fill: '#FFFFFF', stroke: C.bbox, 'stroke-width': 1.5 }, portLayer);
        });
        return;
      }
      var st = edgeStyle(ed.e);
      line(edgeGroup(ed.e, lineLayer), ed.pts, ed.gap, st, ed.e.inferred);
      if (ed.labelAt) { drawLabel(labelLayer, ed.lab, ed.e, ed.labelAt); }
    });
    function drawBox(b) {
      var it = b.it, bx = it.box, x = b.cx - it.rw / 2, y = b.cy - it.rh / 2;
      var say = it.kindWord + ': ' + (bx.name || '') + (bx.purpose ? '. ' + bx.purpose : '') + (bx.href ? '. Go to its own drawing.' : '');
      var home = bx.href ? el('a', { href: bx.href, 'class': 'smv-go', 'aria-label': say }, boxLayer) : boxLayer;
      var grp = el('g', { 'class': 'smv-bbox', 'data-box': it.idx, 'data-kind': bx.kind, role: bx.href ? null : 'img', 'aria-label': bx.href ? null : say }, home);
      el('title', {}, grp).textContent = say;
      text(grp, x, y - 5, it.kindWord, { 'class': 'kind', 'font-size': KFS, 'font-weight': 600, fill: C.kindText, 'letter-spacing': '0.02em' });
      el('rect', { x: x.toFixed(1), y: y.toFixed(1), width: it.rw, height: it.rh, rx: 8, fill: C.bbox }, grp);
      var ty = y + BPAD_Y + 13;
      it.name.forEach(function (l, i) {
        text(grp, b.cx, ty + i * 17, l, { 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 600, fill: C.bboxText });
      });
      ty += it.name.length * 17 - 2;
      it.purpose.forEach(function (l, i) {
        text(grp, b.cx, ty + i * 15, l, { 'text-anchor': 'middle', 'font-size': 11.5, fill: C.bboxPurpose });
      });
    }
    lay.boxes.forEach(function (b) {
      var it = b.it;
      if (it.kind === 'startdot') {
        el('circle', { cx: b.cx, cy: b.cy, r: 5, fill: C.start, 'class': 'smv-start' }, boxLayer);
        return;
      }
      if (it.kind === 'bbox') { drawBox(b); return; }
      if (it.kind === 'any') {  // where paths from any stage start: a quiet dashed ring and its words, not a stage
        var ns = g.edges.filter(function (e) { return e.f === '*' && e.t === it.forId; }).map(function (e) { return e.n; });
        var target = g.states.filter(function (st) { return st.id === it.forId; })[0];
        var ag = el('g', { 'class': 'smv-any', 'data-for': it.forId, role: 'img',
                           'aria-label': (ns.length > 1 ? 'Paths ' : 'Path ') + listN(ns) + ' can happen from any stage and lead to ' +
                                         (target ? target.name : it.forId) }, boxLayer);
        el('title', {}, ag).textContent = 'From any stage: ' + (ns.length > 1 ? 'paths ' : 'path ') + listN(ns);
        el('circle', { cx: b.cx, cy: b.cy, r: it.R.toFixed(1), fill: '#FFFFFF', stroke: '#9AA0A6', 'stroke-width': 1.5, 'stroke-dasharray': '3 2.5' }, ag);
        text(ag, it.capAt.x, it.capAt.y + 4, ANY_WORDS, { 'text-anchor': 'middle', 'font-size': ANY_FS, 'font-style': 'italic', fill: C.kindText });
        return;
      }
      if (it.kind !== 'state') { return; }
      var quiet = onPath && !opts.pathStates.has(it.id);
      // A plain stage is pale with a dark outline and dark words. A medium or worse problem fills it with its colour,
      // the words white; a low or info one stays quiet: pale with dark words, its outline and ring in the severity grey.
      var loud = it.sev && SEV_RANK[it.sev] <= SEV_RANK.medium;
      var fill = loud ? C.sev[it.sev] : C.state, txt = loud ? '#FFFFFF' : C.stateText, edge = it.sev ? C.sev[it.sev] : C.stateLine;
      if (quiet) { fill = C.quietFill; txt = C.quietStateText; edge = C.quiet; }
      var extra = (it.end ? ', an end: no way out' : '') + (it.sev ? ', open problem: ' + it.sev : '');
      var grp = el('g', { 'class': 'node', 'data-state': it.id, 'data-name': it.name, tabindex: 0, role: 'button', 'aria-label': it.name + extra }, boxLayer);
      el('title', {}, grp).textContent = it.name + (it.end ? ' (an end: no way out)' : '') + (it.sev ? ' (open problem: ' + it.sev + ')' : '');
      function box(cls, inset, rx, attrs) {  // a rounded outline `inset` px inside the body (outside when negative)
        var o = { 'class': cls, x: (b.cx - it.bw / 2 + inset).toFixed(1), y: (b.cy - it.bh / 2 + inset).toFixed(1),
                  width: (it.bw - 2 * inset).toFixed(1), height: (it.bh - 2 * inset).toFixed(1), rx: rx.toFixed(1) };
        return el('rect', Object.assign(o, attrs), grp);
      }
      box('hl-ring', -(it.pad + 3), it.orad + 3, { fill: 'none', stroke: 'none' });
      box('body', 0, it.rad, { fill: fill, stroke: edge, 'stroke-width': quiet ? 1 : 2 });
      if (it.end) {  // a stage with no way out: a second outline just inside the first
        box('end-ring', END_INSET, END_RADIUS, { fill: 'none', stroke: edge, 'stroke-width': 1.5, style: '--smv-edge:' + edge });
      }
      if (it.sev) {  // a problem: an outer outline as well as the colour, and the word in its name for a screen reader
        box('sev-ring', -RING_GAP, it.rad + RING_GAP, { fill: 'none', stroke: C.sev[it.sev], 'stroke-width': 1.75, style: '--smv-sev:' + C.sev[it.sev] });
      }
      var ty = b.cy - it.lines.length * LINE_H / 2 + 12;
      it.lines.forEach(function (l, i) {
        text(grp, b.cx, ty + i * LINE_H, l, { 'text-anchor': 'middle', 'font-size': FS, 'font-weight': 600, fill: txt });
      });
      it.rings.forEach(function (rg) {  // a path back into the same stage
        line(edgeGroup(rg.e, lineLayer), rg.pts, rg.gap, edgeStyle(rg.e), rg.e.inferred);
        drawLabel(labelLayer, rg.lab, rg.e, rg.at);
      });
    });
    if (opts.frame) { drawFrame(view, opts.frame); }  // the finding's words, last: nothing of theirs overlaps the machine
    return svg;
  }

  /* ---------- the component ---------- */
  var instances = [], seq = 0, globalsOn = false;
  var XML_BAD = /[\u0000-\u0008\u000B\u000C\u000E-\u001F￾￿]/g;  // cannot appear in a saved SVG picture
  var STEP_MS = 2600;  // how long each step of a flow stays before the next one, while it plays
  var MINI_MIN = 100, MINI_MAX = 520;  // the map's width, in px, when docked
  function mq(q) { return window.matchMedia ? window.matchMedia(q) : null; }
  var reducedMq = mq('(prefers-reduced-motion: reduce)');
  var phoneMq = mq('(max-width: 639.98px), (pointer: coarse)');
  var labelsMq = mq('(prefers-contrast: more), (forced-colors: active)');
  function reduced() { return !!(reducedMq && reducedMq.matches); }
  function phone() { return !!(phoneMq && phoneMq.matches); }

  /* ---------- icons ----------
     Plain line drawings on a 24px grid, drawn for this file (no outside icon set), under the same licence as the
     rest of statemap. Each is a list of paths: a string is a line, {d, fill} a filled shape, {d, w} a thicker line. */
  var RING = function (cx, cy, r) { return 'M' + cx + ' ' + (cy - r) + 'a' + r + ' ' + r + ' 0 1 0 0 ' + 2 * r + 'a' + r + ' ' + r + ' 0 1 0 0 -' + 2 * r + 'z'; };
  var ICONS = {
    fit: ['M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5', 'M9 9h6v6H9z'],
    zoomIn: [RING(10.5, 10.5, 6.5), 'M15.5 15.5L20 20', 'M7.5 10.5h6M10.5 7.5v6'],
    zoomOut: [RING(10.5, 10.5, 6.5), 'M15.5 15.5L20 20', 'M7.5 10.5h6'],
    find: [RING(10.5, 10.5, 6.5), 'M15.5 15.5L20 20'],
    actual: ['M5 9.5L7 8v9M15 9.5L17 8v9', { d: 'M11.5 10.5v.01M11.5 15.5v.01', w: 3 }],
    toTB: ['M12 4v15M7 14l5 5 5-5'],
    toLR: ['M4 12h15M14 7l5 5-5 5'],
    numbers: ['M10 4L8 20M16 4l-2 16M5 9h15M4 15h15'],
    words: ['M4 6h16M4 10.5h16M4 15h11M4 19.5h7'],
    focus: [RING(12, 12, 7), RING(12, 12, 1.5), 'M12 2v3M12 19v3M2 12h3M19 12h3'],
    play: [{ d: 'M8 5.5v13l10.5-6.5z', fill: 1 }],
    pause: [{ d: 'M7 5h3.5v14H7zM13.5 5H17v14h-3.5z', fill: 1 }],
    prev: ['M6 5.5v13', { d: 'M18.5 5.5v13L9 12z', fill: 1 }],
    next: ['M18 5.5v13', { d: 'M5.5 5.5v13L15 12z', fill: 1 }],
    whole: ['M3 12h2.5M8.5 12h2.5M14 12h2.5', 'M17 7.5l4.5 4.5-4.5 4.5'],
    full: ['M14 4h6v6M20 4l-6.5 6.5M10 20H4v-6M4 20l6.5-6.5'],
    unfull: ['M20 10h-6V4M14 10l6.5-6.5M4 14h6v6M10 14l-6.5 6.5'],
    copy: ['M9 9h11v11H9z', 'M5 15H4V4h11v1'],
    map: ['M3 6.5L9 4l6 2.5L21 4v13.5L15 20l-6-2.5L3 20z', 'M9 4v13.5M15 6.5V20'],
    more: [{ d: 'M5 12h.01M12 12h.01M19 12h.01', w: 3.5 }],
    labels: ['M4 7V5h11v2M9.5 5v14M7 19h5', 'M15 12h6M18 12v7'],
    close: ['M6 6l12 12M18 6L6 18'],
    minimise: ['M5 18h14'],
    maximise: ['M5 5h14v14H5z'],
    restore: ['M8 8h11v11H8z', 'M5 16V5h11'],
    tools: ['M4 7h9M17 7h3M4 17h3M11 17h9', RING(15, 7, 2), RING(9, 17, 2)],
    why: [RING(12, 12, 9), 'M9.5 9.5a2.5 2.5 0 1 1 3.4 2.3c-.6.3-.9.8-.9 1.4v.6', { d: 'M12 16.8v.01', w: 3 }],
    overview: ['M4 6h16M4 12h16M4 18h10'],
    steps: ['M4 18h5v-6h5V6h6']
  };
  function icon(name) {
    var s = el('svg', { viewBox: '0 0 24 24', width: 18, height: 18, 'aria-hidden': 'true', focusable: 'false', 'class': 'smv-ico' });
    (ICONS[name] || []).forEach(function (p) {
      var o = typeof p === 'string' ? { d: p } : p;
      el('path', { d: o.d, fill: o.fill ? 'currentColor' : 'none', stroke: o.fill ? 'none' : 'currentColor', 'stroke-width': o.w || 2,
                   'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, s);
    });
    return s;
  }
  // A control: an icon, with its name as aria-label and as its quick tooltip (data-tip, shown by the page's one shared
  // tooltip, never the browser's slow title), and short words beside it when labels are shown.
  // `words` is the full name and starts with the short `label`, so what is seen is also what is heard.
  function control(label, words, name, fn) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'smv-btn';
    b.appendChild(icon(name)); b.setAttribute('data-icon', name);
    var t = document.createElement('span'); t.className = 'smv-lbl'; b.appendChild(t);
    setControl(b, label, words, name);
    if (fn) { b.addEventListener('click', fn); }
    return b;
  }
  function setControl(b, label, words, name) {
    b.setAttribute('data-tip', words); b.setAttribute('aria-label', words);
    b.querySelector('.smv-lbl').textContent = label;
    if (name && b.getAttribute('data-icon') !== name) {
      b.replaceChild(icon(name), b.querySelector('.smv-ico')); b.setAttribute('data-icon', name);
    }
    if (tipOn === b) { tipShow(b); }  // renamed while its tooltip shows (Play to Pause, say): the tooltip follows
  }
  /* ---------- the quick tooltip: one for the whole page ----------
     It shows a control's name TIP_MS after the pointer comes to rest on it, and at once when the keyboard brings focus
     to it; it goes on leaving, blur, Escape, scrolling or a press. Never for a finger. Below the control, or above it
     near the foot of the screen, always inside the screen and never over the control. In full screen it lives inside
     the full-screen element, or it would not show. It repeats the control's aria-label, so it is hidden from screen
     readers: the name is heard once. */
  var TIP_MS = 250, TIP_GAP = 6, tipEl = null, tipOn = null, tipWant = null, tipTimer = null;
  function tipNode() {
    if (!tipEl) {
      tipEl = document.createElement('div'); tipEl.className = 'smv-tip'; tipEl.id = 'smv-tip';
      tipEl.setAttribute('role', 'tooltip'); tipEl.setAttribute('aria-hidden', 'true'); tipEl.hidden = true;
    }
    var home = document.fullscreenElement || document.body;  // inside full screen, or it is not seen
    if (tipEl.parentNode !== home) { home.appendChild(tipEl); }
    return tipEl;
  }
  function barOrientation(b) {  // 'vertical' (the column at the side of the view), 'horizontal' (the row at its foot) or null
    for (var x = b; x && x.getAttribute; x = x.parentNode) {
      if (x.getAttribute('role') === 'toolbar') { return x.getAttribute('aria-orientation'); }
    }
    return null;
  }
  function inSideBar(b) { return barOrientation(b) === 'vertical'; }
  function tipPlace(b) {
    var r = b.getBoundingClientRect(), t = tipEl, vw = document.documentElement.clientWidth || window.innerWidth;
    var vh = document.documentElement.clientHeight || window.innerHeight, w = t.offsetWidth, h = t.offsetHeight;
    var below = r.bottom + TIP_GAP, above = r.top - TIP_GAP - h;
    if (inSideBar(b) && r.right + TIP_GAP + w <= vw - 4) {  // a column's button: beside it on the right, never over it
      t.style.left = Math.round(r.right + TIP_GAP) + 'px';
      t.style.top = Math.round(Math.max(4, Math.min(vh - h - 4, r.top + r.height / 2 - h / 2))) + 'px';
      return;
    }
    // a row's button (the toolbar along the foot of the view): above it, so the tip never covers the view's foot or runs off the screen;
    // anything else below it, unless that runs off the foot of the screen and there is more room above
    var top = barOrientation(b) === 'horizontal' && above >= 4 ? above : (below + h <= vh - 4 || vh - r.bottom >= r.top ? below : above);
    var left = Math.max(4, Math.min(vw - w - 4, r.left + r.width / 2 - w / 2));
    t.style.left = Math.round(left) + 'px'; t.style.top = Math.round(top) + 'px';
  }
  function tipShow(b) {
    clearTimeout(tipTimer); tipTimer = null; tipWant = null;
    var words = b && b.getAttribute('data-tip');
    if (!words || !document.body.contains(b)) { tipHide(); return; }
    var t = tipNode();
    t.textContent = words; t.hidden = false; tipOn = b;
    tipPlace(b);
  }
  function tipHide() {
    clearTimeout(tipTimer); tipTimer = null; tipOn = null; tipWant = null;
    if (tipEl) { tipEl.hidden = true; }
  }
  function tipTarget(e) { return e.target && e.target.closest ? e.target.closest('[data-tip]') : null; }
  function tipKeyed(b) { try { return b.matches(':focus-visible'); } catch (err) { return false; } }
  function installTips() {
    document.addEventListener('pointerover', function (e) {
      var b = tipTarget(e);
      if (e.pointerType === 'touch') { tipHide(); return; }  // a finger has no hover: no tooltip
      if (!b) { return; }
      if (b === tipOn || b === tipWant) { return; }  // still on the same control (its icon, say)
      tipHide(); tipWant = b;
      tipTimer = setTimeout(function () { tipShow(b); }, TIP_MS);
    });
    document.addEventListener('pointerout', function (e) {
      var b = tipTarget(e);
      if (b && !(e.relatedTarget && b.contains(e.relatedTarget))) { tipHide(); }
    });
    document.addEventListener('focusin', function (e) { var b = tipTarget(e); if (b && tipKeyed(b)) { tipShow(b); } else { tipHide(); } });
    document.addEventListener('focusout', tipHide);
    document.addEventListener('pointerdown', tipHide, true);
    document.addEventListener('click', function (e) {
      tipHide();
      // A press by Enter or Space (a click with no pointer count) leaves the keyboard on the control: once its own
      // handler has run, which may have renamed it, the tooltip comes back with its present name.
      var b = tipTarget(e);
      if (e.detail === 0 && b) {
        setTimeout(function () { if (document.activeElement === b && tipKeyed(b)) { tipShow(b); } }, 0);
      }
    }, true);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' || e.key === 'Esc') { tipHide(); } }, true);
    window.addEventListener('scroll', tipHide, true);
  }
  function settle(p) { if (p && p.then) { p.then(null, function () {}); } }  // a refused promise is not an error to show

  /* ---------- what the reader chose, kept in this browser only ---------- */
  var PREF_KEY = 'statemap-viewer', prefs = null;
  function getPrefs() {
    if (prefs) { return prefs; }
    prefs = { labels: false, mini: 'open', miniW: 180 };
    try {  // storage may be off, full or hold something else under this name: then the defaults stand
      var s = JSON.parse(window.localStorage.getItem(PREF_KEY) || 'null');
      if (s && typeof s === 'object') {
        if (typeof s.labels === 'boolean') { prefs.labels = s.labels; }
        if (s.mini === 'open' || s.mini === 'min' || s.mini === 'max') { prefs.mini = s.mini; prefs.miniChosen = true; }
        if (typeof s.miniW === 'number' && isFinite(s.miniW)) { prefs.miniW = Math.max(MINI_MIN, Math.min(MINI_MAX, s.miniW)); }
      }
    } catch (err) { /* the defaults stand */ }
    return prefs;
  }
  function setPrefs(change) {
    var p = getPrefs();
    Object.keys(change).forEach(function (k) { p[k] = change[k]; });
    if (change.mini) { p.miniChosen = true; }
    try { window.localStorage.setItem(PREF_KEY, JSON.stringify({ labels: p.labels, mini: p.mini, miniW: p.miniW })); } catch (err) { /* not kept, but still used on this page */ }
    instances.forEach(function (i) { i.prefsChanged(); });
    if (flowBar) { flowBar.classList.toggle('smv-labels', p.labels); }  // the step bar too, when it floats outside every drawing
  }
  // On a phone the map starts folded to its tab, until the reader opens it: the screen is too narrow to share.
  function miniState() { var p = getPrefs(); return phone() && !p.miniChosen ? 'min' : p.mini; }
  function hook(name) {  // what the page offers the drawings (the flow to play for one, say)
    var h = window.SMV_HOOKS;
    return h && typeof h[name] === 'function' ? h[name] : null;
  }

  function Viewer(host) {
    var g = JSON.parse(host.getAttribute('data-g'), function (k, v) { return typeof v === 'string' ? v.replace(XML_BAD, '') : v; });
    var self = this, big = g.edges.length > 24 || g.states.length > 18;
    // The marker ids of each drawing must differ from every other drawing's: a counter, not the page id.
    var opts = { dir: 'auto', labels: big ? 'numbers' : 'full', path: g.path || null, uid: 'smv' + (seq++) };
    opts.pathStates = new Set();
    if (g.path) {
      g.edges.forEach(function (e) { if (g.path.indexOf(e.n) >= 0) { opts.pathStates.add(e.f); opts.pathStates.add(e.t); } });
    }
    var focusOn = null, scale = 1, tx = 0, ty = 0, lay = null, svg = null;
    // ext: the whole drawing's extent in its own units (the machine, and the frame of words round it when the finding has one)
    var ext = { x0: 0, y0: 0, w: 0, h: 0 }, fr = null, frEl = null, frOpen = { tech: false, term: null }, frFs = 0, frSmall = false, curSub = null;
    var laidOut = false, touched = false, printing = false, lastW = 0, lastH = 0;
    var wrapEl = document.createElement('div'); wrapEl.className = 'smv';
    var bar = document.createElement('div'); bar.className = 'smv-bar'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-orientation', 'horizontal');
    bar.id = opts.uid + '-bar';
    bar.setAttribute('aria-label', 'Controls for the drawing of ' + g.title);
    var menu = document.createElement('div'); menu.className = 'smv-menu'; menu.hidden = true; menu.id = opts.uid + '-more';
    menu.setAttribute('role', 'group'); menu.setAttribute('aria-label', 'More controls for the drawing of ' + g.title);
    var view = document.createElement('div'); view.className = 'smv-port'; view.tabIndex = 0;
    view.setAttribute('aria-label', 'Drawing of ' + g.title + '. Drag to move, plus and minus to zoom, 0 to fit.');
    var status = document.createElement('div'); status.className = 'smv-status';
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    var stage = document.createElement('div'); stage.className = 'smv-stage';  // the drawing, with the map docked beside it
    stage.appendChild(view);
    // The toolbar is always shown: a row along the foot of the view (in a portrait viewport), or a column at its left edge (landscape)
    wrapEl.appendChild(stage); wrapEl.appendChild(bar); wrapEl.appendChild(menu); wrapEl.appendChild(status);

    /* the toolbar: icons on one row; what does not fit goes into More */
    var ctl = {};
    function add(name, node) { ctl[name] = node; node.setAttribute('data-ctl', name); bar.appendChild(node); return node; }
    add('fit', control('Fit', 'Fit the whole drawing in view', 'fit', function () { fit(undefined, true); }));
    add('zout', control('Zoom out', 'Zoom out', 'zoomOut', function () { zoomBy(1 / 1.25); }));
    add('zin', control('Zoom in', 'Zoom in', 'zoomIn', function () { zoomBy(1.25); }));
    add('actual', control('Actual size', 'Actual size', 'actual', function () { setScale(1, true); }));
    var dirBtn = add('dir', control('', '', 'toTB', function () {
      opts.dir = opts.dir === 'LR' ? 'TB' : 'LR'; setDirBtn(); build(); opening();
    }));
    function setDirBtn() {
      if (opts.dir === 'LR') { setControl(dirBtn, 'Top to bottom', 'Top to bottom: turn the drawing to run downwards', 'toTB'); }
      else { setControl(dirBtn, 'Left to right', 'Left to right: turn the drawing to run across', 'toLR'); }
    }
    var labBtn = add('words', control('', '', 'numbers', function () {
      opts.labels = opts.labels === 'full' ? 'numbers' : 'full'; setLabBtn(); build(); opening();
    }));
    function setLabBtn() {
      if (opts.labels === 'full') { setControl(labBtn, 'Numbers only', 'Numbers only: show path numbers, not their wording', 'numbers'); }
      else { setControl(labBtn, 'Show wording', 'Show wording: what each path does', 'words'); }
    }
    setLabBtn();
    var findW = document.createElement('span'); findW.className = 'smv-findw';
    var findBtn = control('Find', 'Find a stage', 'find', function () { toggleFind(); });
    findBtn.setAttribute('aria-expanded', 'false');
    var find = document.createElement('input');
    find.type = 'search'; find.placeholder = 'Find a stage'; find.className = 'smv-find'; find.hidden = true;
    find.setAttribute('aria-label', 'Find a stage in this drawing');
    findBtn.setAttribute('aria-controls', find.id = opts.uid + '-find');
    findW.appendChild(findBtn); findW.appendChild(find);
    add('find', findW);
    var picking = false;
    var focusBtn = add('focus', control('Focus', '', 'focus', function () {
      if (focusOn) { focusOn = null; picking = false; build(); opening(); setFocusBtn(); return; }
      picking = !picking; setFocusBtn();
      say(picking ? 'Pick a stage to focus on.' : '');
    }));
    function setFocusBtn() {
      focusBtn.classList.toggle('on', picking || !!focusOn);
      focusBtn.setAttribute('aria-pressed', picking || focusOn ? 'true' : 'false');
      if (focusOn) { setControl(focusBtn, 'Show all', 'Show all the stages again'); }
      else { setControl(focusBtn, 'Focus', 'Focus on one stage and the stages next to it: press, then pick a stage'); }
    }
    setFocusBtn();
    // Back, Play and Forward step the flow of this drawing; each starts it when it is not running. Only where the page has a flow here.
    var backBtn = add('back', control('Back', 'Back one step', 'prev', function () { transportStep(host, backBtn, -1); }));
    var playBtn = add('play', control('Play', 'Play the flow, step by step, in this drawing', 'play', function () { transportPlay(host, playBtn); }));
    var fwdBtn = add('fwd', control('Forward', 'Forward one step', 'next', function () { transportStep(host, fwdBtn, 1); }));
    var flowFor = hook('flowFor'), hasFlow = !!(flowFor && flowFor(host));
    [backBtn, playBtn, fwdBtn].forEach(function (b) { b.hidden = !hasFlow; });
    var fullBtn = add('full', control('Full screen', 'Full screen: show the drawing full screen', 'full', function () {
      if (document.fullscreenElement === wrapEl) { settle(document.exitFullscreen()); return; }
      if (wrapEl.classList.contains('smv-full')) { fullByClass(); return; }
      var asked = null;
      try { asked = wrapEl.requestFullscreen ? wrapEl.requestFullscreen() : null; } catch (err) { asked = null; }
      if (asked && asked.then) { asked.then(function () { setTimeout(function () { chooseMode(); fit(); }, 60); }, fullByClass); }  // refused (an iframe, say): fill the page instead
      else if (!asked) { fullByClass(); }
    }));
    add('copy', control('Copy', 'Copy the whole drawing as a picture', 'copy', copyDrawing));
    var mapBtn = add('map', control('Map', 'Map: show or hide the map of the whole drawing', 'map', function () {
      if (!miniNeeded()) { say('The whole drawing is in view, so there is no map to show.'); return; }
      setPrefs({ mini: miniState() === 'min' ? 'open' : 'min' });
    }));
    var moreBtn = control('More', 'More controls', 'more', function () { toggleMenu(); });
    moreBtn.classList.add('smv-more');
    moreBtn.setAttribute('aria-haspopup', 'true'); moreBtn.setAttribute('aria-expanded', 'false'); moreBtn.setAttribute('aria-controls', menu.id);
    bar.appendChild(moreBtn);
    var labelsSw = control('Show labels', 'Show labels: words beside every icon', 'labels', function () { setPrefs({ labels: !getPrefs().labels }); });
    labelsSw.classList.add('smv-switch'); labelsSw.setAttribute('role', 'switch');
    menu.appendChild(labelsSw);
    /* where the toolbar stands: 'side' (a column at the left edge of the stage, beside the view; the viewport is landscape) or
       'bottom' (a row along the foot of the view; portrait, and always on a phone). It is always shown. */
    var barMode = 'bottom', dims = { bw: BAR_BW, th: BAR_TH };
    function sideW() { return barMode === 'side' ? dims.bw : 0; }
    // A drawing inside a chat window's panel (data-fixed-height on its host) is sized from its own width and content, never from
    // the frame's height: the window sizes the frame from what the panel reports, so sizing from it would chase its own tail,
    // and a short starting frame would shrink the drawing and its words. It judges against a tall screen, EMBED_IH px high, until it is
    // taken full screen, when the real screen decides.
    var fixedHeight = host.getAttribute('data-fixed-height') !== null;
    function screenH() { return fixedHeight && !isFull() ? EMBED_IH : window.innerHeight; }
    function readableFloor() { return fixedHeight ? PANEL_FLOOR : 0; }
    // In a panel the finding's words stand outside the drawing, as the page's own text (data-words-outside on the host): the
    // drawing is then the machine alone, never scaled down with its words.
    var wordsOutside = host.getAttribute('data-words-outside') !== null;
    // The toolbar's rule inside a panel is the same (the column when wider than tall, the row when taller) but judged on the panel's
    // own shape: its width, and the height its drawing will have at that width (the drawing's open height, whichever way the
    // toolbar stands), never the frame's height, which the window sets from what the panel reports.
    function landscape() {
      if (!fixedHeight || isFull()) { return window.innerWidth > screenH(); }  // in a page: wider than the viewport is tall
      var w = host.clientWidth || 600;
      return ext.w > 0 && w > openHeight(ext, w, EMBED_IH, phone(), 0, 0, readableFloor());  // nothing laid out yet: tall, as a panel opens
    }
    function desiredMode() { return toolbarMode(landscape(), phone()); }
    function setBarMode(m, quiet) {
      if (m === barMode) { return; }
      var was = document.activeElement;
      if (!quiet) { toggleMenu(false); }
      barMode = m;
      wrapEl.classList.toggle('smv-side', m === 'side');
      bar.setAttribute('aria-orientation', toolbarAria(m));
      // The More menu stands right after the toolbar in the page's order, so Tab goes from More into its items
      if (m === 'side') { stage.insertBefore(bar, stage.firstChild); stage.insertBefore(menu, bar.nextSibling); bar.style.width = dims.bw + 'px'; }
      else { wrapEl.insertBefore(bar, stage.nextSibling); wrapEl.insertBefore(menu, bar.nextSibling); bar.style.height = ''; bar.style.width = ''; }
      if (was && was !== document.activeElement && document.body.contains(was)) {
        try { was.focus({ preventScroll: true }); } catch (err) { was.focus(); }
      }
    }
    // The row's height and the column's width, measured by standing the toolbar both ways, whole, for a moment.
    function measureBar() {
      if (!document.body.contains(wrapEl)) { return; }
      var was = barMode;
      ORDER.forEach(function (k) { bar.insertBefore(ctl[k], moreBtn); });
      bar.style.width = '';
      setBarMode('bottom', true);
      var th = bar.offsetHeight;
      setBarMode('side', true); bar.style.width = '';
      var bw = bar.offsetWidth;
      setBarMode(was, true);
      if (was === 'side') { bar.style.width = dims.bw + 'px'; }
      if (th > 0) { dims.th = th; }
      if (bw > 0) { dims.bw = bw; }
    }
    // The fitted scale of a layout with the toolbar each way. `snap` is the view's height and the mode it stood in
    // before anything was measured (in full screen the view's height is whatever the screen leaves).
    function modeScalesNow(l, snap) {
      var W = stage.clientWidth || Math.max(0, (host.clientWidth || 700) - 2);
      snap = snap || { h: view.clientHeight, mode: barMode };
      return modeScales(l, W, screenH(), dims, phone(), isFull() ? snap : null);
    }
    // Which way round and how large a drawing opens is judged with the toolbar where it will stand (the viewport decides).
    function bestScale(l) {
      var sc = modeScalesNow(l);
      return desiredMode() === 'side' ? sc.side : sc.bottom;
    }
    function chooseMode() {
      if (printing || !shown()) { return; }
      var had = document.activeElement;
      measureBar();
      setBarMode(desiredMode());
      if (barMode === 'side') { bar.style.width = dims.bw + 'px'; }
      reflow();
      if (had && had !== document.activeElement && document.body.contains(had)) {
        try { had.focus({ preventScroll: true }); } catch (err) { had.focus(); }
      }
    }
    this.barMode = function () { return barMode; };

    var ORDER = Object.keys(ctl);
    var SPILL = ['copy', 'map', 'actual', 'dir', 'words', 'focus', 'find', 'back', 'fwd', 'play', 'zout', 'zin', 'full', 'fit'];  // first to go into More
    var TRANSPORT = ['back', 'play', 'fwd'];  // go into More together, or stay together on the toolbar
    function reflow() {
      var side = barMode === 'side';
      if (side) {  // the column is as tall as the view: set to nothing first, so it never makes the view taller
        bar.style.height = '0px'; bar.style.height = view.offsetHeight + 'px';
      }
      if (!bar.clientWidth) { return; }  // not on screen (a hidden section): nothing to measure
      var had = document.activeElement, spilled = [];
      ORDER.forEach(function (k) { bar.insertBefore(ctl[k], moreBtn); });
      if (side) {
        var cs = window.getComputedStyle ? getComputedStyle(bar) : null, sizes = {};
        var pad = cs ? (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0) : 10;
        var gap = cs ? parseFloat(cs.rowGap) || 4 : 4;
        ORDER.forEach(function (k) { sizes[k] = ctl[k].hidden ? 0 : ctl[k].offsetHeight; });
        spilled = spillFor(ORDER, SPILL, sizes, moreBtn.offsetHeight, bar.clientHeight - pad, gap, TRANSPORT);
        spilled.forEach(function (k) { bar.removeChild(ctl[k]); });
      } else {
        for (var i = 0; i < SPILL.length && bar.scrollWidth > bar.clientWidth + 1; i++) {
          spillUnit(SPILL[i], TRANSPORT).forEach(function (k) {
            if (spilled.indexOf(k) < 0 && ctl[k].parentNode === bar) { spilled.push(k); bar.removeChild(ctl[k]); }
          });
        }
      }
      ORDER.forEach(function (k) { if (spilled.indexOf(k) >= 0) { menu.insertBefore(ctl[k], labelsSw); } });
      if (had && had !== document.activeElement && document.body.contains(had)) {  // moving a control takes its focus away: give it back
        if (menu.hidden && menu.contains(had)) { moreBtn.focus(); }
        else { try { had.focus({ preventScroll: true }); } catch (err) { had.focus(); } }
      }
    }
    this.spilled = function () { return ORDER.filter(function (k) { return ctl[k].parentNode === menu; }); };
    // The flow's state, as this toolbar's three controls show it (see transportFor).
    this.transport = function (st) {
      if (!hasFlow) { return; }
      var was = playBtn.hidden, focus = document.activeElement;
      setControl(playBtn, st.play.label, st.play.words, st.play.icon);
      playBtn.hidden = st.play.hidden;
      backBtn.setAttribute('aria-disabled', st.back ? 'true' : 'false');
      fwdBtn.setAttribute('aria-disabled', st.fwd ? 'true' : 'false');
      if (was !== playBtn.hidden) {
        reflow();
        if (focus === playBtn && playBtn.hidden) { try { fwdBtn.focus({ preventScroll: true }); } catch (err) { fwdBtn.focus(); } }
      }
    };
    this.focusPlay = function () {  // the keyboard goes to Play, or to More when Play has been folded into it
      var b = !playBtn.hidden && document.body.contains(playBtn) ? (playBtn.parentNode === menu ? moreBtn : playBtn) : null;
      if (!b) { return false; }
      try { b.focus({ preventScroll: true }); } catch (err) { b.focus(); }
      return true;
    };
    function placeMenu() {
      var wr = menu.parentNode.getBoundingClientRect(), br = moreBtn.getBoundingClientRect();
      if (barMode === 'side') {  // beside the column, level with More at its foot, and never above the viewer
        var left = Math.round(br.right - wr.left + 6);
        menu.style.top = ''; menu.style.right = ''; menu.style.left = left + 'px';
        menu.style.bottom = Math.max(4, Math.round(wr.bottom - br.bottom)) + 'px';
        menu.style.maxHeight = Math.max(120, Math.round(br.bottom - wr.top - 4)) + 'px';
        menu.style.maxWidth = Math.max(160, Math.round(wr.width - left - 6)) + 'px';
        return;
      }
      menu.style.left = ''; menu.style.maxHeight = ''; menu.style.maxWidth = '';
      // the toolbar is the row along the foot of the view: the menu opens upwards from it
      menu.style.top = ''; menu.style.bottom = Math.round(wr.bottom - br.top + 4) + 'px';
      menu.style.right = Math.max(4, Math.round(wr.right - br.right)) + 'px';
    }
    function toggleMenu(open) {
      var on = typeof open === 'boolean' ? open : menu.hidden;
      if (!on && menu.hidden) { return; }
      var inside = menu.contains(document.activeElement);
      menu.hidden = !on; moreBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
      if (on) {
        placeMenu();
        var first = menu.querySelector('button:not([hidden])');
        if (first) { first.focus(); }
      } else if (inside) { moreBtn.focus(); }
    }
    menu.addEventListener('click', function (e) {  // a control used from the menu closes it; the switch and Find stay open
      var b = e.target.closest && e.target.closest('button');
      if (b && b !== labelsSw && b !== findBtn) { toggleMenu(false); }
    });
    menu.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); toggleMenu(false); } });
    this.outside = function (t) { if (!menu.hidden && !menu.contains(t) && !moreBtn.contains(t)) { toggleMenu(false); } };

    function toggleFind(open) {
      var on = typeof open === 'boolean' ? open : find.hidden;
      find.hidden = !on; findBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
      if (!on && find.value) { find.value = ''; runFind(); }
      reflow();
      if (on) { find.focus(); }
    }
    find.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); toggleFind(false); findBtn.focus(); }
    });

    function guestsHome() {  // an explanation opened because of full screen goes back to the page when full screen ends
      var g = wrapEl.querySelector('.ctx-in-view[data-home="full"]');
      if (g) {
        g.classList.remove('ctx-in-view'); document.body.appendChild(g);
        if (!g.hidden) { document.body.classList.add('ctx-open'); }
      }
    }
    function fullByClass() { if (!wrapEl.classList.toggle('smv-full')) { guestsHome(); } setFullBtn(); setTimeout(function () { chooseMode(); fit(); }, 60); }
    function isFull() { return document.fullscreenElement === wrapEl || wrapEl.classList.contains('smv-full'); }
    function setFullBtn() {
      if (isFull()) { setControl(fullBtn, 'Leave full screen', 'Leave full screen', 'unfull'); }
      else { setControl(fullBtn, 'Full screen', 'Full screen: show the drawing full screen', 'full'); }
    }
    function leaveFull() {
      if (document.fullscreenElement === wrapEl && document.exitFullscreen) { settle(document.exitFullscreen()); }
      if (wrapEl.classList.contains('smv-full')) { wrapEl.classList.remove('smv-full'); guestsHome(); setFullBtn(); setTimeout(function () { chooseMode(); fit(); }, 60); }
    }
    this.isFull = isFull;
    this.wrap = wrapEl;

    /* copy: the whole drawing, at its own size, as a picture; as SVG text if a picture is refused. Never a file to save. */
    function drawingXml() {
      var copy = svg.cloneNode(true);  // the whole drawing at its own size, not the part in view
      copy.setAttribute('viewBox', ext.x0 + ' ' + ext.y0 + ' ' + ext.w + ' ' + ext.h);
      copy.setAttribute('width', ext.w); copy.setAttribute('height', ext.h);
      copy.querySelector('.smv-view').removeAttribute('transform');
      copy.querySelectorAll('.smv-belts,.smv-toks').forEach(function (n) { n.parentNode.removeChild(n); });
      copy.setAttribute('style', 'font-family:' + FONT + ';background:#fff');
      return new XMLSerializer().serializeToString(copy).replace(XML_BAD, '');
    }
    function copyDrawing() {
      var xml = drawingXml(), clip = navigator.clipboard;
      function asText(why) {
        if (!clip || !clip.writeText) { say('This browser does not let the page copy the drawing.'); return; }
        clip.writeText(xml).then(function () { say(why + ' The drawing was copied as SVG text instead.'); },
                                 function () { say('This browser refused to copy the drawing.'); });
      }
      if (!clip || !clip.write || !window.ClipboardItem) { asText('This browser cannot copy pictures.'); return; }
      // Twice the drawing's size for a sharp picture, kept inside what a canvas can hold.
      var k = Math.max(0.25, Math.min(2, 16000 / ext.w, 16000 / ext.h, Math.sqrt(1.2e8 / (ext.w * ext.h))));
      var png = new Promise(function (ok, no) {
        var img = new Image(), url = URL.createObjectURL(new Blob([xml], { type: 'image/svg+xml' }));
        img.onload = function () {
          try {
            var c = document.createElement('canvas');
            c.width = Math.ceil(ext.w * k); c.height = Math.ceil(ext.h * k);
            var x = c.getContext('2d');
            x.fillStyle = '#FFFFFF'; x.fillRect(0, 0, c.width, c.height);
            x.scale(k, k); x.drawImage(img, 0, 0, ext.w, ext.h);
            URL.revokeObjectURL(url);
            c.toBlob(function (b) { if (b) { ok(b); } else { no(new Error('no picture')); } }, 'image/png');
          } catch (err) { URL.revokeObjectURL(url); no(err); }
        };
        img.onerror = function () { URL.revokeObjectURL(url); no(new Error('no picture')); };
        img.src = url;
      });
      var item;
      try { item = new window.ClipboardItem({ 'image/png': png }); } catch (err) { settle(png); asText('Copying a picture was refused.'); return; }
      clip.write([item]).then(function () { say('Copied the whole drawing as a picture.'); },
                              function () { asText('Copying a picture was refused.'); });
    }

    function say(s) { status.textContent = s; }
    function subGraph() {
      if (!focusOn) { return g; }
      var keep = new Set([focusOn]);
      g.edges.forEach(function (e) { if (e.f === focusOn) { keep.add(e.t); } if (e.t === focusOn) { keep.add(e.f); } });
      return { title: g.title, states: g.states.filter(function (s) { return keep.has(s.id); }),
               edges: g.edges.filter(function (e) { return (keep.has(e.f) || e.f === '*') && keep.has(e.t); }),
               start: g.start.filter(function (s) { return keep.has(s); }), boxes: g.boxes || [],
               fails: (g.fails || []).filter(function (x) { return (keep.has(x.f) || x.f === '*') && keep.has(x.t); }) };
    }
    // A layout with the finding's words framed round it (when the drawing carries a card): the frame and the extent of the
    // whole, which is what fits the view. `keep` holds the text size still (the frame opened or closed something).
    function framed(l, sub, keep, ref) {
      if (!g.card || wordsOutside) { return { fr: null, ext: { x0: 0, y0: 0, w: l.w, h: l.h } }; }
      var f = frameSolve(g.card, l, bestScale, { route: frRouteFor(sub, l), open: frOpen, lock: keep ? frFs : 0, arr: keep && fr ? fr.arr : null, colw: keep && fr ? fr.colw : 0, ref: ref });
      return { fr: f, ext: { x0: f.x0, y0: f.y0, w: f.w, h: f.h, fs: f.fs } };
    }
    // Highlights (a flow, an explained path) live on the drawing's elements; a rebuild carries them across.
    var HL = ['hl-done', 'hl-now', 'hl-problem'];
    var HL_KINDS = [['node', 'data-state'], ['edge', 'data-n'], ['edge-row', 'data-n'], ['smv-label', 'data-ns']];
    function saveHL() {
      var out = [];
      if (!svg) { return out; }
      HL_KINDS.forEach(function (k) {
        svg.querySelectorAll('g.' + k[0]).forEach(function (n) {
          var cls = HL.filter(function (c) { return n.classList.contains(c); });
          if (cls.length) { out.push({ kind: k[0], attr: k[1], val: n.getAttribute(k[1]), cls: cls }); }
        });
      });
      return out;
    }
    function restoreHL(list) {
      list.forEach(function (h) {
        svg.querySelectorAll('g.' + h.kind).forEach(function (n) {
          if (n.getAttribute(h.attr) === h.val) { h.cls.forEach(function (c) { n.classList.add(c); }); }
        });
      });
    }
    function build() {
      FONT = getComputedStyle(host).fontFamily || FONT;
      var sub = curSub = subGraph(), made, F;
      if (opts.dir === 'auto') {  // whichever way round shows the drawing larger on this screen (the frame counts)
        var lr = layout(sub, { dir: 'LR', labels: opts.labels }), tb = layout(sub, { dir: 'TB', labels: opts.labels });
        // The machine comes first: each way round is solved against the larger of what the machine alone fits at, and the
        // way round with the better words that keeps the machine near that size wins (see frSolveArr).
        var ref = Math.max(bestScale(lr), bestScale(tb));
        var flr = framed(lr, sub, false, ref), ftb = framed(tb, sub, false, ref);
        if (flr.fr && ftb.fr) {
          var cmp = frCompare(flr.fr.score, ftb.fr.score);
          opts.dir = cmp > 0 ? 'LR' : (cmp < 0 ? 'TB' : openingDir(bestScale(flr.ext), bestScale(ftb.ext), phone()));
        } else { opts.dir = openingDir(bestScale(flr.ext), bestScale(ftb.ext), phone()); }
        setDirBtn();
        made = opts.dir === 'LR' ? lr : tb; F = opts.dir === 'LR' ? flr : ftb;
      } else { made = layout(sub, opts); F = framed(made, sub, false, bestScale(made)); }
      opts.ext = F.ext; opts.frame = F.fr;
      var fresh = draw(sub, made, opts), marked = saveHL();
      lay = made; ext = F.ext; fr = F.fr; frFs = fr ? fr.fs : 0; laidOut = false;
      if (svg) { svg.remove(); }
      svg = fresh;
      svg.style.fontFamily = FONT;
      view.insertBefore(svg, view.firstChild);
      frEl = svg.querySelector('.smv-frame');
      frSmall = false;
      restoreHL(marked);
      buildMini();
      if (curStep) { markMini(stepCentre(curStep), curStep.problem); }
      if (instances.indexOf(self) >= 0) { flowRedrawn(self); }  // a flow's movement moves into the new drawing
      say((focusOn ? 'Focused on one stage and its neighbours. ' : '') +
          (lay.crossings ? 'Lines cross in ' + lay.crossings + ' place' + (lay.crossings > 1 ? 's' : '') + '. ' : ''));
    }
    function portSize() { return { w: view.clientWidth, h: view.clientHeight }; }
    function shown() { return view.clientWidth > 0 && view.clientHeight > 0; }  // a hidden section has no size to fit
    function apply() {
      var p = portSize();
      if (!p.w || !p.h || printing) { return; }
      laidOut = true; lastW = p.w; lastH = p.h;
      // Keep at least part of the drawing in view.
      tx = Math.min(p.w - 40 - ext.x0 * scale, Math.max(40 - (ext.x0 + ext.w) * scale, tx));
      ty = Math.min(p.h - 40 - ext.y0 * scale, Math.max(40 - (ext.y0 + ext.h) * scale, ty));
      svg.setAttribute('width', p.w); svg.setAttribute('height', p.h);
      svg.setAttribute('viewBox', '0 0 ' + p.w + ' ' + p.h);
      svg.querySelector('.smv-view').setAttribute('transform', 'translate(' + tx.toFixed(1) + ' ' + ty.toFixed(1) + ') scale(' + scale.toFixed(4) + ')');
      frameZoomed();
      updateMini();
    }
    // The frame's words fold to their headings where they would be too small to read, and unfold as the reader zooms in:
    // one class on the frame, switched here, never a new layout. A little slack either way keeps it from flickering.
    function frameZoomed() {
      if (!fr || !frEl) { return; }
      var px = fr.fs * scale, small = frSmall ? px < FR_LOD * 1.08 : px < FR_LOD;
      if (small !== frSmall) { frSmall = small; frEl.classList.toggle('smv-fr-small', small); }
    }
    function portHeight(l, w, extra) {
      // On a phone, a flow's step bar sits under the drawing: the two together must fit the screen, so its buttons stay in reach.
      var under = phone() && flowBar && wrapEl.classList.contains('smv-flowing') ? flowBar.offsetHeight + status.offsetHeight : 0;
      return openHeight(l, w || host.clientWidth || 600, screenH(), phone(), under, extra, readableFloor());
    }
    function sizePort() {
      if (!document.fullscreenElement && !wrapEl.classList.contains('smv-full')) { view.style.height = portHeight(ext, stage.clientWidth - sideW(), barMode === 'side' ? dims.th : 0) + 'px'; }
    }
    // The whole drawing, at the largest size that shows it whole, never past actual size; zooming in is the reader's.
    function opening() {
      if (!shown()) { return; }
      chooseMode();
      fit(1);
      if (barMode === 'side') { reflow(); }  // the view has its height now: the column takes it
    }
    // `whole`: the reader asked to see all of it (the Fit control); otherwise a drawing in a panel is kept at a readable size
    // and starts at its top left corner, the rest a drag away.
    function fit(most, whole) {  // the whole drawing in view; the Fit control may enlarge a small one a little; opening, turning, labels and focus never
      if (!shown()) { return; }
      touched = false; sizePort();
      var p = portSize();
      if (!p.w || !p.h) { return; }
      var s = Math.min(p.w / ext.w, p.h / ext.h, typeof most === 'number' ? most : 1.25), floor = whole ? 0 : readableFloor(), cut = s < floor;
      if (cut) { s = floor; }
      scale = s; tx = (p.w - ext.w * s) / 2 - ext.x0 * s; ty = (p.h - ext.h * s) / 2 - ext.y0 * s;
      if (cut && ext.w * s > p.w) { tx = -ext.x0 * s; }
      if (cut && ext.h * s > p.h) { ty = -ext.y0 * s; }
      apply();
      if (cut) { say('This drawing is larger than the window at a size that can be read. Drag to move about it, or press Fit to see all of it small.'); }
    }
    function setScale(s, centre, at) {
      var p = portSize(), ax = at ? at[0] : p.w / 2, ay = at ? at[1] : p.h / 2;
      if (!p.w || !p.h) { return; }
      touched = true;
      s = Math.max(0.15, Math.min(4, s));
      tx = ax - (ax - tx) * (s / scale); ty = ay - (ay - ty) * (s / scale); scale = s;
      if (centre === true && s === 1) { tx = Math.min(tx, 0) ; }
      apply();
    }
    function zoomBy(f, at) { setScale(scale * f, false, at); }
    // The port's size changed: a drawing never laid out (it was hidden) opens now; one the reader has not moved refits;
    // one they have zoomed or panned keeps its place and only takes the new size.
    function resized() {
      var p = portSize();
      if (!p.w || !p.h || (p.w === lastW && p.h === lastH && laidOut)) { return; }
      // While a flow plays here, the view keeps its zoom and place whatever changes size around it.
      if (!laidOut || (!touched && !wrapEl.classList.contains('smv-flowing'))) { reopen(); } else { apply(); }
    }
    // The drawing opens again for a new port: a framed one has its words sized anew too (they were sized for the old port, so
    // would no longer be the page's own size), then the whole is fitted.
    function reopen() {
      if (fr && laidOut && shown()) { build(); }
      opening();
    }

    /* the frame's own controls: a term pressed opens its meaning under its line, Technical detail unfolds, in the drawing.
       The layout grows (the text keeps its size), the view keeps its zoom, and the line pressed stays where it was on screen. */
    function frameSet(change, anchor) {
      if (!fr || !curSub) { return; }
      var was = anchor && fr.anchors[anchor] !== undefined ? fr.anchors[anchor] : null, key = actKey(document.activeElement);
      Object.keys(change).forEach(function (k) { frOpen[k] = change[k]; });
      var F = framed(lay, curSub, true);
      opts.ext = F.ext; opts.frame = F.fr; ext = F.ext; fr = F.fr;
      if (frEl && frEl.parentNode) { frEl.parentNode.removeChild(frEl); }
      frEl = drawFrame(svg.querySelector('.smv-view'), fr);
      frSmall = false;
      if (was !== null && fr.anchors[anchor] !== undefined) { ty += (was - fr.anchors[anchor]) * scale; }
      touched = true;
      var box = fr.reveals[anchor === 'tech' ? 'tech' : 'term'], opened = anchor === 'tech' ? frOpen.tech : frOpen.term !== null;
      if (box && opened) { frameShow(box); }
      buildMini();
      apply();
      var again = key && frEl.querySelector('[data-act="' + key[0] + '"]' + (key[1] === null ? '' : '[data-term="' + key[1] + '"]'));
      if (again) { try { again.focus({ preventScroll: true }); } catch (err) { again.focus(); } }
    }
    // Brings a box of the frame (in the drawing's units) to the reader. Folded words are unreadable, so first zoom in about the
    // box until they are (past the fold, with a little over); then move the view the least that puts the box in it. Sets the
    // view's numbers only: the caller applies them.
    function frameShow(box) {
      if (!fr || !box) { return; }
      if (fr.fs * scale < FR_LOD * 1.08) {
        var s2 = Math.min(4, FR_LOD * 1.5 / fr.fs), ax = (box.x + box.w / 2) * scale + tx, ay = (box.y + box.h / 2) * scale + ty;
        if (s2 > scale) { tx = ax - (ax - tx) * (s2 / scale); ty = ay - (ay - ty) * (s2 / scale); scale = s2; }
      }
      var to = panInto(box, null, freeRoom(), scale, tx, ty);
      tx = to.tx; ty = to.ty;
    }
    // A control of the frame reached by the keyboard comes into view, readable: Tab to a link or a word that is folded away, or
    // out of the view, never leaves the focus where nobody can see it.
    view.addEventListener('focusin', function (e) {
      var n = e.target;
      if (!frEl || !n || !n.getBBox || !frEl.contains(n) || !laidOut) { return; }
      var keys = true;
      try { keys = n.matches(':focus-visible'); } catch (err) { keys = true; }
      if (!keys) { return; }  // a press with the pointer is already where the reader is looking
      var b;
      try { b = n.getBBox(); } catch (err) { return; }
      touched = true;
      frameShow({ x: b.x, y: b.y, w: b.width, h: b.height });
      apply();
    });
    function actKey(n) {  // which frame control has the keyboard: [act, term]
      if (!n || !n.getAttribute || n.getAttribute('data-act') === null) { return null; }
      var t = n.getAttribute('data-term');
      return [n.getAttribute('data-act'), t === null ? null : +t];
    }
    function frameAct(n) {
      var act = n.getAttribute('data-act');
      if (act === 'tech') {
        frameSet({ tech: !frOpen.tech }, 'tech');
        say(frOpen.tech ? 'Technical detail shown, under the foot of the frame.' : 'Technical detail hidden.');
      } else if (act === 'term') {
        var k = +n.getAttribute('data-term'), t = g.card.terms[k];
        frameSet({ term: frOpen.term === k ? null : k }, 't' + k);
        say(frOpen.term === k && t ? t.term + ': ' + t.meaning + (t.here ? ' Here: ' + t.here : '') : 'Meaning hidden.');
      }
    }
    this.frameOpen = function () { return { tech: frOpen.tech, term: frOpen.term }; };
    view.addEventListener('click', function (e) {
      var n = e.target.closest && e.target.closest('[data-act]');
      if (n && svg && svg.contains(n)) { frameAct(n); }
    });
    view.addEventListener('keydown', function (e) {
      var n = e.target.closest && e.target.closest('[data-act]');
      if (n && (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar')) { e.preventDefault(); e.stopPropagation(); frameAct(n); return; }
      if ((e.key === 'Escape' || e.key === 'Esc') && frOpen.term !== null && svg && svg.contains(e.target)) {  // closes the meaning, keeps the place
        e.preventDefault(); e.stopPropagation();
        var k = frOpen.term;
        frameSet({ term: null }, 't' + k);
        var back = frEl && frEl.querySelector('[data-act="term"][data-term="' + k + '"]');
        if (back) { try { back.focus({ preventScroll: true }); } catch (err) { back.focus(); } }
      }
    });

    /* the map: docked in the top right corner of the view when the drawing is bigger than the view, only as tall as
       the map itself, so it never takes a full-height column. It can be made wider or narrower with the grip on its
       left edge, folded to a small tab, or enlarged. */
    var mini = document.createElement('div'); mini.className = 'smv-mini'; mini.hidden = true;
    var grip = document.createElement('div'); grip.className = 'smv-mini-grip'; grip.tabIndex = 0;
    grip.setAttribute('role', 'separator'); grip.setAttribute('aria-orientation', 'vertical');
    grip.setAttribute('aria-label', 'Resize the map: drag, or use the left and right arrow keys');
    grip.setAttribute('aria-valuemin', String(MINI_MIN)); grip.setAttribute('aria-valuemax', String(MINI_MAX));
    grip.setAttribute('aria-valuenow', String(Math.round(getPrefs().miniW)));
    var miniHead = document.createElement('div'); miniHead.className = 'smv-mini-head';
    var miniTitle = document.createElement('span'); miniTitle.className = 'smv-mini-title'; miniTitle.textContent = 'Map';
    var miniMinBtn = control('Minimise', 'Minimise the map to a small tab', 'minimise', function () { setPrefs({ mini: 'min' }); });
    var miniMaxBtn = control('Enlarge', 'Enlarge the map', 'maximise', function () { setPrefs({ mini: miniState() === 'max' ? 'open' : 'max' }); });
    miniMinBtn.classList.add('smv-btn-s'); miniMaxBtn.classList.add('smv-btn-s');
    miniHead.appendChild(miniTitle); miniHead.appendChild(miniMaxBtn); miniHead.appendChild(miniMinBtn);
    var miniBody = document.createElement('div'); miniBody.className = 'smv-mini-body';
    miniBody.setAttribute('aria-hidden', 'true');  // a pointer short cut: the keys and the toolbar do the same
    mini.appendChild(grip); mini.appendChild(miniHead); mini.appendChild(miniBody);
    var miniTab = control('Map', 'Map: show the map of the whole drawing', 'map', function () { setPrefs({ mini: 'open' }); });
    miniTab.classList.add('smv-mini-tab'); miniTab.hidden = true;
    stage.appendChild(mini); view.appendChild(miniTab);
    var miniSvg = null, miniBox = null;
    function buildMini() {
      // The new copy starts at the old map's size, never the drawing's full size: a full-size copy would squeeze the
      // view to nothing, and the view needs a size before the map can be sized again.
      var was = miniSvg ? [miniSvg.getAttribute('width'), miniSvg.getAttribute('height')] : ['160', '90'];
      miniBody.textContent = '';
      miniSvg = svg.cloneNode(true);
      miniSvg.setAttribute('width', was[0]); miniSvg.setAttribute('height', was[1]);
      miniSvg.removeAttribute('class');
      miniSvg.querySelectorAll('[tabindex]').forEach(function (n) { n.removeAttribute('tabindex'); n.removeAttribute('role'); });
      // The copy is only a map: it must not look like stages and paths to the page's click handlers.
      // Nor carry the marks a flow lights up: a highlight shows in the drawing, never in its map.
      miniSvg.querySelectorAll('g.node,g.edge,g.edge-row,.smv-label,.smv-link,.smv-bbox,.smv-any,[data-ns],[data-n],[data-state]').forEach(function (n) {
        ['class', 'data-state', 'data-n', 'data-ns', 'data-box', 'data-anchor', 'data-name', 'data-for', 'role', 'aria-label'].forEach(function (a) { n.removeAttribute(a); });
      });
      miniSvg.querySelectorAll('a').forEach(function (n) { n.removeAttribute('href'); });  // a box in the map is not a way to its drawing
      miniSvg.setAttribute('aria-hidden', 'true');
      miniSvg.setAttribute('viewBox', ext.x0 + ' ' + ext.y0 + ' ' + ext.w + ' ' + ext.h);
      miniSvg.querySelector('.smv-view').removeAttribute('transform');
      miniBox = el('rect', { 'class': 'smv-mini-box', fill: 'rgba(26,86,219,.08)', stroke: C.focus, 'stroke-width': Math.max(2, ext.w / 120) }, miniSvg);
      miniBody.appendChild(miniSvg);
      updateMini();
    }
    // Judged against the room without the map, so showing the map (docked beside the view, so the view is narrower
    // while it shows) never hides it again.
    function miniNeeded() {
      var p = portSize(), w = (stage.clientWidth || p.w + sideW()) - sideW();
      return !!lay && !!p.w && (ext.w * scale > w + 4 || ext.h * scale > p.h + 4);
    }
    function updateMini() {
      if (!miniBox) { return; }
      var p = portSize(), show = miniNeeded(), st = miniState();
      mini.hidden = !show || st === 'min';
      miniTab.hidden = !show || st !== 'min';
      mapBtn.setAttribute('aria-pressed', show && st !== 'min' ? 'true' : 'false');
      grip.setAttribute('aria-valuenow', String(Math.round(getPrefs().miniW)));
      grip.setAttribute('aria-valuetext', 'Map ' + Math.round(getPrefs().miniW) + ' pixels wide');
      if (mini.hidden) { return; }
      var large = st === 'max', sw = (stage.clientWidth || p.w + sideW()) - sideW();
      var mw = large ? Math.min(sw * 0.6, 560) : Math.min(getPrefs().miniW, sw * (phone() ? 0.35 : 0.45));
      // As tall as the map is at that width, capped: a panel at the top beside the view, never a full-height column.
      var room = Math.max(40, p.h * (large ? 1 : 0.6) - 40);  // the map's head takes about 34px
      var mh = mw * ext.h / ext.w;
      if (mh > room) { mh = room; mw = mh * ext.w / ext.h; }
      miniSvg.setAttribute('width', mw.toFixed(1)); miniSvg.setAttribute('height', mh.toFixed(1));
      if (large) { setControl(miniMaxBtn, 'Smaller', 'Smaller: make the map small again', 'restore'); }
      else { setControl(miniMaxBtn, 'Enlarge', 'Enlarge the map', 'maximise'); }
      miniBox.setAttribute('x', -tx / scale); miniBox.setAttribute('y', -ty / scale);
      miniBox.setAttribute('width', p.w / scale); miniBox.setAttribute('height', p.h / scale);
    }
    // Dragging in the map moves the view with the pointer, all the way, not only where it is let go.
    var miniDrag = null;
    function miniMove(e) {
      var r = miniSvg.getBoundingClientRect(), p = portSize();
      if (!r.width || !r.height) { return; }
      var x = ext.x0 + (e.clientX - r.left) / r.width * ext.w, y = ext.y0 + (e.clientY - r.top) / r.height * ext.h;
      glideId++; touched = true;
      tx = p.w / 2 - x * scale; ty = p.h / 2 - y * scale; apply();
    }
    miniBody.addEventListener('pointerdown', function (e) {
      if (e.button > 0) { return; }
      e.preventDefault(); miniDrag = e.pointerId;
      try { miniBody.setPointerCapture(e.pointerId); } catch (err) { /* it still follows while over the map */ }
      miniMove(e);
    });
    miniBody.addEventListener('pointermove', function (e) { if (miniDrag === e.pointerId) { miniMove(e); } });
    function miniUp(e) { if (miniDrag === e.pointerId) { miniDrag = null; } }
    miniBody.addEventListener('pointerup', miniUp);
    miniBody.addEventListener('pointercancel', miniUp);
    mini.addEventListener('click', function (e) {
      e.stopPropagation();  // moving about the map is not asking for an explanation
    });
    var gripDrag = null;
    grip.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      gripDrag = { id: e.pointerId, x: e.clientX, w: miniSvg ? +miniSvg.getAttribute('width') : getPrefs().miniW };
      try { grip.setPointerCapture(e.pointerId); } catch (err) { /* resizes while over the grip */ }
    });
    grip.addEventListener('pointermove', function (e) {
      if (!gripDrag || gripDrag.id !== e.pointerId) { return; }
      var p = getPrefs();  // live as it moves; kept when it is let go
      p.miniW = Math.max(MINI_MIN, Math.min(MINI_MAX, gripDrag.w + (gripDrag.x - e.clientX)));
      p.mini = 'open'; touched = true; updateMini();  // the view keeps its place while the map changes size
    });
    function gripUp(e) {
      if (!gripDrag || gripDrag.id !== e.pointerId) { return; }
      gripDrag = null; setPrefs({ miniW: getPrefs().miniW, mini: 'open' });
    }
    grip.addEventListener('pointerup', gripUp);
    grip.addEventListener('pointercancel', gripUp);
    grip.addEventListener('keydown', function (e) {
      var w = getPrefs().miniW;
      if (e.key === 'ArrowLeft') { setPrefs({ miniW: Math.min(MINI_MAX, w + 20), mini: 'open' }); }
      else if (e.key === 'ArrowRight') { setPrefs({ miniW: Math.max(MINI_MIN, w - 20), mini: 'open' }); }
      else { return; }
      e.preventDefault();
    });

    /* the current step of a flow: centred in view, marked on the map */
    var curStep = null, stepMark = null, glideId = 0;
    function nodeFor(id) {
      var all = svg.querySelectorAll('g.node');
      for (var i = 0; i < all.length; i++) { if (all[i].getAttribute('data-state') === id) { return all[i]; } }
      return null;
    }
    // The step's parts: its line and its words, or its stage for the problem step (or a step that is only a stage).
    function stepParts(step) {
      if (!svg || !step) { return []; }
      var n = step.n ? +step.n : 0, out = [];
      var end = step.end && step.state ? nodeFor(step.state) : null;
      if (end) { return [end]; }  // the closing step is about the stage the flow finishes in, not the path into it
      if (n && !step.problem) {
        svg.querySelectorAll('g.edge[data-n="' + n + '"],g.edge[data-ns~="' + n + '"],g.smv-label[data-ns~="' + n + '"]').forEach(function (x) { out.push(x); });
      }
      var nd = step.state ? nodeFor(step.state) : null;
      if (!out.length && nd) { out.push(nd); }
      if (!out.length && n) { svg.querySelectorAll('g.edge[data-ns~="' + n + '"]').forEach(function (x) { out.push(x); }); }
      return out;
    }
    // Where the step is, in the drawing's own units (whatever the view's zoom), and the point its line starts from.
    function stepBox(step) {
      var parts = stepParts(step), box = null, start = null;
      parts.forEach(function (x) {
        var b = null;
        try { b = x.getBBox && x.getBBox(); } catch (err) { b = null; }
        if (!b || (!b.width && !b.height)) { return; }
        // a word block is moved into place by its own translate, which its box leaves out
        var m = /translate\(([-\d.]+)[ ,]+([-\d.]+)\)/.exec(x.getAttribute('transform') || ''), dx = m ? +m[1] : 0, dy = m ? +m[2] : 0;
        var r = { x: b.x + dx, y: b.y + dy, x2: b.x + dx + b.width, y2: b.y + dy + b.height };
        box = box ? { x: Math.min(box.x, r.x), y: Math.min(box.y, r.y), x2: Math.max(box.x2, r.x2), y2: Math.max(box.y2, r.y2) } : r;
        var ln = !start && x.classList.contains('edge') && x.querySelector('path:not(.hit)');
        if (ln && ln.getPointAtLength) { try { var q = ln.getPointAtLength(0); start = { x: q.x, y: q.y }; } catch (err) { /* the box will do */ } }
      });
      return box ? { x: box.x, y: box.y, w: box.x2 - box.x, h: box.y2 - box.y, start: start } : null;
    }
    function stepCentre(step) {  // in the drawing's own units
      var b = stepBox(step);
      return b ? { x: b.x + b.w / 2, y: b.y + b.h / 2 } : null;
    }
    // The part of the view nothing covers: the step bar, an explanation open in the view, a phone's open toolbar.
    function freeRoom() {
      var p = portSize(), vr = view.getBoundingClientRect(), room = { l: 0, t: 0, r: p.w, b: p.h };
      var over = [flowBar, wrapEl.querySelector('.ctx.ctx-in-view')];
      over.forEach(function (o) {
        if (!o || o.hidden || !o.getBoundingClientRect) { return; }
        var r = o.getBoundingClientRect(), l = r.left - vr.left, t = r.top - vr.top, rr = r.right - vr.left, bb = r.bottom - vr.top;
        if (!r.width || !r.height || rr <= room.l || l >= room.r || bb <= room.t || t >= room.b) { return; }
        // give up whichever side loses the least of the view
        var cuts = [['r', (room.r - Math.max(room.l, l)) * (room.b - room.t), Math.max(room.l, l)],
                    ['l', (Math.min(room.r, rr) - room.l) * (room.b - room.t), Math.min(room.r, rr)],
                    ['b', (room.b - Math.max(room.t, t)) * (room.r - room.l), Math.max(room.t, t)],
                    ['t', (Math.min(room.b, bb) - room.t) * (room.r - room.l), Math.min(room.b, bb)]];
        cuts.sort(function (a, b) { return a[1] - b[1]; });
        room[cuts[0][0]] = cuts[0][2];
      });
      return room;
    }
    function markMini(c, problem) { stepMark = c ? { x: c.x, y: c.y, problem: !!problem } : null; drawMiniMark(); }
    function drawMiniMark() {
      if (!miniSvg) { return; }
      var old = miniSvg.querySelector('.smv-mini-step');
      if (old) { old.parentNode.removeChild(old); }
      if (!stepMark) { return; }
      var r = Math.max(ext.w, ext.h) / 28, col = stepMark.problem ? C.sev.critical : C.focus;
      var gm = el('g', { 'class': 'smv-mini-step' }, miniSvg);
      el('circle', { cx: stepMark.x, cy: stepMark.y, r: r, fill: 'none', stroke: col, 'stroke-width': r / 3 }, gm);
      el('circle', { cx: stepMark.x, cy: stepMark.y, r: r / 3, fill: col }, gm);
    }
    // A flow keeps the reader's view: it never zooms, and moves only when the step is not wholly in view, by the
    // least that brings it in; smoothly, unless motion is to be kept down.
    // `also`: a box that must be in view too (see panWith).
    function glide(box, instant, also) {
      var p = portSize();
      if (!p.w || !p.h || !box) { return; }
      var to = panWith(box, also, freeRoom(), scale, tx, ty);
      if (Math.abs(to.tx - tx) < 0.5 && Math.abs(to.ty - ty) < 0.5) { return; }  // already in view: nothing moves
      var x1 = to.tx, y1 = to.ty, my = ++glideId;
      touched = true;
      if (instant) { tx = x1; ty = y1; apply(); return; }
      var x0 = tx, y0 = ty, t0 = null, D = 450;
      function frame(ts) {
        if (my !== glideId) { return; }  // the reader moved it, or the next step came
        if (t0 === null) { t0 = ts; }
        var k = Math.min(1, (ts - t0) / D), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        tx = x0 + (x1 - x0) * e; ty = y0 + (y1 - y0) * e; apply();
        if (k < 1) { requestAnimationFrame(frame); }
      }
      requestAnimationFrame(frame);
    }
    // `gentle`: move only if no part of the step is in view at all (the whole flow opens where the reader is).
    this.toStep = function (step, instant, gentle, also) {
      curStep = step;
      var box = stepBox(step);
      markMini(box ? { x: box.x + box.w / 2, y: box.y + box.h / 2 } : null, step.problem);
      if (!box) { return; }
      if (gentle) {
        var room = freeRoom(), x0 = box.x * scale + tx, y0 = box.y * scale + ty;
        if (x0 + box.w * scale > room.l && x0 < room.r && y0 + box.h * scale > room.t && y0 < room.b) { return; }
      }
      glide(box, instant, also || null);
    };
    /* A flow's movement lives in the drawing, in its own units, so it pans and zooms with it: the moving dashes just
       above the lines and under the words, the token on top of everything. A rebuild makes them afresh. */
    this.lineOf = function (step) {
      if (!svg || !step || !step.n) { return null; }
      var n = +step.n, ln = svg.querySelector('g.edge[data-n="' + n + '"]') || svg.querySelector('g.edge[data-ns~="' + n + '"]');
      return ln ? ln.querySelector('path:not(.hit)') : null;
    };
    // Where a note for this step's line goes in this drawing, or null: none fits in clear space.
    this.notePlace = function (step, text) {
      if (!lay || !step || !step.n || !text || text.length > NOTE_MAX) { return null; }  // too long for beside a line: a marker
      return notePlace(lay, +step.n, Math.ceil(measure(text, NOTE_FS, 600)) + 2 * NOTE_PAD, NOTE_H, fr);
    };
    this.markerPlace = function (step) {
      if (!lay || !step || !step.n) { return null; }
      return notePlace(lay, +step.n, MARKER_W, NOTE_H, fr);
    };
    this.stageAt = function (id) {
      var nd = id && svg ? nodeFor(id) : null, c = nd && nd.querySelector('rect.body');
      return c ? { x: +c.getAttribute('x') + c.getAttribute('width') / 2, y: +c.getAttribute('y') + c.getAttribute('height') / 2 } : null;
    };
    this.stageName = function (id) {
      var nd = id && svg ? nodeFor(id) : null;
      return nd ? nd.getAttribute('data-name') : null;
    };
    this.pathFrom = function (n) {
      for (var i = 0; i < g.edges.length; i++) { if (g.edges[i].n === +n) { return g.edges[i].f; } }
      return null;
    };
    this.motionLayer = function () {
      var v = svg && svg.querySelector('.smv-view');
      if (!v) { return null; }
      var belts = v.querySelector('.smv-belts'), top = v.querySelector('.smv-toks');
      if (!belts) {
        belts = el('g', { 'class': 'smv-belts', 'pointer-events': 'none', 'aria-hidden': 'true' });
        v.insertBefore(belts, v.firstChild ? v.firstChild.nextSibling : null);  // over the lines, under the words
      }
      if (!top) { top = el('g', { 'class': 'smv-toks', 'pointer-events': 'none', 'aria-hidden': 'true' }, v); }
      return { belts: belts, top: top, svg: svg };
    };
    this.takeFlowBar = function (b) {
      if (laidOut) { touched = true; }  // from here the reader's view is kept: nothing refits it while the flow plays
      if (b.parentNode !== wrapEl || b.nextSibling !== status) { wrapEl.insertBefore(b, status); }
      wrapEl.classList.add('smv-flowing');
      this.flowSized();
    };
    // The step bar's real height (its caption wraps): an explanation opened in the view stops above it,
    // and on a phone the drawing gives up that much room so the bar's buttons stay on the screen.
    this.flowSized = function () {
      if (!flowBar || flowBar.parentNode !== wrapEl) { return; }
      wrapEl.style.setProperty('--smv-flow-h', (flowBar.offsetHeight + status.offsetHeight) + 'px');
      if (phone() && !document.fullscreenElement && !wrapEl.classList.contains('smv-full')) {
        var before = view.style.height;
        sizePort();
        if (view.style.height !== before) { resized(); }
      }
    };
    this.dropFlowBar = function () {
      wrapEl.classList.remove('smv-flowing'); wrapEl.style.removeProperty('--smv-flow-h'); curStep = null; markMini(null);
      if (phone()) { sizePort(); resized(); }
    };

    /* moving about: drag to pan; pinch or ctrl/cmd + wheel to zoom; keys */
    var drag = null, touches = {};
    view.addEventListener('pointerdown', function (e) {
      if (e.target.closest && e.target.closest('.smv-mini-tab')) { return; }
      glideId++;  // the reader takes over from any glide in progress
      if (e.pointerType === 'touch') {
        touches[e.pointerId] = [e.clientX, e.clientY];
        var full = document.fullscreenElement || wrapEl.classList.contains('smv-full');
        if (Object.keys(touches).length < 2 && !full) { return; }  // one finger scrolls the page, not the drawing
      }
      drag = { x: e.clientX, y: e.clientY, tx: tx, ty: ty, moved: false };
    });
    view.addEventListener('pointermove', function (e) {
      if (e.pointerType === 'touch' && touches[e.pointerId]) {
        var ids = Object.keys(touches);
        if (ids.length === 2) {
          var o = touches[ids[0]], q = touches[ids[1]], d0 = Math.hypot(o[0] - q[0], o[1] - q[1]);
          touches[e.pointerId] = [e.clientX, e.clientY];
          o = touches[ids[0]]; q = touches[ids[1]];
          var d1 = Math.hypot(o[0] - q[0], o[1] - q[1]), r = view.getBoundingClientRect();
          if (d0 > 0) { zoomBy(d1 / d0, [(o[0] + q[0]) / 2 - r.left, (o[1] + q[1]) / 2 - r.top]); }
          e.preventDefault(); return;
        }
        touches[e.pointerId] = [e.clientX, e.clientY];
      }
      if (!drag) { return; }
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 4) { return; }
      if (!drag.moved) { drag.moved = true; view.setPointerCapture(e.pointerId); view.classList.add('dragging'); }
      touched = true;
      tx = drag.tx + dx; ty = drag.ty + dy; apply();
    });
    function endDrag(e) {
      delete touches[e.pointerId];
      if (drag && drag.moved) { view.classList.remove('dragging'); suppressClick = true; setTimeout(function () { suppressClick = false; }, 0); }
      drag = null;
    }
    var suppressClick = false;
    view.addEventListener('pointerup', endDrag);
    view.addEventListener('pointercancel', endDrag);
    view.addEventListener('click', function (e) {
      if (suppressClick) { e.stopPropagation(); e.preventDefault(); return; }
      var to = e.target.closest && e.target.closest('a.smv-go');
      if (to && isFull()) {  // a sub-process's own drawing is on the page behind full screen: leave it, then go there
        e.stopPropagation(); e.preventDefault();
        var href = to.getAttribute('href');
        leaveFull();
        setTimeout(function () {
          if (location.hash === href) { window.dispatchEvent(new Event('hashchange')); } else { location.hash = href; }
        }, 150);
        return;
      }
      var n = e.target.closest && e.target.closest('g.node');
      if (picking && n) {
        e.stopPropagation(); picking = false;
        focusOn = n.getAttribute('data-state'); setFocusBtn(); build(); opening();
      }
    }, true);
    view.addEventListener('wheel', function (e) {
      if (!(e.ctrlKey || e.metaKey)) { return; }  // a plain wheel scrolls the page; ctrl, cmd or a trackpad pinch zooms
      e.preventDefault();
      var r = view.getBoundingClientRect();
      zoomBy(Math.exp(-e.deltaY * 0.0022), [e.clientX - r.left, e.clientY - r.top]);
    }, { passive: false });
    view.addEventListener('keydown', function (e) {
      if (e.target !== view) { return; }
      var k = e.key, step = 60;
      if (k === '+' || k === '=') { zoomBy(1.25); }
      else if (k === '-' || k === '_') { zoomBy(0.8); }
      else if (k === '0') { fit(undefined, true); }
      else if (k === '1') { setScale(1); }
      else if (k === 'ArrowLeft') { touched = true; tx += step; apply(); }
      else if (k === 'ArrowRight') { touched = true; tx -= step; apply(); }
      else if (k === 'ArrowUp') { touched = true; ty += step; apply(); }
      else if (k === 'ArrowDown') { touched = true; ty -= step; apply(); }
      else { return; }
      glideId++;
      e.preventDefault();
    });
    /* hover: a stage's own paths stand out and the rest step back */
    view.addEventListener('pointerover', function (e) {
      var n = e.target.closest && e.target.closest('g.node');
      svg.classList.toggle('smv-hover', !!n);
      svg.querySelectorAll('.smv-near').forEach(function (x) { x.classList.remove('smv-near'); });
      if (!n) { return; }
      var id = n.getAttribute('data-state'); n.classList.add('smv-near');
      g.edges.forEach(function (ed) {
        if (ed.f === id || ed.t === id) {
          svg.querySelectorAll('[data-ns~="' + ed.n + '"],[data-n="' + ed.n + '"]').forEach(function (x) { x.classList.add('smv-near'); });
          var other = svg.querySelector('g.node[data-state="' + CSS.escape(ed.f === id ? ed.t : ed.f) + '"]');
          if (other) { other.classList.add('smv-near'); }
        }
      });
      svg.querySelectorAll('.smv-any').forEach(function (x) { if (x.getAttribute('data-for') === id) { x.classList.add('smv-near'); } });
      svg.querySelectorAll('.smv-link,.smv-link-words').forEach(function (x) {  // and the dark boxes it hangs on
        if (x.getAttribute('data-anchor') !== id) { return; }
        x.classList.add('smv-near');
        svg.querySelectorAll('.smv-bbox[data-box="' + x.getAttribute('data-box') + '"]').forEach(function (b) { b.classList.add('smv-near'); });
      });
    });
    view.addEventListener('pointerleave', function () { svg.classList.remove('smv-hover'); });
    function runFind() {
      var q = find.value.trim().toLowerCase();
      svg.querySelectorAll('g.node').forEach(function (n) {
        var hit = q && (n.getAttribute('data-name') || '').toLowerCase().indexOf(q) >= 0;  // the name only, not the notes in its title
        n.classList.toggle('smv-hit', !!hit);
      });
      var first = q && svg.querySelector('g.node.smv-hit');
      say(q ? (first ? '' : 'No stage matches “' + find.value + '”.') : '');
      if (first) { centreOn(first); }
    }
    find.addEventListener('input', runFind);
    function centreOn(node) {
      var r = node.querySelector('rect.body'), p = portSize();
      if (!r || !p.w || !p.h) { return; }
      var x = +r.getAttribute('x') + r.getAttribute('width') / 2, y = +r.getAttribute('y') + r.getAttribute('height') / 2;
      if (scale < 0.8) { scale = 1; }
      touched = true; glideId++;
      tx = p.w / 2 - x * scale; ty = p.h / 2 - y * scale; apply();
    }

    // What the page-wide handlers (below) ask of this drawing.
    var wasFull = false;
    this.fullChanged = function () {  // only the drawing that entered or left full screen refits
      var now = document.fullscreenElement === wrapEl;
      if (now === wasFull) { return; }
      wasFull = now;
      if (now) { view.style.height = ''; } else { guestsHome(); }
      setFullBtn();
      setTimeout(function () { chooseMode(); fit(); reflow(); }, 60);
    };
    this.exitFull = leaveFull;
    this.forPrint = function (on) {  // on paper the whole drawing shows, not the part in view
      printing = on;
      if (!svg || !lay) { return; }
      if (on) {  // the machine alone: the card's own words, on the page, say the rest (the frame is not printed)
        var pe = fr ? { x0: 0, y0: 0, w: lay.w, h: lay.h } : ext;
        svg.setAttribute('viewBox', pe.x0 + ' ' + pe.y0 + ' ' + pe.w + ' ' + pe.h);
        svg.setAttribute('width', pe.w); svg.setAttribute('height', pe.h);
        svg.querySelector('.smv-view').removeAttribute('transform');
        wrapEl.classList.add('smv-printing');
      } else { wrapEl.classList.remove('smv-printing'); apply(); }
    };
    // A viewport turned from portrait to landscape (or the reverse) moves the toolbar between the foot and the left edge.
    function settleMode() {
      if (!laidOut || printing || !shown() || barMode === desiredMode()) { return; }
      chooseMode();
      if (!touched && !wrapEl.classList.contains('smv-flowing')) { reopen(); } else { apply(); }
    }
    this.resized = function () { settleMode(); resized(); reflow(); };
    this.prefsChanged = function () {
      var p = getPrefs();
      wrapEl.classList.toggle('smv-labels', p.labels);
      labelsSw.setAttribute('aria-checked', p.labels ? 'true' : 'false');
      updateMini();
      settleMode();  // crossing to or from a phone moves the toolbar between the left edge and the foot
      // Words beside the icons make the column wider: an untouched drawing is fitted again, the toolbar placed anew;
      // one the reader has moved (or a flow playing) keeps its zoom, but the column is measured again and takes its new width
      var changed = p.labels !== labelsSeen, first = labelsSeen === null;
      labelsSeen = p.labels;
      if (changed && !first && laidOut && !touched && !wrapEl.classList.contains('smv-flowing')) { opening(); }
      else if (changed && !first && laidOut && barMode === 'side') {
        var was = dims.bw;
        measureBar(); bar.style.width = dims.bw + 'px';
        reflow(); if (dims.bw !== was) { apply(); }  // the view is narrower or wider now: the drawing takes the new size
      }
      reflow();
      if (!menu.hidden) { placeMenu(); }  // the column may be wider now: the open menu moves to stay beside it
    };
    var labelsSeen = null;

    // Nothing on the page changes until the drawing has been built: a failure leaves the plain fallback as it was.
    build();
    var fallback = Array.prototype.slice.call(host.childNodes);
    try {
      host.textContent = '';
      host.appendChild(wrapEl);
      host.classList.add('smv-ready');
      this.prefsChanged();
      opening();
      var card = fr && host.closest ? host.closest('article.finding') : null;
      if (card) {  // the drawing now says what the card's own words say: the page hides them from the eye (not on paper)
        card.classList.add('smv-carded');
        // The drawing's own links and controls are the way for a keyboard; the hidden copies keep their words for a screen reader
        // but are not a second set of tab stops that nobody can see.
        card.querySelectorAll('h4.fwhat a, dl.plain a, dl.plain button, details.tech a, details.tech summary').forEach(function (n) {
          n.setAttribute('tabindex', '-1');
        });
      }
    } catch (err) {
      host.textContent = '';
      fallback.forEach(function (n) { host.appendChild(n); });
      host.classList.remove('smv-ready');
      throw err;
    }
    if (window.ResizeObserver) {
      // Answered on the next frame, never inside the observer's own callback: settling the toolbar there changes the size of what
      // is observed, which the browser reports as a window error ("undelivered notifications").
      var roWait = 0;
      var ro = new ResizeObserver(function () {
        if (roWait) { return; }
        var run = function () { roWait = 0; self.resized(); };
        roWait = typeof requestAnimationFrame === 'function' ? requestAnimationFrame(run) : (run(), 0);
      });
      ro.observe(view); ro.observe(bar);
    }
    this.host = host; this.svg = function () { return svg; };
    instances.push(this);
    installGlobals();
    transportShow();  // a flow already running here shows in this toolbar
  }

  /* ---------- the flow: a path shown moving inside its drawing ----------
     One flow plays at a time on the page. It opens on the whole flow: every step's line lit at once and moving from
     its start to its end at one steady speed, like a conveyor, until the reader acts. Play goes step by step by
     itself: the step's line strongly lit, those done quieter, and one token travelling along each line, through the
     stage it reaches and on into the next. Space plays and pauses, the arrow keys step, Escape stops; a pause holds
     every movement still. When the device asks for less motion nothing moves: the whole path is marked (its arrowheads
     show the way) and Back and Next go one step at a time. A flow ends on its last step; it never starts over by itself.
     The page says what the steps are (cfg.steps), where each one is drawn (cfg.hostFor), marks them (cfg.show, with
     `whole` for the whole flow), explains one (cfg.explain) and clears its marks at the end (cfg.clear). */
  var flow = null, flowBar = null, fb = {};
  var BELT_DASH = 6, BELT_GAP = 10, BELT_SPEED = 100;  // the moving dashes: their length and gap, and drawing units a second
  var BELT_RUN = (BELT_DASH + BELT_GAP) * 10;  // how far one cycle of the dash animation moves them (whole patterns)
  var BELT_RANK = { quiet: 0, now: 1, problem: 2 };
  var TRAVEL = 0.7;  // the share of a step the token takes along its line; the rest takes it through the stage
  function nowMs() { var p = window.performance; return p && p.now ? p.now() : Date.now(); }
  function frame(fn) { return typeof requestAnimationFrame === 'function' ? requestAnimationFrame(fn) : 0; }
  function unframe(id) { if (id && typeof cancelAnimationFrame === 'function') { cancelAnimationFrame(id); } }
  function makeFlowBar() {
    if (flowBar) { return; }
    flowBar = document.createElement('div'); flowBar.className = 'smv-flow'; flowBar.setAttribute('role', 'group');
    flowBar.classList.toggle('smv-labels', getPrefs().labels);
    if (window.ResizeObserver) {  // its caption wraps to more or fewer lines: the drawing it sits in is told
      new ResizeObserver(function () { if (flow && flow.inst) { flow.inst.flowSized(); } }).observe(flowBar);
    }
    fb.prog = document.createElement('div'); fb.prog.className = 'smv-flow-prog'; fb.prog.setAttribute('role', 'progressbar');
    fb.prog.setAttribute('aria-label', 'How far through the flow'); fb.prog.setAttribute('aria-valuemin', '1');
    fb.fill = document.createElement('div'); fb.fill.className = 'smv-flow-fill'; fb.prog.appendChild(fb.fill);
    var row = document.createElement('div'); row.className = 'smv-flow-row';
    fb.hold = control('Pause', 'Pause: hold the whole flow still', 'pause', function () { flowHold(); });
    fb.hold.setAttribute('aria-pressed', 'false');
    fb.whole = control('Whole flow', 'Whole flow: show every step moving at once', 'whole', flowShowWhole);
    fb.stop = control('Stop', 'Stop the flow', 'close', stopFlow);
    // How it happens: the overall account (Why), and a choice between the overview and each step's own account.
    fb.why = control('Why', 'Why: how this happens, in a few sentences', 'why', function () { flowWhy(fb.why); });
    fb.ov = control('Overview', 'Overview: the whole flow, and how it happens', 'overview', function () { flowView('overview'); });
    fb.sbs = control('Step by step', 'Step by step: what lets each step happen', 'steps', function () { flowView('step'); });
    fb.view = document.createElement('span'); fb.view.className = 'smv-flow-view'; fb.view.setAttribute('role', 'group');
    fb.view.setAttribute('aria-label', 'Explain it as');
    fb.ov.setAttribute('data-fb', 'overview'); fb.sbs.setAttribute('data-fb', 'stepwise');
    fb.view.appendChild(fb.ov); fb.view.appendChild(fb.sbs);
    // Under the caption, going step by step: one line on what lets the step happen, opening in place to the full account.
    fb.mrow = document.createElement('div'); fb.mrow.className = 'smv-flow-mech'; fb.mrow.hidden = true;
    fb.mech = document.createElement('button'); fb.mech.type = 'button'; fb.mech.className = 'smv-flow-mline';
    fb.mech.setAttribute('aria-expanded', 'false'); fb.mech.setAttribute('aria-controls', 'smv-flow-card');
    fb.mech.setAttribute('data-tip', 'How this step happens'); fb.mech.setAttribute('data-fb', 'mline');
    fb.mtext = document.createElement('span'); fb.mech.appendChild(fb.mtext);
    fb.mech.addEventListener('click', function () { flowCard(!(flow && flow.cardOpen)); });
    fb.card = document.createElement('div'); fb.card.id = 'smv-flow-card'; fb.card.className = 'smv-flow-card'; fb.card.hidden = true;
    fb.card.setAttribute('role', 'region'); fb.card.setAttribute('aria-label', 'How this step happens');
    fb.mrow.appendChild(fb.mech); fb.mrow.appendChild(fb.card);
    fb.cap = document.createElement('button'); fb.cap.type = 'button'; fb.cap.className = 'smv-flow-cap';
    fb.cap.setAttribute('data-tip', 'Explain this step');
    fb.count = document.createElement('span'); fb.count.className = 'smv-flow-count';
    fb.text = document.createElement('span'); fb.text.className = 'smv-flow-text';
    fb.cap.appendChild(fb.count); fb.cap.appendChild(fb.text);
    fb.cap.addEventListener('click', function () {
      if (!flow) { return; }
      if (flow.mode === 'whole') { flowStep(1); return; }  // the whole flow's caption: go through it from the first step
      if (!flow.cfg.explain) { return; }
      flowPause();  // that step's explanation, inside the drawing's view
      flow.cfg.explain(flow.i, fb.cap, flow.inst ? flow.inst.wrap : null);
    });
    [['hold', fb.hold], ['whole', fb.whole]].forEach(function (x) {
      x[1].setAttribute('data-fb', x[0]); row.appendChild(x[1]);
    });
    row.appendChild(fb.cap);
    fb.why.setAttribute('data-fb', 'why'); row.appendChild(fb.why); row.appendChild(fb.view);
    fb.stop.setAttribute('data-fb', 'stop'); row.appendChild(fb.stop);
    fb.live = document.createElement('div'); fb.live.className = 'smv-sr'; fb.live.setAttribute('role', 'status'); fb.live.setAttribute('aria-live', 'polite');
    flowBar.appendChild(fb.prog); flowBar.appendChild(row); flowBar.appendChild(fb.mrow); flowBar.appendChild(fb.live);
  }
  function instanceFor(h) {
    make(h);
    for (var i = 0; i < instances.length; i++) { if (instances[i].host === h) { return instances[i]; } }
    return null;
  }
  function flowInst(k) { var h = flow.cfg.hostFor ? flow.cfg.hostFor(k) : null; return h ? instanceFor(h) : null; }
  // The step bar sits along the bottom of this drawing, or floats on the page when there is none.
  function flowHome(inst) {
    if (flow.inst && flow.inst !== inst) {  // the flow moves on to another machine's drawing
      if (flow.inst.isFull()) { flow.inst.exitFull(); }
      flow.inst.dropFlowBar();
    }
    flow.inst = inst;
    if (inst) { inst.takeFlowBar(flowBar); }
    else if (flowBar.parentNode !== document.body) { document.body.appendChild(flowBar); }
    flowBar.classList.toggle('smv-flow-float', !inst);
  }
  function flowInView(inst, st, gentle) {
    if (!inst) { return; }
    inst.flowSized();  // measured with this caption, before the view moves
    // In step by step, the note on the step's line ("no admin check here") is brought into view with the step.
    var m = flow && flow.mode === 'step' ? flow.m : null, note = m && m.mark && inst.notePlace ? inst.notePlace(st, m.mark) : null;
    if (!note && m && m.mark && inst.markerPlace) { note = inst.markerPlace(st); }  // no room for its words: its marker
    inst.toStep(st, reduced(), gentle, note);
    if (!inst.isFull()) {
      try { inst.wrap.scrollIntoView({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' }); } catch (err) { inst.wrap.scrollIntoView(false); }
    }
  }
  function flowCaption(count, words, label, live, done, total, valuetext) {
    fb.count.textContent = count + ': ';
    fb.text.textContent = words;
    fb.cap.setAttribute('aria-label', label);
    fb.fill.style.width = (done / total * 100).toFixed(1) + '%';
    fb.prog.setAttribute('aria-valuemax', String(total)); fb.prog.setAttribute('aria-valuenow', String(done));
    fb.prog.setAttribute('aria-valuetext', valuetext);
    fb.live.textContent = live;
  }
  // The whole flow at once: every step's line lit and moving, every stage on the path marked as reached.
  function flowWhole() {
    var cfg = flow.cfg, steps = cfg.steps, n = steps.length, inst = null, k;
    flow.mode = 'whole'; flow.i = -1; flow.playing = false; flow.acc = 0; flow.since = flow.frozen ? null : nowMs();
    tokClear();
    cfg.show(n - 1, true);
    for (k = 0; k < n && !inst; k++) { inst = flowInst(k); }
    flowHome(inst);
    var first = steps[0], lastSt = steps[n - 1], i0 = flowInst(0), iz = flowInst(n - 1);
    var from = i0 && first.n ? i0.pathFrom(first.n) : null;
    var fromName = from === '*' ? 'any stage' : (from && i0.stageName(from));
    var toName = iz && lastSt.state ? iz.stageName(lastSt.state) : null;
    var words = n + (n === 1 ? ' step' : ' steps') + (fromName ? ', from “' + fromName + '”' : '') + (toName ? ' to “' + toName + '”' : '') + '.';
    var how = reduced() ? 'Press Next to go one step at a time.' : 'Press Play to go step by step.';
    flowCaption('The whole flow', words, 'The whole flow: ' + words + ' Press to go through it step by step.',
                'Whole flow shown, ' + n + (n === 1 ? ' step. ' : ' steps. ') + how, n, n, 'The whole flow, ' + n + ' steps');
    flowMech();
    if (inst) { flowInView(inst, steps[0], true); }  // the reader's view stays, unless the start is nowhere in it
    flowMotion();
  }
  // One step: its line strongly lit, those before it quieter, the token travelling along it.
  function flowGo(i) {
    var cfg = flow.cfg, st = cfg.steps[i], n = cfg.steps.length;
    flow.mode = 'step'; flow.i = i; flow.acc = 0; flow.since = flow.frozen ? null : nowMs();
    cfg.show(i, false);  // the page marks the steps so far and reveals where they are drawn
    var inst = flowInst(i);
    if (flow.tok && flow.inst !== inst) { tokClear(); }  // the token goes with the step into its own drawing
    flowHome(inst);
    var words = String(st.caption || '').replace(/^Step \d+\.\s*/, '');
    var count = 'Step ' + (i + 1) + ' of ' + n + (st.problem ? ', the problem' : '');
    flowCaption(count, words, count + ': ' + words + ' Press for an explanation of this step.', count + '. ' + words,
                i + 1, n, 'Step ' + (i + 1) + ' of ' + n);
    flowMech();
    flowInView(inst, st, false);
    flowMotion();
  }

  /* the moving dashes: one copy of each lit line, dashed, its dashes moving start to end at BELT_SPEED whatever its length */
  function beltsClear() {
    if (!flow) { return; }
    flow.belts.forEach(function (b) {
      if (b.anim) { b.anim.cancel(); }
      if (b.el.parentNode) { b.el.parentNode.removeChild(b.el); }
    });
    flow.belts = [];
  }
  function beltsDraw() {
    var old = flow.belts, phase = null;
    old.forEach(function (b) { if (phase === null && b.anim && b.anim.currentTime !== null && b.anim.currentTime !== undefined) { phase = b.anim.currentTime; } });
    if (reduced()) { beltsClear(); return; }  // less motion: the marked path and its arrowheads show the way; nothing moves
    var steps = flow.cfg.steps, upto = flow.mode === 'whole' ? steps.length - 1 : flow.i, lines = [];
    flow.belts = [];
    for (var k = 0; k <= upto; k++) {
      var inst = flowInst(k), p = inst ? inst.lineOf(steps[k]) : null, lay = p ? inst.motionLayer() : null;
      if (!lay) { continue; }
      var kind = steps[k].problem ? 'problem' : (flow.mode === 'step' && k < flow.i ? 'quiet' : 'now');
      var j = lines.indexOf(p), b;
      if (j >= 0) {  // a line walked twice keeps one belt, the strongest
        b = flow.belts[j];
        if (BELT_RANK[kind] > BELT_RANK[b.kind]) { b.kind = kind; b.el.setAttribute('class', 'smv-belt smv-belt-' + kind); }
        continue;
      }
      b = null;
      for (var m = 0; m < old.length && !b; m++) {  // the belt already on this line keeps moving, unbroken
        if (old[m].src === p && old[m].el.parentNode === lay.belts) { b = old.splice(m, 1)[0]; }
      }
      if (b) {
        if (b.kind !== kind) { b.kind = kind; b.el.setAttribute('class', 'smv-belt smv-belt-' + kind); }
      } else {
        var ov = el('path', { d: p.getAttribute('d'), 'class': 'smv-belt smv-belt-' + kind, fill: 'none',
                              'stroke-dasharray': BELT_DASH + ' ' + BELT_GAP, 'stroke-linecap': 'round' }, lay.belts);
        var anim = null;
        if (ov.animate) {  // steady: the same distance a second on every line, long or short
          anim = ov.animate([{ strokeDashoffset: BELT_RUN }, { strokeDashoffset: 0 }],
                            { duration: BELT_RUN / BELT_SPEED * 1000, iterations: Infinity, easing: 'linear' });
          if (phase !== null) { try { anim.currentTime = phase; } catch (err) { /* starts from its own beginning */ } }  // in step with the rest
          if (flow.frozen) { anim.pause(); }
        }
        b = { el: ov, anim: anim, kind: kind, src: p };
      }
      lines.push(p); flow.belts.push(b);
    }
    old.forEach(function (x) {  // lines no longer lit, or from a drawing that was rebuilt
      if (x.anim) { x.anim.cancel(); }
      if (x.el.parentNode) { x.el.parentNode.removeChild(x.el); }
    });
  }

  /* the token: one small blue dot with a white halo, in the current step's drawing */
  function tokClear() {
    if (!flow) { return; }
    unframe(flow.raf); flow.raf = 0;
    if (flow.tok && flow.tok.parentNode) { flow.tok.parentNode.removeChild(flow.tok); }
    flow.tok = null;
  }
  function tokEl(inst) {
    var lay = inst.motionLayer();
    if (!lay) { return null; }
    if (!flow.tok) {
      flow.tok = el('g', { 'class': 'smv-tok' });
      el('circle', { 'class': 'smv-tok-ring', r: 11 }, flow.tok);
      el('circle', { 'class': 'smv-tok-dot', r: 6 }, flow.tok);
    }
    if (flow.tok.parentNode !== lay.top) { lay.top.appendChild(flow.tok); }  // after a rebuild: into the new drawing
    return flow.tok;
  }
  function flowElapsed() { return flow.acc + (flow.since === null ? 0 : nowMs() - flow.since); }
  function lineLen(p) { try { return p.getTotalLength(); } catch (err) { return 0; } }
  // Where the next step starts, if the token goes on to it in this drawing: the start of its own line, or its stage
  // (the stage the flow finishes in, for the closing step). Null: it waits where its line ends.
  function tokNext(inst) {
    var steps = flow.cfg.steps, k = flow.i + 1, ns = steps[k], st = steps[flow.i];
    if (!ns || flowInst(k) !== inst) { return null; }
    if (ns.end) { return inst.stageAt(ns.state); }
    if (ns.n && st.n && +ns.n === +st.n) { return null; }
    var p = inst.lineOf(ns);
    return p && lineLen(p) ? p.getPointAtLength(0) : inst.stageAt(ns.state);
  }
  // Puts the token where it is now. True while it still has somewhere to go this step.
  function tokPlace() {
    if (!flow || flow.mode !== 'step') { return false; }
    var steps = flow.cfg.steps, st = steps[flow.i], prev = steps[flow.i - 1], inst = flow.inst;
    if (!inst || !document.body.contains(inst.wrap)) { tokClear(); return false; }  // no drawing, or it was taken away
    var t = tokEl(inst);
    if (!t) { return false; }
    var p = st.end ? null : inst.lineOf(st), L = p ? lineLen(p) : 0, pt = null, going = false;
    var again = prev && prev.n && st.n && +prev.n === +st.n;  // the same line as the step before: the token waits at its end
    if (!L) { pt = inst.stageAt(st.state); }
    else if (reduced() || again) { pt = p.getPointAtLength(L); }
    else {
      var e = flowElapsed(), travel = STEP_MS * TRAVEL;
      if (e < travel) { pt = p.getPointAtLength(L * e / travel); going = true; }
      else {
        var b = p.getPointAtLength(L), nx = flow.playing ? tokNext(inst) : null;
        if (nx) {
          var k = Math.min(1, (e - travel) / (STEP_MS - travel)), s = k * k * (3 - 2 * k);
          pt = { x: b.x + (nx.x - b.x) * s, y: b.y + (nx.y - b.y) * s }; going = k < 1;
        } else { pt = b; }
      }
    }
    if (!pt) { t.setAttribute('display', 'none'); return false; }
    t.removeAttribute('display');
    t.setAttribute('transform', 'translate(' + pt.x.toFixed(1) + ' ' + pt.y.toFixed(1) + ')');
    t.classList.toggle('smv-tok-rest', !!st.end && !reduced());  // where it finishes: a gentle pulse on the end stage
    t.classList.toggle('smv-held', !!flow.frozen);
    return going;
  }
  function tokRun() {
    if (!flow) { return; }
    unframe(flow.raf); flow.raf = 0;
    if (flow.mode !== 'step') { tokClear(); return; }
    if (!tokPlace() || flow.frozen || reduced()) { return; }
    var f = flow;
    f.raf = frame(function tick() {
      f.raf = 0;
      if (flow !== f || f.frozen) { return; }
      if (tokPlace()) { f.raf = frame(tick); }
    });
  }
  function flowMotion() { beltsDraw(); tokRun(); noteDraw(); }

  /* how it happens, from the page (cfg.mech(i): one step's account; cfg.overview(trigger, view): the overall one) */
  function flowMech() {
    var m = flow.mode === 'step' && flow.cfg.mech ? flow.cfg.mech(flow.i) : null;
    flow.m = m;
    fb.mrow.hidden = fb.mech.hidden = !m;
    if (!m) { flowCard(false, true); return; }
    fb.mtext.textContent = m.line;
    fb.mech.setAttribute('aria-label', m.line + '. Press for how this step happens.');
    if (flow.cardOpen) { cardFill(m); }
  }
  function cardFill(m) {
    var c = fb.card, i = flow.i;
    function add(tag, text, cls) { var e = document.createElement(tag); e.textContent = text; if (cls) { e.className = cls; } c.appendChild(e); return e; }
    c.textContent = '';
    add('p', 'Step ' + (i + 1) + ': ' + m.happens, 'smv-card-h');
    var dl = document.createElement('dl'); c.appendChild(dl);
    function row(dt, dd) { if (!dd) { return null; } var a = document.createElement('dt'), b = document.createElement('dd'); a.textContent = dt; b.textContent = dd; dl.appendChild(a); dl.appendChild(b); return b; }
    row('What lets it happen', m.lets);
    row('What should have stopped it' + (m.gap !== 'none' && m.gapw ? ' (' + m.gapw.toLowerCase() + ')' : ''), m.stop);
    if (m.q && m.a) { row(m.q, m.a); }
    if (m.mark) { row('The note on its line', m.markFull || m.mark); }
    if (m.ev && m.ev.length) {
      var dd = row('Where in the code', ' ');
      dd.textContent = '';
      m.ev.forEach(function (e, k) {
        var a = document.createElement('a'); a.href = e.h; a.textContent = e.t; a.className = 'ev';
        if (k) { var sp = document.createElement('span'); sp.textContent = ' '; dd.appendChild(sp); }
        dd.appendChild(a);
      });
    }
    if (m.src) { add('p', m.src, 'smv-card-src'); }
  }
  // The step's full account, opened in place under its line (and the issue card's own account opened too), or closed.
  function flowCard(on, quiet) {
    if (!flow) { return; }
    on = !!(on && flow.m);
    var was = !!flow.cardOpen;
    flow.cardOpen = on;
    fb.card.hidden = !on;
    fb.mech.setAttribute('aria-expanded', on ? 'true' : 'false');
    if (on) {
      cardFill(flow.m); flowPause();
      if (flow.cfg.opened) { flow.cfg.opened(); }
      fb.live.textContent = 'How step ' + (flow.i + 1) + ' happens, shown under its line.';
    } else if (was && !quiet) { fb.live.textContent = 'Closed.'; }
    if (flow.inst) { flow.inst.flowSized(); }
  }
  function flowWhy(trigger) {
    if (!flow || !flow.cfg.overview) { return; }
    flowPause();
    flow.cfg.overview(trigger || fb.why, flow.inst ? flow.inst.wrap : null);
  }
  // Overview: the whole flow and its overall account. Step by step: the first (or current) step, its account open.
  function flowView(which) {
    if (!flow) { return; }
    if (which === 'overview') {
      if (flow.mode !== 'whole') { flowShowWhole(); }
      flowWhy(fb.ov);
    } else {
      if (flow.mode === 'whole') { flowStep(1); }
      flowCard(true);
      flowShowState();
    }
  }
  // Goes to one step (from the overview's numbered chain), with its account open when asked.
  function flowTo(i, open) {
    if (!flow || i < 0 || i >= flow.cfg.steps.length) { return; }
    flow.playing = false; flowFreeze(false);
    flowGo(i); flow.chosen = true;
    if (open) { flowCard(true); }
    flowShowState(); flowSched();
    try { fb.mech.focus({ preventScroll: true }); } catch (err) { /* focus stays */ }
  }

  /* the note beside the line where the check should be: drawn while its step is shown, in clear space or not at all */
  function noteClear() {
    if (flow && flow.note && flow.note.parentNode) { flow.note.parentNode.removeChild(flow.note); }
    if (flow) { flow.note = null; }
  }
  // The marker's number: its place among the flow's steps that carry a note (N1, N2 ...), as the page's list numbers them.
  function markerNumber() {
    var k = 0;
    for (var i = 0; i <= flow.i; i++) { var s = flow.cfg.mech ? flow.cfg.mech(i) : null; if (s && s.mark) { k++; } }
    return k;
  }
  /* A note that does not fit in clear space beside its line: a small square marker numbered N1, N2 ... (square, so it is
     not taken for a path's round number) beside the line where there is room. Pressing it, or Enter or Space on it,
     opens the step's account, which holds the whole note. Not drawn where not even it fits: the step bar says it. */
  function markerDraw(inst, st, m, kind) {
    var r = inst.markerPlace(st), lay = r ? inst.motionLayer() : null, view = lay ? lay.svg.querySelector('.smv-view') : null;
    if (!view) { return; }
    var label = 'N' + markerNumber(), full = m.markFull || m.mark;
    var g = el('g', { 'class': 'smv-note smv-marker smv-note-' + kind, role: 'button', tabindex: '0', 'data-marker': label,
                      'aria-label': 'Note ' + label + ': ' + full + '. Press for how this step happens.' }, view);
    el('title', {}, g).textContent = full;
    el('rect', { x: r.x, y: r.y, width: r.w, height: r.h, rx: 3 }, g);
    var t = el('text', { x: r.x + r.w / 2, y: r.y + r.h / 2, 'text-anchor': 'middle', 'dominant-baseline': 'central', 'font-size': NOTE_FS }, g);
    t.textContent = label;
    function open(ev) { ev.stopPropagation(); if (ev.type !== 'keydown') { ev.preventDefault(); } flowCard(true); flowShowState(); }
    g.addEventListener('click', open);
    g.addEventListener('pointerdown', function (ev) { ev.stopPropagation(); });
    g.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(ev); } });
    flow.note = g;
  }
  function noteDraw() {
    if (!flow) { return; }
    noteClear();
    var m = flow.m, inst = flow.inst, st = flow.cfg.steps[flow.i];
    if (flow.mode !== 'step' || !m || !m.mark || !inst || !inst.notePlace) { return; }
    var r = inst.notePlace(st, m.mark), lay = r ? inst.motionLayer() : null, kind = m.gap === 'missing' ? 'missing' : 'weak';
    if (!r && inst.markerPlace) { markerDraw(inst, st, m, kind); return; }  // no room for its words: a numbered marker
    if (!lay) { return; }
    var g = el('g', { 'class': 'smv-note smv-note-' + kind });
    el('rect', { x: r.x, y: r.y, width: r.w, height: r.h, rx: 4 }, g);
    var t = el('text', { x: r.x + r.w / 2, y: r.y + r.h / 2, 'text-anchor': 'middle', 'dominant-baseline': 'central', 'font-size': NOTE_FS }, g);
    t.textContent = m.mark;
    lay.top.insertBefore(g, lay.top.firstChild);  // under the token
    flow.note = g;
  }
  // A drawing was rebuilt (turned, labels, focus, full screen): its movement is made again in the new drawing.
  function flowRedrawn() { if (flow) { flowMotion(); } }
  // Holds every movement still, or sets it going again from where it stopped.
  function flowFreeze(on) {
    if (!flow || !!flow.frozen === on) { return; }
    if (on) { flow.acc = flowElapsed(); flow.since = null; } else { flow.since = nowMs(); }
    flow.frozen = on;
    flow.belts.forEach(function (b) { if (b.anim) { if (on) { b.anim.pause(); } else { b.anim.play(); } } });
    if (flow.tok) { flow.tok.classList.toggle('smv-held', on); }
    if (on) { unframe(flow.raf); flow.raf = 0; } else { tokRun(); }
  }

  function flowShowState() {
    if (!flow) { return; }
    var whole = flow.mode === 'whole', red = reduced();
    var focus = document.activeElement;
    fb.hold.hidden = !whole || red;  // the whole flow's own pause; going step by step, Play and Pause do it
    fb.hold.setAttribute('aria-pressed', flow.frozen ? 'true' : 'false');
    fb.whole.hidden = whole;
    var how = !!flow.cfg.mech;  // how it happens: only for a flow that has an account
    fb.why.hidden = !flow.cfg.overview; fb.view.hidden = fb.ov.hidden = fb.sbs.hidden = !how;
    fb.ov.setAttribute('aria-pressed', whole ? 'true' : 'false'); fb.sbs.setAttribute('aria-pressed', whole ? 'false' : 'true');
    fb.cap.setAttribute('data-tip', whole ? 'Go through it step by step' : 'Explain this step');
    flowBar.classList.toggle('playing', flow.playing);
    flowBar.classList.toggle('smv-flow-whole', whole);
    if (focus && focus.hidden && flowBar.contains(focus)) {  // a control that went away keeps no focus: the next one has it
      var to = !fb.whole.hidden ? fb.whole : (!fb.hold.hidden ? fb.hold : fb.stop);
      try { to.focus({ preventScroll: true }); } catch (err) { to.focus(); }
    }
    transportShow();
    if (flow.inst) { flow.inst.flowSized(); }
  }
  function flowSched() {
    if (!flow) { return; }
    clearTimeout(flow.timer);
    flow.timer = flow.mode === 'step' && flow.playing && !flow.frozen ? setTimeout(flowTick, Math.max(0, STEP_MS - flowElapsed())) : null;
  }
  function flowTick() {
    if (!flow || !flow.playing) { return; }
    var last = flow.cfg.steps.length - 1;
    if (flow.i < last) { flowGo(flow.i + 1); }
    if (flow.i >= last) { flow.playing = false; }  // the flow ends on its last step
    flowShowState(); flowSched();
  }
  function flowPause() {
    if (!flow) { return; }
    flow.playing = false; flowFreeze(true); flowSched(); flowShowState();
  }
  function flowToggle() {
    if (!flow) { return; }
    if (flow.mode === 'step' && flow.playing) { flowPause(); return; }
    flowFreeze(false);
    if (flow.mode === 'whole' || flow.i >= flow.cfg.steps.length - 1) { flowGo(0); }
    else if (flow.chosen) {  // a step the reader went to: from the end of its line, the token goes on through the stage
      flow.acc = Math.min(flowElapsed(), STEP_MS * TRAVEL); flow.since = nowMs();
    }
    flow.chosen = false;
    flow.playing = !reduced();  // less motion: step by step, only as the reader asks
    if (flow.playing) { tokRun(); }  // on from here: the token now goes through the stage into the next step
    flowShowState(); flowSched();
  }
  function flowStep(d) {
    if (!flow) { return; }
    var i = flow.mode === 'whole' ? (d > 0 ? 0 : -1) : Math.max(0, Math.min(flow.cfg.steps.length - 1, flow.i + d));
    if (i < 0) { return; }  // Back in the whole flow: nothing to go back to, and its pause stays as it is
    flow.playing = false; flowFreeze(false);
    if (flow.mode === 'whole' || i !== flow.i) { flowGo(i); }  // from the whole flow, Next goes to its first step
    flow.chosen = true;
    flowShowState(); flowSched();
  }
  /* Back, Play and Forward live in each drawing's own toolbar. Pressed, each starts the flow of its drawing when none is
     running there (the page offers it through the flowFor hook), then does its work: Play plays or pauses, Back and
     Forward go one step. The bar of the flow itself keeps the step's words, its progress, hold, whole flow and stop. */
  var starting = null;  // the drawing whose toolbar is starting a flow right now
  function flowOwns(inst) { return !!flow && (flow.owner ? inst.host === flow.owner : flow.inst === inst); }
  // Does the flow now running belong to the drawing in `host`? A flow started from a toolbar has that toolbar's host as its
  // owner; one started from a card's "How it happens" button has none, and belongs to the drawing it is playing in.
  function flowIsOf(host) {
    if (!flow) { return false; }
    if (!host) { return true; }
    if (flow.owner) { return flow.owner === host; }
    for (var i = 0; i < instances.length; i++) { if (instances[i].host === host) { return instances[i] === flow.inst; } }
    return false;
  }
  function transportStart(host, trigger) {  // true when a flow of this drawing is running
    if (flowIsOf(host)) { return true; }
    var f = hook('flowFor'), go = f && host ? f(host) : null;
    if (!go) { return false; }  // this drawing has no flow, and another drawing's must not be driven from here
    starting = host;
    try { go(trigger); } finally { starting = null; }
    return !!flow;
  }
  function transportPlay(host, trigger) { if (transportStart(host, trigger)) { flowToggle(); } }
  function transportStep(host, trigger, d) { if (transportStart(host, trigger)) { flowStep(d); } }
  // What a toolbar's three controls say now: for the drawing that owns the running flow, its state; for the others, idle.
  function transportFor(inst) {
    var idle = { play: { label: 'Play', words: 'Play the flow, step by step, in this drawing', icon: 'play', hidden: false }, back: false, fwd: false };
    if (!flow || (inst !== undefined && !flowOwns(inst))) { return idle; }
    var whole = flow.mode === 'whole', red = reduced(), last = flow.i >= flow.cfg.steps.length - 1, play;
    if (whole && red) { play = ['Step by step', 'Step by step: go through the flow one step at a time', 'play']; }
    else if (whole) { play = ['Play', 'Play: go through the flow step by step', 'play']; }
    else if (flow.playing) { play = ['Pause', 'Pause the flow', 'pause']; }
    else if (last) { play = ['Play again', 'Play again from the first step', 'play']; }
    else { play = ['Play', 'Play the flow from here', 'play']; }
    return { play: { label: play[0], words: play[1], icon: play[2], hidden: red && !whole },  // less motion: nothing plays by itself
             back: whole || flow.i <= 0, fwd: !whole && last };  // true: nothing to go to
  }
  function transportShow() { instances.forEach(function (i) { if (i.transport) { i.transport(transportFor(i)); } }); }
  function flowShowWhole() {
    if (!flow) { return; }
    flowFreeze(false); flowWhole(); flowShowState(); flowSched();
  }
  function flowHold() {  // the whole flow's pause: everything still, or moving again
    if (!flow || flow.mode !== 'whole') { return; }
    flowFreeze(!flow.frozen); flowShowState();
  }
  function startFlow(cfg) {
    stopFlow();
    if (!cfg || !cfg.steps || !cfg.steps.length) { return; }
    makeFlowBar();
    installGlobals();
    flow = { cfg: cfg, i: -1, mode: 'whole', playing: false, frozen: false, timer: null, inst: null, trigger: cfg.trigger || null, owner: starting,
             belts: [], tok: null, raf: 0, acc: 0, since: null, chosen: false, m: null, cardOpen: false, note: null };
    flowBar.setAttribute('aria-label', 'Steps of ' + (cfg.title || 'the flow'));
    flowWhole();  // it opens on the whole flow moving; Play goes step by step
    flowShowState(); flowSched();
    var home = flow.owner ? instanceFor(flow.owner) : null, to = home && home.focusPlay() ? null : (fb.whole.hidden ? fb.hold : fb.whole);
    if (to) { try { to.focus({ preventScroll: true }); } catch (err) { to.focus(); } }
  }
  function stopFlow() {
    if (!flow) { return; }
    var f = flow, hadFocus = flowBar.contains(document.activeElement);
    clearTimeout(f.timer); beltsClear(); tokClear(); noteClear();
    fb.mrow.hidden = true; fb.card.hidden = true; fb.mech.setAttribute('aria-expanded', 'false');
    flow = null;
    transportShow();
    if (f.inst) { f.inst.dropFlowBar(); }
    if (flowBar.parentNode) { flowBar.parentNode.removeChild(flowBar); }
    if (f.cfg.clear) { f.cfg.clear(); }
    if (hadFocus && f.trigger && document.body.contains(f.trigger)) { try { f.trigger.focus(); } catch (err) { /* focus stays on the page */ } }
  }
  function flowKeys(e) {
    if (!flow || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) { return; }
    var t = e.target || {}, tag = t.tagName || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t.isContentEditable) { return; }
    var inPort = t.classList && t.classList.contains('smv-port');  // there the arrow keys move the drawing
    var pressable = tag === 'BUTTON' || tag === 'A' || tag === 'SUMMARY' || (t.getAttribute && t.getAttribute('role') === 'button');
    if (e.key === ' ' || e.key === 'Spacebar') {  // space on a button presses it
      if (pressable) { return; }
      if (flow.mode === 'whole' && !reduced()) { flowHold(); } else { flowToggle(); }  // the whole flow: space pauses the conveyor
    }
    else if (e.key === 'ArrowRight' && !inPort) { flowStep(1); }
    else if (e.key === 'ArrowLeft' && !inPort) { flowStep(-1); }
    else if (e.key === 'Escape' && flow.cardOpen) { flowCard(false); try { fb.mech.focus({ preventScroll: true }); } catch (err) { fb.mech.focus(); } }
    else if (e.key === 'Escape') { stopFlow(); }
    else { return; }
    e.preventDefault();
  }

  // One handler each for the whole page, however many drawings it holds.
  function installGlobals() {
    if (globalsOn) { return; }
    globalsOn = true;
    installTips();
    document.addEventListener('fullscreenchange', function () { tipHide(); instances.forEach(function (i) { i.fullChanged(); }); });
    window.addEventListener('beforeprint', function () { instances.forEach(function (i) { i.forPrint(true); }); });
    window.addEventListener('afterprint', function () { instances.forEach(function (i) { i.forPrint(false); }); });
    document.addEventListener('keydown', flowKeys);
    document.addEventListener('pointerdown', function (e) { instances.forEach(function (i) { i.outside(e.target); }); });
    [phoneMq, labelsMq].forEach(function (m) {  // labels shown or a phone layout: the toolbar fits itself again
      if (!m) { return; }
      var fn = function () { instances.forEach(function (i) { i.prefsChanged(); }); };
      if (m.addEventListener) { m.addEventListener('change', fn); } else if (m.addListener) { m.addListener(fn); }
    });
    if (!window.ResizeObserver) {  // no observer: one throttled handler, which skips drawings whose size did not change
      var queued = false;
      window.addEventListener('resize', function () {
        if (queued) { return; }
        queued = true;
        requestAnimationFrame(function () { queued = false; instances.forEach(function (i) { i.resized(); }); });
      });
    }
  }

  function make(h) {
    if (!h || h.classList.contains('smv-ready') || h.classList.contains('smv-failed')) { return; }
    try { new Viewer(h); }
    catch (err) {  // keep the plain fallback; never take the rest of the page down
      h.classList.add('smv-failed');
      if (window.console && console.error) { console.error('statemap viewer:', err); }
    }
  }

  function start(root) {
    var hosts = (root || document).querySelectorAll('.smv-host:not(.smv-ready):not(.smv-failed)');
    if (!('IntersectionObserver' in window)) { hosts.forEach(make); return; }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) { io.unobserve(en.target); make(en.target); } });
    }, { rootMargin: '400px' });
    hosts.forEach(function (h) { io.observe(h); });
  }
  window.SMV = { start: start, ensure: make,
                 exitFull: function () { instances.forEach(function (i) { i.exitFull(); }); },
                 fullHost: function () { for (var i = 0; i < instances.length; i++) { if (instances[i].isFull()) { return instances[i].wrap; } } return null; },
                 flow: startFlow, stopFlow: stopFlow, transport: { play: transportPlay, step: transportStep, state: transportFor }, pauseFlow: flowPause, flowActive: function () { return !!flow; }, flowTo: flowTo,
                 notePlace: notePlace, NOTE: { fs: NOTE_FS, pad: NOTE_PAD, h: NOTE_H, max: NOTE_MAX, markerW: MARKER_W },
                 // the frame of a finding's words round its drawing (pure: the tests and the geometry check run it without a page)
                 frameSolve: frameSolve, frameArrange: frArrange, frameRoute: frRouteFor, frameTarget: frTarget, frameMarks: frMarks, frameLines: frLines,
                 frameCompare: frCompare,
                 FR: { body: FR_BODY, cap: FR_CAP, lod: FR_LOD, lead: LEAD_CLEAR, minFs: FR_MIN_FS, minPx: FR_MIN_PX, keep: FR_KEEP, hard: FR_HARD, floorPx: FR_FLOOR_PX, foldPx: FR_FOLD_PX },
                 layout: layout, draw: draw, rowGeom: rowGeom, panInto: panInto, panWith: panWith, KEEP: KEEP,
                 fitScale: fitScale, openingDir: openingDir, toolbarMode: toolbarMode, modeScales: modeScales, toolbarAria: toolbarAria, spillFor: spillFor, BAR_BW: BAR_BW, BAR_TH: BAR_TH, openHeight: openHeight, PANEL_FLOOR: PANEL_FLOOR, CHROME_ROOM: CHROME_ROOM, TIP_MS: TIP_MS,
                 // a stand-in drawing (for the tests): anything with the methods a flow asks of a drawing
                 adopt: function (inst) { if (instances.indexOf(inst) < 0) { instances.push(inst); } } };
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', function () { start(); }); } else { start(); }
})();
