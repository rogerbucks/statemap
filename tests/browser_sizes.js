/* How large each finding card's machine opens, in a real browser (node 22+, a Chrome with DevTools; no packages).
   Usage: node browser_sizes.js <chrome binary> <report.html>; prints one JSON object keyed by window size, then by the drawing's
   host id: { label: on-screen px of a stage's name, body: on-screen px of the frame's words (null with no frame), folded }.
   Run on a report from main and one from the branch to compare; test_browser.py does it for the fixture report. */
'use strict';
const { launch } = require('./chrome_driver');

const report = process.argv[3];
const SIZES = [[1280, 800], [1024, 768], [800, 1100], [390, 844]];

const MEASURE = `(function () {
  var o = {};
  Array.prototype.slice.call(document.querySelectorAll('article.finding')).forEach(function (a) {
    var h = a.querySelector('.smv-host.smv-ready');
    if (!h || !h.querySelector('g.node text')) { return; }
    var v = h.querySelector('.smv-view'), m = /scale\\(([-0-9.]+)\\)/.exec(v.getAttribute('transform') || ''), s = m ? +m[1] : 1;
    var t = h.querySelector('g.node text'), fr = h.querySelector('.smv-frame');
    o[h.id] = { carded: a.classList.contains('smv-carded'), label: +(parseFloat(t.getAttribute('font-size')) * s).toFixed(2),
                body: fr ? +(parseFloat(fr.getAttribute('data-fs')) * s).toFixed(2) : null, folded: fr ? fr.classList.contains('smv-fr-small') : false,
                dir: h.querySelector('.smv-frame') ? h.querySelector('.smv-frame').getAttribute('data-arr') : null };
  });
  return o;
})()`;

(async () => {
  const b = await launch();
  const out = {};
  try {
    const p = b.page;
    for (const [w, h] of SIZES) {
      await p.size(w, h);
      await p.goto('file://' + report);
      await p.sleep(700);
      await p.eval("Array.prototype.slice.call(document.querySelectorAll('.smv-host')).forEach(function (h) { SMV.ensure(h); }); 1");
      await p.sleep(900);
      out[w + 'x' + h] = await p.eval(MEASURE);
    }
  } finally {
    await b.close();
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
