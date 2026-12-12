/* The results panel at several widths in a real browser (node 22+, a Chrome with DevTools; no packages).
   Usage: node panel_widths.js <chrome binary> <panel.html> <tool-result.json> <scratch folder>
   Like panel_browser.js, the panel is the srcdoc of a sandboxed iframe (sandbox="allow-scripts") and a stand-in chat window in the parent
   page plays the handshake and the tool result and sets the iframe's height from what the panel reports. Here the iframe is 360, 600 and
   900 px wide, once with the drawing as sent ("card") and once without its words card ("plain"). For each width it prints what the panel reported, how its drawing came out (words, overlaps, where the toolbar stands),
   what happens to the height when the frame is made wider and narrower again, whether the page's own policy is enforced, and what
   full screen does inside the frame. The parent pages are written into the scratch folder, which the caller owns and removes. */
'use strict';
const fs = require('fs');
const path = require('path');
const { launch } = require('./chrome_driver');

const panel = fs.readFileSync(process.argv[3], 'utf8');
const result = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
const dir = process.argv[5];
// The same drawing without its words card is wide and short: where the toolbar stands is judged on a shape that can be landscape.
const cardless = JSON.parse(JSON.stringify(result));
(cardless.parts || []).forEach(p => { if (p && p.data) { delete p.data.card; } });
const WIDTHS = [360, 600, 900];
const safe = s => JSON.stringify(s).replace(/</g, '\\u003c');

function parentPage(width, data) {
  return '<!DOCTYPE html><html><body style="margin:0"><iframe id="f" sandbox="allow-scripts" style="width:' + width + 'px;height:200px;border:0"></iframe><script>' +
    'var PANEL=' + safe(panel) + ',RESULT=' + safe(data) + ';window.sizes=[];window.methods=[];var f=document.getElementById("f");' +
    'addEventListener("message",function(ev){if(ev.source!==f.contentWindow){return;}var m=ev.data;window.methods.push(m.method||"response");' +
    'var to=function(x){x.jsonrpc="2.0";f.contentWindow.postMessage(x,"*");};' +
    'if(m.method==="ui/initialize"){to({id:m.id,result:{protocolVersion:"2026-01-26",hostCapabilities:{},hostInfo:{name:"stub",version:"1"},hostContext:{theme:"light"}}});}' +
    'else if(m.method==="ui/notifications/initialized"){to({method:"ui/notifications/tool-input",params:{arguments:{}}});' +
    'to({method:"ui/notifications/tool-result",params:{content:[{type:"text",text:"summary"}],structuredContent:RESULT}});}' +
    'else if(m.method==="ui/notifications/size-changed"){window.sizes.push(m.params.height);f.style.height=m.params.height+"px";}});' +
    'f.srcdoc=PANEL;</script></body></html>';
}

const MEASURE = `(function () {
  var h = document.querySelector('.smv-host.smv-ready');
  if (!h) { return { built: false, text: document.body.innerText.slice(0, 200) }; }
  var v = h.querySelector('.smv-view'), m = /scale\\(([-0-9.]+)\\)/.exec(v.getAttribute('transform') || ''), s = m ? +m[1] : 1;
  var t = h.querySelector('g.node text'), bar = h.querySelector('[role=toolbar]'), p = document.querySelector('.panel-card .panel-p');
  // The card's words are the page's own text above the drawing: each block of them is measured, as the words of the drawing are.
  var cardBlocks = Array.prototype.slice.call(document.querySelectorAll('.panel-top > *, .panel-card > h2, .panel-card section > *, .panel-card summary')).map(function (n) {
    var r = n.getBoundingClientRect();
    return { t: (n.textContent || '').slice(0, 30), x0: r.left, x1: r.right, y0: r.top, y1: r.bottom, w: r.width, h: r.height };
  }).filter(function (r) { return r.w > 0 && r.h > 0; });
  var pr = h.querySelector('.smv-port').getBoundingClientRect();
  var words = Array.prototype.slice.call(h.querySelectorAll('.smv-svg text')).map(function (n) {
    var r = n.getBoundingClientRect(), pad = r.height * 0.2;
    return { t: n.textContent.slice(0, 30), x0: r.left, x1: r.right, y0: r.top + pad, y1: r.bottom - pad, w: r.width };
  }).filter(function (r) { return r.w > 0 && r.x0 >= pr.left && r.x1 <= pr.right && r.y0 >= pr.top && r.y1 <= pr.bottom; }).concat(cardBlocks);  // only what is in view
  var labels = Array.prototype.slice.call(h.querySelectorAll('g.node text')).map(function (n) { return parseFloat(n.getAttribute('font-size')) * s; });
  var sizes = Array.prototype.slice.call(document.querySelectorAll('.panel-card *')).map(function (n) { return parseFloat(getComputedStyle(n).fontSize); });
  var overlaps = [];
  for (var i = 0; i < words.length; i++) {
    for (var j = i + 1; j < words.length; j++) {
      var a = words[i], b = words[j];
      if (a.x0 < b.x1 - 0.5 && b.x0 < a.x1 - 0.5 && a.y0 < b.y1 - 0.5 && b.y0 < a.y1 - 0.5) { overlaps.push(a.t + ' / ' + b.t); }
    }
  }
  var port = h.querySelector('.smv-port').getBoundingClientRect();
  return { built: true, appH: Math.round(document.getElementById('sm-app').getBoundingClientRect().height), portH: Math.round(port.height),
           viewW: window.innerWidth, scrollW: document.documentElement.scrollWidth,
           body: p ? +parseFloat(getComputedStyle(p).fontSize).toFixed(2) : null, smallest: sizes.length ? Math.min.apply(null, sizes) : null,
           inDrawing: !!h.querySelector('.smv-frame'), card: !!document.querySelector('.panel-card'), anchors: document.querySelectorAll('.panel-card a').length,
           label: t ? +(parseFloat(t.getAttribute('font-size')) * s).toFixed(2) : null, minLabel: labels.length ? +Math.min.apply(null, labels).toFixed(2) : null, scale: s, overlaps: overlaps.slice(0, 5), words: words.length,
           toolbar: bar ? bar.getAttribute('aria-orientation') : null, full: !!h.querySelector('.smv-full') || !!document.querySelector('.smv-full') };
})()`;

