/* The results panel in a real browser (node 22+, a Chrome with DevTools; no packages).
   Usage: node panel_browser.js <chrome binary> <panel.html> <tool-result.json> <scratch folder>
   The panel is put in a sandboxed iframe (sandbox="allow-scripts", as a chat window does), a stand-in chat window in the parent page plays
   the handshake and the tool result, and sets the iframe's height from what the panel reports, as a real window does. Done for several
   starting heights of the iframe; prints one JSON object keyed by that height: what the panel reported, and how its drawing came out.
   The parent pages are written into the scratch folder, which the caller owns and removes. */
'use strict';
const fs = require('fs');
const path = require('path');
const { launch } = require('./chrome_driver');

const panel = fs.readFileSync(process.argv[3], 'utf8');
const result = fs.readFileSync(process.argv[4], 'utf8');
const dir = process.argv[5];
const STARTS = [100, 300, 600, 700];
const safe = s => JSON.stringify(s).replace(/</g, '\\u003c');

function parentPage(start) {
  return '<!DOCTYPE html><html><body style="margin:0"><iframe id="f" sandbox="allow-scripts" style="width:700px;height:' + start + 'px;border:0"></iframe><script>' +
    'var PANEL=' + safe(panel) + ',RESULT=' + safe(JSON.parse(result)) + ';window.sizes=[];window.methods=[];var f=document.getElementById("f");' +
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
  var t = h.querySelector('g.node text'), p = document.querySelector('.panel-card .panel-p'), card = document.querySelector('.panel-card');
  // The card's words are the page's own text: every block of them is measured, and none may stand over another.
  var blocks = Array.prototype.slice.call(document.querySelectorAll('.panel-top > *, .panel-card > h2, .panel-card section > *, .panel-card summary')).map(function (n) {
    var r = n.getBoundingClientRect();
    return { t: (n.textContent || '').slice(0, 30), x0: r.left, x1: r.right, y0: r.top, y1: r.bottom, w: r.width, h: r.height };
  }).filter(function (r) { return r.w > 0 && r.h > 0; });
  var overlaps = [];
  for (var i = 0; i < blocks.length; i++) {
    for (var j = i + 1; j < blocks.length; j++) {
      var a = blocks[i], b = blocks[j];
      if (a.x0 < b.x1 - 0.5 && b.x0 < a.x1 - 0.5 && a.y0 < b.y1 - 0.5 && b.y0 < a.y1 - 0.5) { overlaps.push(a.t + ' / ' + b.t); }
    }
  }
  var sizes = Array.prototype.slice.call(document.querySelectorAll('.panel-card *')).map(function (n) { return parseFloat(getComputedStyle(n).fontSize); });
  var labels = Array.prototype.slice.call(h.querySelectorAll('g.node text')).map(function (n) { return parseFloat(n.getAttribute('font-size')) * s; });
  return { built: true, appH: Math.round(document.getElementById('sm-app').getBoundingClientRect().height),
           body: p ? +parseFloat(getComputedStyle(p).fontSize).toFixed(2) : null, smallest: sizes.length ? Math.min.apply(null, sizes) : null,
           inDrawing: !!h.querySelector('.smv-frame'), card: !!card, anchors: card ? card.querySelectorAll('a').length : 0,
           label: t ? +(parseFloat(t.getAttribute('font-size')) * s).toFixed(2) : null, minLabel: labels.length ? +Math.min.apply(null, labels).toFixed(2) : null,
           scale: s, overlaps: overlaps.slice(0, 5), words: blocks.length };
})()`;

(async () => {
  const b = await launch();
  const out = {};
  try {
    const p = b.page;
    await p.size(1100, 800);
    for (const start of STARTS) {
      const file = path.join(dir, 'host-' + start + '.html');
      fs.writeFileSync(file, parentPage(start));
      await p.goto('file://' + file);
      let last = -1;
      for (let i = 0; i < 40; i++) {  // until the reports stop coming
        await p.sleep(250);
        const n = await p.eval('window.sizes.length');
        if (n > 0 && n === last) { break; }
        last = n;
      }
      const sizes = await p.eval('window.sizes');
      const drawn = await p.evalInFrame(MEASURE);
      out[start] = Object.assign({ sizes, methods: await p.eval('window.methods'), iframe: await p.eval('document.getElementById("f").getBoundingClientRect().height') }, drawn);
    }
    out.errors = p.errors;
  } finally {
    await b.close();
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
