/* A real-browser check of the rendered report's live drawings (node 22+, a Chrome with DevTools; no packages).
   Usage: node browser_check.js <chrome binary> <report.html>; prints one JSON object of what it measured. The Python test
   (test_browser.py) asserts on it, and skips when there is no Chrome. */
'use strict';
const report = process.argv[3];

const { launch } = require('./chrome_driver');

const BUILD = `(function () {
  window.__errs = [];
  window.addEventListener('error', function (e) { window.__errs.push(e.message); });
  var hosts = Array.prototype.slice.call(document.querySelectorAll('.smv-host'));
  hosts.forEach(function (h) { SMV.ensure(h); });
  return { hosts: hosts.length, failed: document.querySelectorAll('.smv-host.smv-failed').length, ready: document.querySelectorAll('.smv-host.smv-ready').length,
           carded: document.querySelectorAll('article.finding.smv-carded').length };
})()`;

const PX = `(function () {
  var o = [];
  document.querySelectorAll('article.finding.smv-carded .smv-host.smv-ready').forEach(function (h) {
    var fr = h.querySelector('.smv-frame'), m = /scale\\(([-0-9.]+)\\)/.exec(h.querySelector('.smv-view').getAttribute('transform') || '');
    if (fr) { o.push(+(fr.getAttribute('data-fs') * (m ? +m[1] : 1)).toFixed(2)); }
  });
  return o;
})()`;

const A11Y = `(function () {
  var a = document.querySelector('article.finding.smv-carded'); if (!a) { return null; }
  var h4 = a.querySelector('h4.fwhat'), dl = a.querySelector('dl.plain'), fr = a.querySelector('.smv-frame');
  var hidden = Array.prototype.slice.call(a.querySelectorAll('h4.fwhat a, dl.plain a, dl.plain button, details.tech a, details.tech summary'));
  var words = Array.prototype.slice.call(fr.querySelectorAll('text')).filter(function (t) { return !t.closest('a'); });
  return { h4Display: getComputedStyle(h4).display, h4Position: getComputedStyle(h4).position, dlDisplay: getComputedStyle(dl).display,
           hiddenFocusables: hidden.length, hiddenTabbable: hidden.filter(function (n) { return n.getAttribute('tabindex') !== '-1'; }).length,
           frameFirst: a.querySelector('.smv-view').firstChild.getAttribute('class'), words: words.length,
           wordsAriaHidden: words.filter(function (t) { return !!t.closest('[aria-hidden="true"]'); }).length };
})()`;

const KEYS = `(async function () {
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var h = Array.prototype.slice.call(document.querySelectorAll('article.finding.smv-carded .smv-host.smv-ready')).filter(function (x) { return x.querySelector('a.smv-fr-link'); })[0];
  if (!h) { return null; }
  var fr = h.querySelector('.smv-frame'), view = h.querySelector('.smv-view');
  var scale = function () { return +/scale\\(([-0-9.]+)\\)/.exec(view.getAttribute('transform'))[1]; };
  var zo = h.querySelector('[data-icon=zoomOut]'), n = 0;
  while (!fr.classList.contains('smv-fr-small') && n++ < 40) { zo.click(); await sleep(20); }
  var folded = fr.classList.contains('smv-fr-small'), s1 = scale();
  fr.querySelector('a.smv-fr-link').focus(); await sleep(150);
  var focus = { small: fr.classList.contains('smv-fr-small'), scale: scale() };
  n = 0; while (!fr.classList.contains('smv-fr-small') && n++ < 40) { zo.click(); await sleep(20); }
  var again = fr.classList.contains('smv-fr-small');
  h.querySelector('[data-act=tech]').dispatchEvent(new MouseEvent('click', { bubbles: true })); await sleep(200);
  return { folded: folded, s1: s1, focus: focus, foldedAgain: again, tech: { small: h.querySelector('.smv-frame').classList.contains('smv-fr-small'),
           scale: scale(), expanded: h.querySelector('[data-act=tech]').getAttribute('aria-expanded') } };
})()`;