// Does the page's own policy hold? An inline script ran (the panel works), so script is allowed; a fetch of anything must be refused.
const POLICY = `new Promise(function (res) {
  var hit = false;
  document.addEventListener('securitypolicyviolation', function () { hit = true; });
  try { fetch('https://example.invalid/x').catch(function () {}); } catch (e) { /* refused outright */ }
  setTimeout(function () { res({ violated: hit, meta: !!document.querySelector('meta[http-equiv="Content-Security-Policy"]') }); }, 400);
})`;

(async () => {
  const b = await launch();
  const out = {};
  try {
    const p = b.page;
    await p.size(1100, 800);
    // Until the reports stop coming: the same count three polls running.
    const settle = async (first) => {  // `first`: a report must have come before the count can be called steady
      let last = -1, same = 0;
      for (let i = 0; i < 60 && same < 4; i++) {
        await p.sleep(200);
        const n = await p.eval('window.sizes.length');
        same = (n > 0 || !first) && n === last ? same + 1 : 0;
        last = n;
      }
    };
    const height = () => p.eval('document.getElementById("f").getBoundingClientRect().height');
    for (const [kind, data] of [['card', result], ['plain', cardless]]) for (const width of WIDTHS) {
      const file = path.join(dir, 'host-' + kind + '-' + width + '.html');
      fs.writeFileSync(file, parentPage(width, data));
      await p.goto('file://' + file);
      await settle(true);
      const r = { sizes: await p.eval('window.sizes'), methods: await p.eval('window.methods'), iframe: await height() };
      r.drawn = await p.evalInFrame(MEASURE);
      r.policy = await p.evalInFrame(POLICY);

      // Wider, narrower, and back again: the height follows the width and comes back to what it was, never creeping up.
      const visits = [];
      for (const w of [width + 120, width, Math.max(300, width - 40), width, width + 60, width]) {
        await p.eval('window.sizes.length = 0; document.getElementById("f").style.width = "' + w + 'px"; 1');
        await settle();
        visits.push({ w, h: await height(), reports: await p.eval('window.sizes.length') });
      }
      r.visits = visits;
      r.settled = await p.evalInFrame(MEASURE);

      // Full screen inside a frame that does not allow it: the drawing fills the frame, which is asked to be taller, and then goes back.
      const before = await height();
      await p.eval('window.sizes.length = 0; 1');
      await p.evalInFrame("document.querySelector('[data-ctl=full]').click(); 1");
      await settle();
      r.full = Object.assign({ before, height: await height() }, await p.evalInFrame(MEASURE));
      await p.eval('window.sizes.length = 0; 1');
      await p.evalInFrame("document.querySelector('[data-ctl=full]').click(); 1");
      await settle();
      r.back = Object.assign({ height: await height() }, await p.evalInFrame(MEASURE));
      (out[kind] = out[kind] || {})[width] = r;
    }
    out.errors = p.errors;
  } finally {
    await b.close();
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
