/* statemap state machine viewer.
   A layered drawing made for state machines: stages flow from the start, each path has its own lane, every label
   sits in clear space on its line, and nothing is drawn over a box. Controls for small and large machines:
   fit, zoom, pan, 1:1, direction, full or number-only labels, find a stage, focus on a stage, full screen, minimap,
   download. No outside code; the page reads without it (each drawing keeps a plain fallback underneath).
   Colour means something or it is grey: problems red to amber, the path being followed blue, everything else neutral. */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var C = {
    box: '#FFFFFF', boxLine: '#80868B', text: '#202124', line: '#5F6368', quiet: '#C4C7CC', quietText: '#80868B',
    focus: '#1A56DB', start: '#202124', soft: '#F1F3F4', endLine: '#5F6368', errFill: '#FCE8E6', errLine: '#B3261E',
    errText: '#5C0F0A', ground: '#FAFAF9',
    sev: { critical: '#B3261E', high: '#C2410C', medium: '#9A5B00', low: '#5F6368', info: '#6E7378' }
  };
  var SEV_RANK = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };
  var BOX_MAX = 168, LABEL_MAX = 176, PAD_X = 12, PAD_Y = 8, LINE_H = 17, LABEL_LINE_H = 15;
  var FS = 13, LFS = 12, BADGE = 18;
  var measureCtx = null, FONT = 'system-ui, sans-serif';

  /* ---------- text ---------- */
  function measure(text, size, weight) {
    if (!measureCtx) { measureCtx = document.createElement('canvas').getContext('2d'); }
    measureCtx.font = (weight || 400) + ' ' + size + 'px ' + FONT;
    return measureCtx.measureText(text).width;
  }
  function wrap(text, max, size, weight) {
    var words = String(text).split(/\s+/).filter(Boolean), lines = [], cur = '';
    words.forEach(function (w) {
      var t = cur ? cur + ' ' + w : w;
      if (measure(t, size, weight) <= max || !cur) { cur = t; } else { lines.push(cur); cur = w; }
    });
    if (cur) { lines.push(cur); }
    return lines.map(function (l) {  // a single word longer than the line is broken, never cut off
      if (measure(l, size, weight) <= max) { return [l]; }
      var out = [], part = '';
      for (var i = 0; i < l.length; i++) {
        if (measure(part + l[i], size, weight) > max && part) { out.push(part); part = ''; }
        part += l[i];
      }
      out.push(part); return out;
    }).reduce(function (a, b) { return a.concat(b); }, []);
  }
  function widest(lines, size, weight) {
    return lines.reduce(function (m, l) { return Math.max(m, measure(l, size, weight)); }, 0);
  }

  /* ---------- layout ---------- */
  // Ids come from the code under review, so tables keyed by them must not inherit anything ("constructor", "__proto__").
  function dict() { return Object.create(null); }
  // Items are boxes and points along long paths. Ranks run along the main axis (u); order within a rank across it (v).
  function layout(g, opts) {
    var LR = opts.dir !== 'TB', numbersOnly = opts.labels === 'numbers';
    var items = dict(), order = [];
    function add(it) { items[it.id] = it; order.push(it); return it; }
    var startIds = g.start.filter(function (s) { return g.states.some(function (x) { return x.id === s; }); });
    if (startIds.length) { add({ id: '\u0000start', kind: 'startdot', w: 14, h: 14 }); }
    g.states.forEach(function (s) {
      var lines = wrap(s.name, BOX_MAX - 2 * PAD_X, FS, 500);
      var tag = s.sev ? ('▲ ' + s.sev.toUpperCase()) : '';
      var w = Math.max(64, Math.ceil(Math.max(widest(lines, FS, 500), tag ? measure(tag, 10.5, 700) : 0)) + 2 * PAD_X);
      var h = lines.length * LINE_H + 2 * PAD_Y + (tag ? 15 : 0);
      add({ id: s.id, kind: s.kind || 'normal', sev: s.sev, name: s.name, lines: lines, tag: tag, w: w, h: h, rings: [] });
    });
    if (!order.length) { return { boxes: [], edges: [], w: 32, h: 32, crossings: 0 }; }
    var edges = [];
    // One label per line, a row per path on it: badge, wording, and the problem tag where there is one.
    function labelFor(list) {
      var rows = [], w = 0, h = 4;
      if (numbersOnly) {  // badges side by side, wrapping onto a new row past the label width
        var x = 4, rowH = BADGE + 4, line = 0;
        list.forEach(function (e) {
          var bw = e.n > 9 ? 24 : BADGE;
          if (x + bw + 4 > LABEL_MAX && x > 4) { line++; x = 4; }
          rows.push({ e: e, text: [], tag: '', bw: bw, x: x, y: 4 + line * rowH, h: BADGE });
          x += bw + 4; w = Math.max(w, x);
        });
        return { rows: rows, w: Math.ceil(w), h: 4 + (line + 1) * rowH, inline: true };
      }
      list.forEach(function (e) {
        var text = wrap(e.label || '', LABEL_MAX - BADGE - 14, LFS, 400);
        var tag = e.sev ? ('▲ ' + e.sev.toUpperCase()) : '';
        var bw = e.n > 9 ? 24 : BADGE;
        var tw = Math.max(widest(text, LFS, 400), tag ? measure(tag, 10, 700) : 0);
        var rh = Math.max(BADGE, text.length * LABEL_LINE_H + (tag ? 13 : 0) + 1);
        rows.push({ e: e, text: text, tag: tag, bw: bw, x: 4, y: h, h: rh });
        w = Math.max(w, bw + (tw ? tw + 14 : 6) + 6); h += rh + 6;
      });
      return { rows: rows, w: Math.ceil(w), h: h - 2 };
    }
    function worst(list) {
      return list.reduce(function (m, e) { return e.sev && (!m || SEV_RANK[e.sev] < SEV_RANK[m]) ? e.sev : m; }, null);
    }
    var groups = dict(), gorder = [];
    g.edges.forEach(function (e) {  // paths between the same two stages share one line
      if (!items[e.f] || !items[e.t]) { return; }
      var k = e.f + '\u0001' + e.t;
      if (!groups[k]) { groups[k] = []; gorder.push(k); }
      groups[k].push(e);
    });
    gorder.forEach(function (k) {
      var list = groups[k], e0 = list[0];
      var e = { n: e0.n, ns: list.map(function (x) { return x.n; }), list: list, sev: worst(list),
                inferred: list.every(function (x) { return x.inferred; }) };
      var lab = labelFor(list);
      if (e0.f === e0.t) { items[e0.f].rings.push({ e: e, lab: lab }); return; }
      edges.push({ e: e, lab: lab, f: e0.f, t: e0.t });
    });
    startIds.forEach(function (s, i) { edges.push({ e: { n: 0, start: true }, lab: null, f: '\u0000start', t: s }); });
    // Room above a box for a path that rings back to the same stage.
    // The label also takes room along the flow (it is centred on the box), so its rank is as thick as the label.
    order.forEach(function (it) {
      it.ringH = 0; it.ringU = 0;
      (it.rings || []).forEach(function (l) {
        it.ringH = Math.max(it.ringH, (LR ? l.lab.h : l.lab.w) + 22);
        it.ringU = Math.max(it.ringU, LR ? l.lab.w : l.lab.h);
      });
    });

    // 1. Break cycles: depth-first from the start; a path back to a stage on the current route is drawn reversed.
    var outs = dict(); order.forEach(function (it) { outs[it.id] = []; });
    edges.forEach(function (ed) { outs[ed.f].push(ed); });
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
    order.forEach(function (it) { if (it.kind === 'startdot') { dfs(it.id); } });
    startIds.forEach(function (s) { if (!state[s]) { dfs(s); } });
    order.forEach(function (it) { if (!state[it.id]) { dfs(it.id); } });

    // 2. Layers: longest path from the sources, so every path runs forward one layer or more.
    var layer = dict(), indeg = dict();
    order.forEach(function (it) { indeg[it.id] = 0; });
    edges.forEach(function (ed) { indeg[ed.rev ? ed.f : ed.t]++; });
    var queue = order.filter(function (it) { return !indeg[it.id]; }).map(function (it) { return it.id; });
    queue.forEach(function (id) { layer[id] = 0; });
    var fwd = dict(); order.forEach(function (it) { fwd[it.id] = []; });
    edges.forEach(function (ed) { fwd[ed.rev ? ed.t : ed.f].push(ed.rev ? ed.f : ed.t); });
    while (queue.length) {
      var id = queue.shift();
      fwd[id].forEach(function (nx) {
        layer[nx] = Math.max(layer[nx] || 0, layer[id] + 1);
        if (--indeg[nx] === 0) { queue.push(nx); }
      });
    }
    // Pull a stage with no way in next to the stage it leads to, rather than leaving it far back at the start.
    order.forEach(function (it) {
      var ins = edges.filter(function (ed) { return (ed.rev ? ed.f : ed.t) === it.id; });
      var outsF = fwd[it.id];
      if (!ins.length && outsF.length && it.kind !== 'startdot') {
        layer[it.id] = Math.max(0, Math.min.apply(null, outsF.map(function (x) { return layer[x]; })) - 1);
      }
    });

    // 3. Ranks: stages on even ranks, labels on the odd rank after their path leaves, so a label never meets a box.
    var ranks = [];
    function put(it, r) { it.rank = r; (ranks[r] = ranks[r] || []).push(it); }
    order.forEach(function (it) { put(it, 2 * layer[it.id]); });
    var chains = [];
    edges.forEach(function (ed) {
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
    var best = total(), bestOrder = ranks.map(function (rk) { return rk.slice(); });
    for (var it = 0; it < 16 && best > 0; it++) {
      sweep(it % 2 === 0);
      var c = total();
      if (c < best) { best = c; bestOrder = ranks.map(function (rk) { return rk.slice(); }); }
    }
    ranks = bestOrder; setPos();
    var improved = true, guard = 0;
    while (improved && guard++ < 20 && best > 0) {
      improved = false;
      for (var r = 0; r < ranks.length; r++) {
        for (var i = 0; i + 1 < ranks[r].length; i++) {
          var a = ranks[r][i], b = ranks[r][i + 1];
          var before = (r > 0 ? crossings(r - 1) : 0) + crossings(r);
          ranks[r][i] = b; ranks[r][i + 1] = a; a.pos = i + 1; b.pos = i;
          var after = (r > 0 ? crossings(r - 1) : 0) + crossings(r);
          if (after < before) { improved = true; best -= before - after; }
          else { ranks[r][i] = a; ranks[r][i + 1] = b; a.pos = i; b.pos = i + 1; }
        }
      }
    }

    // Boxes with many lines grow along their sides, so every line gets its own place to meet the box.
    order.forEach(function (itm) {
      if (itm.kind === 'dummy' || itm.kind === 'label' || itm.kind === 'startdot') { return; }
      var nOut = 0, nIn = 0;
      chains.forEach(function (ch) { if (ch[0] === itm) { nOut++; } if (ch[ch.length - 1] === itm) { nIn++; } });
      var need = 12 * Math.max(nOut, nIn) + 12;
      if (LR) { itm.h = Math.max(itm.h, need); } else { itm.w = Math.max(itm.w, need); }
    });
    // 5. Across positions: each item moves towards its neighbours (median), without breaking order or spacing.
    // A path back into the same stage rings beside the flow: above the box left to right, to its right top to bottom.
    function su(it) { return LR ? it.w : it.h; }
    function sv(it) { return (LR ? it.h : it.w) + (it.ringH || 0); }
    function gapBetween(a, b) {
      var real = function (x) { return x.kind !== 'dummy' && x.kind !== 'label'; };
      if (real(a) && real(b)) { return 28; }
      if (a.kind === 'dummy' && b.kind === 'dummy') { return 12; }
      return 18;
    }
    ranks.forEach(function (rk) {
      var v = 0;
      rk.forEach(function (it, i) { if (i) { v += sv(rk[i - 1]) / 2 + gapBetween(rk[i - 1], it) + sv(it) / 2; } it.v = v; });
    });
    function place(rk, want, weight) {  // least-squares fit to `want`, keeping order and minimum gaps (pool adjacent violators)
      var off = [0];
      for (var i = 1; i < rk.length; i++) { off[i] = off[i - 1] + sv(rk[i - 1]) / 2 + gapBetween(rk[i - 1], rk[i]) + sv(rk[i]) / 2; }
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
          var ns = pass < 10 ? ((pass % 2 ? down : up)[key(itm)] || []) : ((up[key(itm)] || []).concat(down[key(itm)] || []));
          if (!ns.length) { ns = (up[key(itm)] || []).concat(down[key(itm)] || []); }
          want.push(ns.length ? median(ns.map(function (o) { return o.v; })) : itm.v);
          weight.push(itm.kind === 'dummy' || itm.kind === 'label' ? 2 : 1);  // long paths pull straighter
        });
        place(rk, want, weight);
      });
    }

    // 6. Ports: where each path leaves and meets a box, spread along its side in the order of the other end.
    function boxV(it) { return it.v + (LR ? 1 : -1) * (it.ringH || 0) / 2; }  // centre of the drawn box, beside its ring
    var segsByGap = [];
    chains.forEach(function (ch) {
      for (var i = 0; i + 1 < ch.length; i++) {
        var s = { a: ch[i], b: ch[i + 1], ed: ch[0] === ch[0] && ch[i].ed || ch[i + 1].ed || null, chain: ch, i: i };
        (segsByGap[ch[i].rank] = segsByGap[ch[i].rank] || []).push(s);
      }
    });
    order.forEach(function (itm) {
      if (itm.kind === 'dummy' || itm.kind === 'label') { return; }
      var outS = [], inS = [];
      segsByGap.forEach(function (list) {
        (list || []).forEach(function (s) { if (s.a === itm) { outS.push(s); } if (s.b === itm) { inS.push(s); } });
      });
      var span = (LR ? itm.h : itm.w) - 12;
      outS.sort(function (x, y) { return x.b.v - y.b.v; });
      inS.sort(function (x, y) { return x.a.v - y.a.v; });
      outS.forEach(function (s, k) { s.va = boxV(itm) + (outS.length > 1 ? -span / 2 + span * (k + 0.5) / outS.length : 0); });
      inS.forEach(function (s, k) { s.vb = boxV(itm) + (inS.length > 1 ? -span / 2 + span * (k + 0.5) / inS.length : 0); });
    });
    segsByGap.forEach(function (list) {
      (list || []).forEach(function (s) {
        if (s.va === undefined) { s.va = s.a.v; }
        if (s.vb === undefined) { s.vb = s.b.v; }
      });
    });

    // 7. Lanes: a path that changes level turns in the gap between ranks, each on its own lane, ordered so lanes do not cross.
    var TRACK = 10, gapSize = [];
    segsByGap.forEach(function (list, r) {
      var bends = (list || []).filter(function (s) { return Math.abs(s.va - s.vb) > 1; });
      var downs = bends.filter(function (s) { return s.vb > s.va; }).sort(function (x, y) { return x.va - y.va || x.vb - y.vb; });
      var ups = bends.filter(function (s) { return s.vb < s.va; }).sort(function (x, y) { return y.va - x.va || y.vb - x.vb; });
      var n = downs.length + ups.length;
      // In each set the path that starts nearest the turn's far end takes the farthest lane, so its first leg never
      // crosses another's turn. Up-going lanes sit on the near half, down-going on the far half.
      ups.forEach(function (s, k) { s.track = ups.length - 1 - k; });
      downs.forEach(function (s, k) { s.track = ups.length + downs.length - 1 - k; });
      gapSize[r] = Math.max(r % 2 ? 26 : 30, 24 + TRACK * n);
      bends.forEach(function (s) { s.nTracks = n; });
    });
    var uPos = [], u = 0;
    for (var r3 = 0; r3 < ranks.length; r3++) {
      var thick = ranks[r3].reduce(function (m, itm) { return Math.max(m, su(itm), itm.ringU || 0); }, 0);
      uPos[r3] = { start: u, size: thick };
      u += thick + (gapSize[r3] || 30);
    }
    var minV = Infinity, maxV = -Infinity;
    order.concat.apply(order, ranks).forEach(function (itm) {
      minV = Math.min(minV, itm.v - sv(itm) / 2); maxV = Math.max(maxV, itm.v + sv(itm) / 2);
    });
    ranks.forEach(function (rk) { rk.forEach(function (itm) { minV = Math.min(minV, itm.v - sv(itm) / 2); maxV = Math.max(maxV, itm.v + sv(itm) / 2); }); });
    var M = 16;
    function P(uu, vv) { return LR ? [uu + M, vv - minV + M] : [vv - minV + M, uu + M]; }
    ranks.forEach(function (rk, r) {
      rk.forEach(function (itm) { itm.u = uPos[r].start + uPos[r].size / 2; });
    });
    // Points of each path, along u then v.
    chains.forEach(function (ch) {
      var pts = [];
      for (var i = 0; i + 1 < ch.length; i++) {
        var a = ch[i], b = ch[i + 1];
        var s = segsByGap[a.rank].filter(function (x) { return x.a === a && x.b === b; })[0];
        var ua = a.kind === 'dummy' ? a.u : a.u + su(a) / 2, ub = b.kind === 'dummy' ? b.u : b.u - su(b) / 2;
        if (a.kind === 'label') { ua = a.u + su(a) / 2; }
        if (b.kind === 'label') { ub = b.u - su(b) / 2; }
        if (!pts.length) { pts.push(P(ua, s.va)); }
        if (Math.abs(s.va - s.vb) > 1) {
          var g0 = uPos[a.rank].start + uPos[a.rank].size, gs = gapSize[a.rank];
          var lane = g0 + (gs - TRACK * (s.nTracks - 1)) / 2 + TRACK * s.track;
          pts.push(P(lane, s.va)); pts.push(P(lane, s.vb));
        }
        pts.push(P(ub, s.vb));
        if (b.kind === 'label') { pts.push(P(b.u + su(b) / 2, s.vb)); }
      }
      var ed = ch[0].ed || ch[ch.length - 1].ed || ch.filter(function (x) { return x.ed; }).map(function (x) { return x.ed; })[0];
      var owner = edges.filter(function (e) { return e.chain === ch; })[0];
      if (owner.rev) { pts.reverse(); }
      owner.pts = pts;
      var lbl = ch.filter(function (x) { return x.kind === 'label'; })[0];
      if (lbl) { var c = P(lbl.u, lbl.v); owner.labelAt = { x: c[0], y: c[1] }; }
    });
    var boxes = order.map(function (itm) {
      var c = P(itm.u, boxV(itm)), bx = c[0] - itm.w / 2, by = c[1] - itm.h / 2;
      (itm.rings || []).forEach(function (lp) {  // where the label of a path back into this stage sits
        lp.at = LR ? { x: c[0], y: by - 16 - lp.lab.h / 2 - 2 } : { x: bx + itm.w + 16 + 2 + lp.lab.w / 2, y: c[1] };
      });
      return { it: itm, x: bx, y: by, cx: c[0], cy: c[1] };
    });
    var size = P(u - (gapSize[ranks.length - 1] || 30), maxV);
    var W = LR ? size[0] + M : (maxV - minV) + 2 * M, H = LR ? (maxV - minV) + 2 * M : size[1] + M;
    return { boxes: boxes, edges: edges, w: Math.ceil(W), h: Math.ceil(H), crossings: best };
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
  function text(parent, x, y, s, attrs) {
    var t = el('text', Object.assign({ x: x.toFixed(1), y: y.toFixed(1) }, attrs || {}), parent);
    t.textContent = s; return t;
  }

  function draw(g, lay, opts) {
    var uid = opts.uid;
    var onPath = opts.path ? new Set(opts.path) : null;
    var svg = el('svg', { 'class': 'sm smv-svg', viewBox: '0 0 ' + lay.w + ' ' + lay.h, width: lay.w, height: lay.h,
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
    var lineLayer = el('g', {}, view), labelLayer = el('g', {}, view), boxLayer = el('g', {}, view);
    function edgeStyle(e) {
      var sev = e.sev, colour = sev ? C.sev[sev] : C.line, width = sev && SEV_RANK[sev] <= 2 ? 2.25 : 1.5, txt = C.text;
      if (onPath) {
        if ((e.ns || [e.n]).some(function (n) { return onPath.has(n); })) { width += 0.75; if (!sev || SEV_RANK[sev] > 2) { colour = C.focus; } }
        else { colour = C.quiet; txt = C.quietText; width = 1.25; }
      }
      return { colour: colour, width: width, txt: txt };
    }
    lay.edges.forEach(function (ed) {
      if (ed.e.start) {
        el('path', { d: roundedPath(ed.pts, 6), fill: 'none', stroke: C.start, 'stroke-width': 1.5, 'marker-end': arrow(C.start) }, lineLayer);
        return;
      }
      var st = edgeStyle(ed.e);
      var grp = edgeGroup(ed.e, lineLayer);
      el('path', { d: roundedPath(ed.pts, 7), fill: 'none', stroke: 'transparent', 'stroke-width': 12, 'class': 'hit' }, grp);
      el('path', { d: roundedPath(ed.pts, 7), fill: 'none', stroke: st.colour, 'stroke-width': st.width,
                   'stroke-dasharray': ed.e.inferred ? '5 4' : null, 'marker-end': arrow(st.colour), 'stroke-linejoin': 'round' }, grp);
      if (ed.labelAt) { drawLabel(labelLayer, ed, ed.labelAt.x, ed.labelAt.y, st, grp); }
    });
    function edgeGroup(e, layer) {  // one line, possibly for several paths: each path is still its own button in the label
      var words = e.list.map(function (x) { return x.n + '. ' + (x.sentence || x.label || ''); }).join('\n');
      var grp = el('g', { 'class': 'edge', 'data-n': e.n, 'data-ns': e.ns.join(' '), 'aria-hidden': 'true' }, layer);
      el('title', {}, grp).textContent = words;
      return grp;
    }
    function drawLabel(layer, ed, cx, cy, st, grp) {
      var lab = ed.lab, x0 = cx - lab.w / 2, y0 = cy - lab.h / 2;
      var gl = el('g', { 'class': 'smv-label', 'data-ns': ed.e.ns.join(' ') }, layer);
      var border = st.colour === C.quiet ? '#E3E5E8' : (ed.e.sev && SEV_RANK[ed.e.sev] <= 2 ? C.sev[ed.e.sev] : '#DADCE0');
      el('rect', { x: x0, y: y0, width: lab.w, height: lab.h, rx: 6, fill: '#FFFFFF', stroke: border, 'stroke-width': ed.e.sev ? 1.25 : 1 }, gl);
      lab.rows.forEach(function (row) {
        var e = row.e, rs = edgeStyle(e);
        var rg = el('g', { 'class': 'edge-row', 'data-n': e.n, tabindex: 0, role: 'button',
                           'aria-label': 'Path ' + e.n + ': ' + (e.sentence || e.label || '') + (e.sev ? '. Open problem: ' + e.sev : '') }, gl);
        el('title', {}, rg).textContent = e.n + '. ' + (e.sentence || e.label || '');
        var bx = x0 + row.x, by = y0 + row.y;
        el('rect', { x: bx, y: by, width: row.bw, height: BADGE, rx: 4, fill: rs.colour }, rg);
        text(rg, bx + row.bw / 2, by + BADGE / 2 + 4, String(e.n), { 'text-anchor': 'middle', 'font-size': 11.5, 'font-weight': 700, fill: '#FFFFFF' });
        row.text.forEach(function (line, i) {
          text(rg, bx + row.bw + 7, by + 12.5 + i * LABEL_LINE_H, line, { 'font-size': LFS, fill: rs.txt });
        });
        if (row.tag) {
          text(rg, bx + row.bw + 7, by + 12.5 + row.text.length * LABEL_LINE_H, row.tag,
               { 'font-size': 10, 'font-weight': 700, fill: C.sev[e.sev], 'letter-spacing': '0.03em' });
        }
      });
    }
    lay.boxes.forEach(function (b) {
      var it = b.it;
      if (it.kind === 'startdot') {
        el('circle', { cx: b.cx, cy: b.cy, r: 6, fill: C.start, 'class': 'smv-start' }, boxLayer);
        return;
      }
      var fill = C.box, line = C.boxLine, txt = C.text, width = 1.25;
      if (it.kind === 'wait' || it.kind === 'terminal') { fill = C.soft; }
      if (it.kind === 'terminal') { line = C.endLine; }
      if (it.kind === 'error') { fill = C.errFill; line = C.errLine; txt = C.errText; }
      if (it.kind === 'initial') { line = C.start; }
      if (it.sev) { line = C.sev[it.sev]; width = 2.25; }
      var quiet = onPath && !opts.pathStates.has(it.id);
      if (quiet) { line = C.quiet; txt = C.quietText; }
      var grp = el('g', { 'class': 'node', 'data-state': it.id, tabindex: 0, role: 'button', 'aria-label': it.name + (it.sev ? ', open problem: ' + it.sev : '') }, boxLayer);
      el('title', {}, grp).textContent = it.name + (it.sev ? ' (open problem: ' + it.sev + ')' : '');
      el('rect', { x: b.x, y: b.y, width: it.w, height: it.h, rx: 8, fill: fill, stroke: line, 'stroke-width': width }, grp);
      if (it.kind === 'terminal') {
        el('rect', { x: b.x + 3, y: b.y + 3, width: it.w - 6, height: it.h - 6, rx: 6, fill: 'none', stroke: line, 'stroke-width': 1 }, grp);
      }
      var ty = b.cy - (it.lines.length * LINE_H + (it.tag ? 15 : 0)) / 2 + 13;
      it.lines.forEach(function (l, i) {
        text(grp, b.cx, ty + i * LINE_H, l, { 'text-anchor': 'middle', 'font-size': FS, 'font-weight': 500, fill: txt });
      });
      if (it.tag) {
        text(grp, b.cx, ty + it.lines.length * LINE_H + 1, it.tag, { 'text-anchor': 'middle', 'font-size': 10.5, 'font-weight': 700, fill: C.sev[it.sev], 'letter-spacing': '0.03em' });
      }
      it.rings.forEach(function (lp, k) {  // a path back into the same stage: a ring over the box, its label above it
        var st = edgeStyle(lp.e), lg = edgeGroup(lp.e, lineLayer), d, lx, ly;
        if (opts.dir !== 'TB') {
          var x1 = b.x + it.w * 0.62, x2 = b.x + it.w * 0.38, top = b.y - 16;
          d = 'M' + x1 + ' ' + b.y + ' C' + x1 + ' ' + top + ' ' + x2 + ' ' + top + ' ' + x2 + ' ' + b.y;
          lx = lp.at.x; ly = lp.at.y;
        } else {
          var y1 = b.y + it.h * 0.35, y2 = b.y + it.h * 0.65, xr = b.x + it.w, out = xr + 16;
          d = 'M' + xr + ' ' + y1 + ' C' + out + ' ' + y1 + ' ' + out + ' ' + y2 + ' ' + xr + ' ' + y2;
          lx = lp.at.x; ly = lp.at.y;
        }
        el('path', { d: d, fill: 'none', stroke: st.colour, 'stroke-width': st.width, 'marker-end': arrow(st.colour) }, lg);
        drawLabel(labelLayer, { lab: lp.lab, e: lp.e }, lx, ly, st, lg);
      });
    });
    return svg;
  }

  /* ---------- the component ---------- */
  var instances = [], seq = 0, globalsOn = false;
  var XML_BAD = /[\u0000-\u0008\u000B\u000C\u000E-\u001F￾￿]/g;  // cannot appear in a saved SVG picture
  function button(bar, label, title, fn) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'smv-btn'; b.textContent = label; b.title = title; b.setAttribute('aria-label', title);
    b.addEventListener('click', fn); bar.appendChild(b); return b;
  }
  function settle(p) { if (p && p.then) { p.then(null, function () {}); } }  // a refused promise is not an error to show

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
    var laidOut = false, touched = false, printing = false, lastW = 0, lastH = 0;
    var wrapEl = document.createElement('div'); wrapEl.className = 'smv';
    var bar = document.createElement('div'); bar.className = 'smv-bar'; bar.setAttribute('role', 'toolbar');
    bar.setAttribute('aria-label', 'Controls for the drawing of ' + g.title);
    var view = document.createElement('div'); view.className = 'smv-port'; view.tabIndex = 0;
    view.setAttribute('aria-label', 'Drawing of ' + g.title + '. Drag to move, plus and minus to zoom, 0 to fit.');
    var mini = document.createElement('div'); mini.className = 'smv-mini'; mini.hidden = true;
    var status = document.createElement('div'); status.className = 'smv-status';
    wrapEl.appendChild(bar); wrapEl.appendChild(view); view.appendChild(mini); wrapEl.appendChild(status);

    button(bar, 'Fit', 'Fit the whole drawing in view', function () { fit(); });
    button(bar, '−', 'Zoom out', function () { zoomBy(1 / 1.25); });
    button(bar, '+', 'Zoom in', function () { zoomBy(1.25); });
    button(bar, '1:1', 'Actual size', function () { setScale(1, true); });
    var dirBtn = button(bar, 'Top to bottom', 'Turn the drawing to run top to bottom', function () {
      opts.dir = opts.dir === 'LR' ? 'TB' : 'LR'; setDirBtn(); build(); fit();
    });
    function setDirBtn() {
      dirBtn.textContent = opts.dir === 'LR' ? 'Top to bottom' : 'Left to right';
      dirBtn.title = 'Turn the drawing to run ' + (opts.dir === 'LR' ? 'top to bottom' : 'left to right');
      dirBtn.setAttribute('aria-label', dirBtn.title);
    }
    var labBtn = button(bar, '', '', function () {
      opts.labels = opts.labels === 'full' ? 'numbers' : 'full'; setLabBtn(); build(); fit();
    });
    function setLabBtn() {
      labBtn.textContent = opts.labels === 'full' ? 'Numbers only' : 'Show wording';
      labBtn.title = opts.labels === 'full' ? 'Show only path numbers, for a big drawing' : 'Show what each path does';
      labBtn.setAttribute('aria-label', labBtn.title);
    }
    setLabBtn();
    var find = document.createElement('input');
    find.type = 'search'; find.placeholder = 'Find a stage'; find.className = 'smv-find';
    find.setAttribute('aria-label', 'Find a stage in this drawing');
    bar.appendChild(find);
    var focusBtn = button(bar, 'Focus', 'Show only one stage and the stages next to it: press, then pick a stage', function () {
      if (focusOn) { focusOn = null; picking = false; build(); fit(); focusBtn.textContent = 'Focus'; return; }
      picking = !picking; focusBtn.classList.toggle('on', picking);
      say(picking ? 'Pick a stage to focus on.' : '');
    });
    var picking = false;
    function guestsHome() {  // an explanation opened in full screen goes back to the page when full screen ends
      var g = wrapEl.querySelector('.ctx-in-full');
      if (g) { g.classList.remove('ctx-in-full'); document.body.appendChild(g); }
    }
    function fullByClass() { if (!wrapEl.classList.toggle('smv-full')) { guestsHome(); } setTimeout(fit, 60); }
    this.isFull = function () { return document.fullscreenElement === wrapEl || wrapEl.classList.contains('smv-full'); };
    this.wrap = wrapEl;
    button(bar, 'Full screen', 'Show the drawing full screen', function () {
      if (document.fullscreenElement === wrapEl) { settle(document.exitFullscreen()); return; }
      if (wrapEl.classList.contains('smv-full')) { fullByClass(); return; }
      var asked = null;
      try { asked = wrapEl.requestFullscreen ? wrapEl.requestFullscreen() : null; } catch (err) { asked = null; }
      if (asked && asked.then) { asked.then(function () { setTimeout(fit, 60); }, fullByClass); }  // refused (an iframe, say): fill the page instead
      else if (!asked) { fullByClass(); }
    });
    button(bar, 'Download', 'Download this drawing as an SVG picture', function () {
      var copy = svg.cloneNode(true);  // the whole drawing at its own size, not the part in view
      copy.setAttribute('viewBox', '0 0 ' + lay.w + ' ' + lay.h);
      copy.setAttribute('width', lay.w); copy.setAttribute('height', lay.h);
      copy.querySelector('.smv-view').removeAttribute('transform');
      copy.querySelectorAll('.tok').forEach(function (n) { n.parentNode.removeChild(n); });
      copy.setAttribute('style', 'font-family:' + FONT + ';background:#fff');
      var xml = new XMLSerializer().serializeToString(copy).replace(XML_BAD, '');
      var url = URL.createObjectURL(new Blob([xml], { type: 'image/svg+xml' }));
      var a = document.createElement('a');
      a.href = url;
      a.download = (g.title || 'state-machine').replace(/[^\w.-]+/g, '-') + '.svg';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 0);
    });

    function say(s) { status.textContent = s; }
    function subGraph() {
      if (!focusOn) { return g; }
      var keep = new Set([focusOn]);
      g.edges.forEach(function (e) { if (e.f === focusOn) { keep.add(e.t); } if (e.t === focusOn) { keep.add(e.f); } });
      return { title: g.title, states: g.states.filter(function (s) { return keep.has(s.id); }),
               edges: g.edges.filter(function (e) { return keep.has(e.f) && keep.has(e.t); }),
               start: g.start.filter(function (s) { return keep.has(s); }) };
    }
    function scaleFor(l) {
      var w = host.clientWidth || 700, h = Math.max(220, Math.min(window.innerHeight * 0.72, 760));
      return Math.min(w / l.w, h / l.h, 1);
    }
    // Highlights (a walk, an explained path) live on the drawing's elements; a rebuild carries them across.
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
      var sub = subGraph();
      if (opts.dir === 'auto') {  // whichever way round shows the drawing larger on this screen
        var lr = layout(sub, { dir: 'LR', labels: opts.labels }), tb = layout(sub, { dir: 'TB', labels: opts.labels });
        opts.dir = scaleFor(tb) > scaleFor(lr) * 1.15 && scaleFor(tb) >= READABLE ? 'TB' : 'LR';
        setDirBtn();
      }
      var made = layout(sub, opts), fresh = draw(sub, made, opts), marked = saveHL();
      lay = made; laidOut = false;
      if (svg) { svg.remove(); }
      svg = fresh;
      svg.style.fontFamily = FONT;
      view.insertBefore(svg, mini);
      restoreHL(marked);
      buildMini();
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
      tx = Math.min(p.w - 40, Math.max(40 - lay.w * scale, tx));
      ty = Math.min(p.h - 40, Math.max(40 - lay.h * scale, ty));
      svg.setAttribute('width', p.w); svg.setAttribute('height', p.h);
      svg.setAttribute('viewBox', '0 0 ' + p.w + ' ' + p.h);
      svg.querySelector('.smv-view').setAttribute('transform', 'translate(' + tx.toFixed(1) + ' ' + ty.toFixed(1) + ') scale(' + scale.toFixed(4) + ')');
      updateMini();
    }
    var READABLE = 0.85;  // never open smaller than this: text stays readable, and the minimap shows the rest
    function sizePort() {  // the port is as tall as the drawing needs at a readable size, up to most of the screen
      var avail = Math.max(240, Math.min(window.innerHeight * 0.75, 800));
      var s = Math.max(Math.min(1, (host.clientWidth || 600) / lay.w), Math.min(1, READABLE));
      var h = Math.min(avail, Math.max(140, lay.h * s + 16));
      if (!document.fullscreenElement && !wrapEl.classList.contains('smv-full')) { view.style.height = h + 'px'; }
    }
    function opening() {  // the whole drawing if it fits readably; else readable, from the start, with the minimap
      if (!shown()) { return; }
      touched = false; sizePort();
      var p = portSize();
      if (!p.w || !p.h) { return; }
      var f = Math.min(p.w / lay.w, p.h / lay.h, 1);
      if (f >= READABLE) { fit(); return; }
      scale = READABLE;
      var st = svg.querySelector('.smv-start') || svg.querySelector('g.node rect');
      var sx = st ? +(st.getAttribute('cx') || st.getAttribute('x')) : 0, sy = st ? +(st.getAttribute('cy') || st.getAttribute('y')) : 0;
      tx = opts.dir === 'TB' ? p.w / 2 - sx * scale : 12;
      ty = opts.dir === 'TB' ? 12 : p.h / 2 - sy * scale;
      apply();
    }
    function fit() {
      if (!shown()) { return; }
      touched = false; sizePort();
      var p = portSize();
      if (!p.w || !p.h) { return; }
      var s = Math.min(p.w / lay.w, p.h / lay.h, 1.25);
      scale = s; tx = (p.w - lay.w * s) / 2; ty = (p.h - lay.h * s) / 2; apply();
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
      if (!laidOut || !touched) { opening(); } else { apply(); }
    }

    /* minimap: shown when the drawing is bigger than the view */
    var miniSvg = null, miniBox = null;
    function buildMini() {
      mini.innerHTML = '';
      miniSvg = svg.cloneNode(true);
      miniSvg.removeAttribute('class');
      miniSvg.querySelectorAll('[tabindex]').forEach(function (n) { n.removeAttribute('tabindex'); n.removeAttribute('role'); });
      // The copy is only a map: it must not look like stages and paths to the page's click handlers.
      miniSvg.querySelectorAll('g.node,g.edge,g.edge-row').forEach(function (n) {
        n.removeAttribute('class'); n.removeAttribute('data-state'); n.removeAttribute('data-n'); n.removeAttribute('data-ns');
      });
      miniSvg.setAttribute('aria-hidden', 'true');
      miniSvg.setAttribute('viewBox', '0 0 ' + lay.w + ' ' + lay.h);
      miniSvg.querySelector('.smv-view').removeAttribute('transform');
      miniBox = el('rect', { 'class': 'smv-mini-box', fill: 'rgba(26,86,219,.08)', stroke: C.focus, 'stroke-width': Math.max(2, lay.w / 120) }, miniSvg);
      mini.appendChild(miniSvg);
    }
    function updateMini() {
      if (!miniBox) { return; }
      var p = portSize(), show = lay.w * scale > p.w + 4 || lay.h * scale > p.h + 4;
      mini.hidden = !show;
      if (!show) { return; }
      var mw = Math.min(180, p.w * 0.28), mh = mw * lay.h / lay.w;
      if (mh > p.h * 0.4) { mh = p.h * 0.4; mw = mh * lay.w / lay.h; }
      miniSvg.setAttribute('width', mw); miniSvg.setAttribute('height', mh);
      miniBox.setAttribute('x', -tx / scale); miniBox.setAttribute('y', -ty / scale);
      miniBox.setAttribute('width', p.w / scale); miniBox.setAttribute('height', p.h / scale);
    }
    mini.addEventListener('click', function (e) {
      e.stopPropagation();  // moving about the map is not asking for an explanation
      var r = miniSvg.getBoundingClientRect(), p = portSize();
      var x = (e.clientX - r.left) / r.width * lay.w, y = (e.clientY - r.top) / r.height * lay.h;
      touched = true;
      tx = p.w / 2 - x * scale; ty = p.h / 2 - y * scale; apply();
    });

    /* moving about: drag to pan; pinch or ctrl/cmd + wheel to zoom; keys */
    var drag = null, touches = {};
    view.addEventListener('pointerdown', function (e) {
      if (e.target.closest && e.target.closest('.smv-mini')) { return; }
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
      var n = e.target.closest && e.target.closest('g.node');
      if (picking && n) {
        e.stopPropagation(); picking = false; focusBtn.classList.remove('on');
        focusOn = n.getAttribute('data-state'); focusBtn.textContent = 'Show all'; build(); fit();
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
      else if (k === '0') { fit(); }
      else if (k === '1') { setScale(1); }
      else if (k === 'ArrowLeft') { touched = true; tx += step; apply(); }
      else if (k === 'ArrowRight') { touched = true; tx -= step; apply(); }
      else if (k === 'ArrowUp') { touched = true; ty += step; apply(); }
      else if (k === 'ArrowDown') { touched = true; ty -= step; apply(); }
      else { return; }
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
    });
    view.addEventListener('pointerleave', function () { svg.classList.remove('smv-hover'); });
    find.addEventListener('input', function () {
      var q = find.value.trim().toLowerCase();
      svg.querySelectorAll('g.node').forEach(function (n) {
        var hit = q && n.textContent.toLowerCase().indexOf(q) >= 0;
        n.classList.toggle('smv-hit', !!hit);
      });
      var first = q && svg.querySelector('g.node.smv-hit');
      say(q ? (first ? '' : 'No stage matches “' + find.value + '”.') : '');
      if (first) { centreOn(first); }
    });
    function centreOn(node) {
      var r = node.querySelector('rect'), p = portSize();
      if (!p.w || !p.h) { return; }
      var x = +r.getAttribute('x') + +r.getAttribute('width') / 2, y = +r.getAttribute('y') + +r.getAttribute('height') / 2;
      if (scale < 0.8) { scale = 1; }
      touched = true;
      tx = p.w / 2 - x * scale; ty = p.h / 2 - y * scale; apply();
    }

    // What the page-wide handlers (below) ask of this drawing.
    var wasFull = false;
    this.fullChanged = function () {  // only the drawing that entered or left full screen refits
      var now = document.fullscreenElement === wrapEl;
      if (now === wasFull) { return; }
      wasFull = now;
      if (now) { view.style.height = ''; } else { guestsHome(); }
      setTimeout(fit, 60);
    };
    this.exitFull = function () {
      if (document.fullscreenElement === wrapEl && document.exitFullscreen) { settle(document.exitFullscreen()); }
      if (wrapEl.classList.contains('smv-full')) { wrapEl.classList.remove('smv-full'); guestsHome(); setTimeout(fit, 60); }
    };
    this.forPrint = function (on) {  // on paper the whole drawing shows, not the part in view
      printing = on;
      if (!svg || !lay) { return; }
      if (on) {
        svg.setAttribute('viewBox', '0 0 ' + lay.w + ' ' + lay.h);
        svg.setAttribute('width', lay.w); svg.setAttribute('height', lay.h);
        svg.querySelector('.smv-view').removeAttribute('transform');
        wrapEl.classList.add('smv-printing');
      } else { wrapEl.classList.remove('smv-printing'); apply(); }
    };
    this.resized = resized;

    // Nothing on the page changes until the drawing has been built: a failure leaves the plain fallback as it was.
    build();
    var fallback = Array.prototype.slice.call(host.childNodes);
    try {
      host.textContent = '';
      host.appendChild(wrapEl);
      host.classList.add('smv-ready');
      opening();
    } catch (err) {
      host.textContent = '';
      fallback.forEach(function (n) { host.appendChild(n); });
      host.classList.remove('smv-ready');
      throw err;
    }
    if (window.ResizeObserver) { new ResizeObserver(function () { resized(); }).observe(view); }
    this.host = host; this.svg = function () { return svg; };
    instances.push(this);
    installGlobals();
  }

  // One handler each for the whole page, however many drawings it holds.
  function installGlobals() {
    if (globalsOn) { return; }
    globalsOn = true;
    document.addEventListener('fullscreenchange', function () { instances.forEach(function (i) { i.fullChanged(); }); });
    window.addEventListener('beforeprint', function () { instances.forEach(function (i) { i.forPrint(true); }); });
    window.addEventListener('afterprint', function () { instances.forEach(function (i) { i.forPrint(false); }); });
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
                 layout: layout };
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', function () { start(); }); } else { start(); }
})();