const TRANSPORT = `(async function () {
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var arts = Array.prototype.slice.call(document.querySelectorAll('article.finding')).filter(function (a) {
    return a.querySelector('button.walk-btn') && a.querySelector('.smv-host.smv-ready .smv-bar [data-icon=play]');
  });
  if (arts.length < 2) { return { articles: arts.length }; }
  var A = arts[0], B = arts[1];
  var label = function (a) { var b = a.querySelector('.smv-host .smv-bar [data-icon=play], .smv-host .smv-bar [data-icon=pause]'); return b ? b.getAttribute('aria-label') : null; };
  var idle = label(B);
  A.querySelector('button.walk-btn').click(); await sleep(400);
  var started = SMV.flowActive();
  A.querySelector('.smv-host .smv-bar [data-icon=play], .smv-host .smv-bar [data-icon=pause]');
  B.querySelector('.smv-host .smv-bar [data-icon=play]').click(); await sleep(500);
  return { articles: arts.length, idle: idle, started: started, afterA: label(A), afterB: label(B), flowBarInB: !!B.querySelector('.smv-flow'), flowBarInA: !!A.querySelector('.smv-flow') };
})()`;

// Every finding's flow, step by step, in the framed drawing: the note on each step's line is words (a short phrase in clear
// space) or a numbered marker; a marker opens the step's account with the whole note. Nothing drawn ever carries an ellipsis.
const NOTES = `(async function () {
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var arts = Array.prototype.slice.call(document.querySelectorAll('article.finding')).filter(function (a) { return a.querySelector('button.walk-btn'); });
  var out = { findings: arts.length, steps: 0, text: [], marker: [], none: 0, framed: 0, ellipsis: [], opened: [], keyed: [] };
  for (var a = 0; a < arts.length; a++) {
    var art = arts[a], host = art.querySelector('.smv-host.smv-ready');
    if (!host) { continue; }
    art.querySelector('button.walk-btn').click(); await sleep(150);
    var total = 99;
    for (var i = 0; i < total && SMV.flowActive(); i++) {
      SMV.flowTo(i, false); await sleep(40);
      var bar = (document.querySelector('.smv-flow') || {}).textContent || '', m = /Step (\\d+) of (\\d+)/.exec(bar);
      if (m) { total = +m[2]; if (+m[1] !== i + 1) { break; } }
      var svg = host.querySelector('svg.smv-svg'), note = svg && svg.querySelector('.smv-note');
      var line = (document.querySelector('.smv-flow-mline') || {}).textContent || '';
      out.steps++;
      if (svg && svg.querySelector('.smv-frame')) { out.framed++; }
      svg && svg.querySelectorAll('text').forEach(function (t) { if (/…|\\.\\.\\./.test(t.textContent)) { out.ellipsis.push(t.textContent); } });
      if (!note) { out.none++; continue; }
      if (note.classList.contains('smv-marker')) {
        var label = note.getAttribute('data-marker');
        out.marker.push({ label: label, aria: note.getAttribute('aria-label'), tab: note.getAttribute('tabindex'), role: note.getAttribute('role') });
        note.dispatchEvent(new MouseEvent('click', { bubbles: true })); await sleep(60);
        var card = document.querySelector('.smv-flow-card');
        out.opened.push({ shown: !!card && !card.hidden, text: card ? card.textContent : '' });
        card && (card.hidden = true);
        SMV.flowTo(i, false); await sleep(40);
        var again = svg.querySelector('.smv-marker');
        again && again.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await sleep(60);
        card = document.querySelector('.smv-flow-card');
        out.keyed.push({ shown: !!card && !card.hidden });
      } else {
        out.text.push(note.textContent);
      }
    }
    SMV.stopFlow(); await sleep(50);
  }
  return out;
})()`;

// How large each finding card's machine opens, with its words round it and as the machine alone (the same drawing's data with
// the card taken out: what the drawing opened at before the frame). `label` is a stage's name in px on screen, `body` the frame's words.
const SIZES = `(async function () {
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var scaleOf = function (h) { var m = /scale\\(([-0-9.]+)\\)/.exec(h.querySelector('.smv-view').getAttribute('transform') || ''); return m ? +m[1] : 1; };
  var labelPx = function (h) { var t = h.querySelector('g.node text'); return t ? +(parseFloat(t.getAttribute('font-size')) * scaleOf(h)).toFixed(2) : null; };
  var hosts = Array.prototype.slice.call(document.querySelectorAll('article.finding .smv-host'));
  hosts.forEach(function (h) { SMV.ensure(h); });
  await sleep(900);
  var done = hosts.filter(function (h) { return h.classList.contains('smv-ready') && h.querySelector('.smv-frame'); });
  var plain = done.map(function (h) {
    var g = JSON.parse(h.getAttribute('data-g')); delete g.card;
    var c = document.createElement('div'); c.className = 'smv-host'; c.id = h.id + '-plain'; c.setAttribute('data-g', JSON.stringify(g));
    h.parentNode.insertBefore(c, h.nextSibling); SMV.ensure(c); return c;
  });
  await sleep(900);
  var out = [];
  done.forEach(function (h, i) {
    var fr = h.querySelector('.smv-frame'), p = plain[i];
    out.push({ id: h.id, label: labelPx(h), plain: p.classList.contains('smv-ready') ? labelPx(p) : null, body: +(fr.getAttribute('data-fs') * scaleOf(h)).toFixed(2),
               folded: fr.classList.contains('smv-fr-small'), arr: fr.getAttribute('data-arr') });
  });
  return out;
})()`;

(async () => {
  const b = await launch();
  const out = {};
  try {
    const p = b.page;
    out.sizes = {};
    for (const [w, h] of [[1280, 800], [1024, 768], [800, 1100], [390, 844]]) {
      await p.size(w, h);
      await p.goto('file://' + report);
      await p.sleep(500);
      out.sizes[w + 'x' + h] = await p.eval(SIZES);
    }
    await p.size(1280, 800);
    await p.goto('file://' + report);
    await p.sleep(500);
    out.build = await p.eval(BUILD);
    await p.sleep(300);
    out.px = { laptop: await p.eval(PX) };
    // turned to a phone and back before anything is zoomed or played: every drawing refits, its words sized for the port
    await p.size(420, 900); await p.sleep(900);
    out.px.phone = await p.eval(PX);
    for (const [w, h] of [[1280, 800], [700, 900], [1000, 600], [420, 900]]) { await p.size(w, h); await p.sleep(100); }  // landscape and portrait, again and again
    await p.size(1280, 800); await p.sleep(900);
    out.px.back = await p.eval(PX);
    out.windowErrors = await p.eval('window.__errs');
    out.a11y = await p.eval(A11Y);
    out.keys = await p.eval(KEYS);
    out.transport = await p.eval(TRANSPORT);
    await p.eval('SMV.stopFlow(); 1');
    out.notes = await p.eval(NOTES);
    await p.eval('SMV.stopFlow(); 1');
    await p.media('print'); await p.sleep(150);
    out.print = await p.eval(`(function () {
      var a = document.querySelector('article.finding.smv-carded'); if (!a) { return null; }
      window.dispatchEvent(new Event('beforeprint'));
      var r = { frame: getComputedStyle(a.querySelector('.smv-frame')).display, h4: getComputedStyle(a.querySelector('h4.fwhat')).position,
                viewBox: a.querySelector('svg.smv-svg').getAttribute('viewBox') };
      window.dispatchEvent(new Event('afterprint'));
      return r;
    })()`);
    out.errors = p.errors;
  } finally {
    await b.close();
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
