/* The results panel's bootstrap (docs/plans/results-mcp.md, M3a). It runs inside the single HTML resource the MCP server serves
   (mcp_panel.py), after viewer.js, in a sandboxed frame the chat window owns. It speaks the MCP Apps panel protocol over
   postMessage (JSON-RPC 2.0) with that window, and draws what the window hands it.

   It sends exactly three things of its own: the `ui/initialize` request, the `ui/notifications/initialized` notification and
   `ui/notifications/size-changed`. It also answers a request the window makes of it (`ui/resource-teardown`, `ping`) with an empty
   result, because the protocol needs a reply. It never sends `ui/message`, `ui/update-model-context`, `ui/open-link` or
   `tools/call`, and it never opens a link: an anchor is dead here. Everything it draws is text set with textContent or
   setAttribute, never markup.

   The protocol sources and the date they were checked are in mcp_panel.py (no address is written here: this file travels inside
   the page, which holds no address to load from). It has not run in a real chat window yet: see the plan's M3b. */
(function () {
  'use strict';
  var PROTOCOL = '2026-01-26';
  var SAFE_HREF = /^#[A-Za-z0-9_][A-Za-z0-9_.:-]{0,199}$/;  // the only link kind that survives: another place in this same page
  var cfg = {};
  try { cfg = JSON.parse(document.getElementById('sm-panel').textContent) || {}; } catch (err) { cfg = {}; }
  var MAX_PARTS = cfg.maxParts || 8, MAX_CHARS = cfg.maxChars || 400000, MAX_HEIGHT = cfg.maxHeight || 900, MAX_SIZE_SENDS = cfg.maxSizeSends || 30, FULL_HEIGHT = 720;
  var app = document.getElementById('sm-app');

  // Storage may be off inside a sandboxed frame: the drawing then keeps what the reader chose in memory only.
  try { window.localStorage.getItem('statemap-viewer'); } catch (err) {
    try {
      var mem = {};
      Object.defineProperty(window, 'localStorage', { configurable: true, value: {
        getItem: function (k) { return Object.prototype.hasOwnProperty.call(mem, k) ? mem[k] : null; },
        setItem: function (k, v) { mem[k] = String(v); }, removeItem: function (k) { delete mem[k]; } } });
    } catch (err2) { /* the drawing code guards its own storage use */ }
  }

  function say(text) {
    app.textContent = '';
    var p = document.createElement('p'); p.className = 'panel-note'; p.textContent = String(text);
    app.appendChild(p);
  }

  /* ---------- messages ---------- */
  var nextId = 1, waiting = {}, ready = false, queued = null, lastH = 0, sizeSends = 0, mounted = false, frameQueued = false;
  function send(msg) {
    msg.jsonrpc = '2.0';
    try { window.parent.postMessage(msg, '*'); } catch (err) { /* no window to tell */ }
  }
  function request(method, params, done) { var id = nextId++; waiting[id] = done; send({ id: id, method: method, params: params }); }
  function notify(method, params) { send({ method: method, params: params }); }

  window.addEventListener('message', function (ev) {
    if (ev.source !== window.parent) { return; }  // only the window that holds this frame
    var m = ev.data;
    if (!m || typeof m !== 'object' || m.jsonrpc !== '2.0') { return; }
    if (typeof m.method === 'string') {
      if (m.id !== undefined && m.id !== null) {  // a request to us: answer it, never act on it
        if (m.method === 'ui/resource-teardown' || m.method === 'ping') { send({ id: m.id, result: {} }); }
        else { send({ id: m.id, error: { code: -32601, message: 'Method not found' } }); }
      } else if (m.method === 'ui/notifications/tool-result') {
        if (ready) { mount(m.params); } else { queued = m.params; }
      }
      return;  // tool input, host context and every other notification: nothing to do
    }
    if (m.id !== undefined && Object.prototype.hasOwnProperty.call(waiting, m.id) && ('result' in m || 'error' in m)) {
      var done = waiting[m.id]; delete waiting[m.id]; done(m);
    }
  });

  /* ---------- what is drawn ---------- */
  // Links are made inert before any node is built: every `h` (where a place in the code would link to) is null, and an `href`
  // stays only when it is a same-document #id. Nothing else about the data changes.
  function inert(node, depth) {
    if (depth > 40) { return null; }
    if (Array.isArray(node)) { return node.map(function (v) { return inert(v, depth + 1); }); }
    if (node && typeof node === 'object') {
      var out = {};
      Object.keys(node).forEach(function (k) {
        if (k === '__proto__') { return; }
        if (k === 'h') { out[k] = null; }
        else if (k === 'href') { if (typeof node[k] === 'string' && SAFE_HREF.test(node[k])) { out[k] = node[k]; } }
        else { out[k] = inert(node[k], depth + 1); }
      });
      return out;
    }
    return node;
  }
  function deadLinks() {  // belt and braces: whatever anchor now stands in the page and is not a same-page #id loses its href
    var as = app.querySelectorAll ? app.querySelectorAll('a') : [];
    for (var i = 0; i < as.length; i++) {
      var h = as[i].getAttribute('href');
      if (h !== null && !SAFE_HREF.test(h)) { as[i].removeAttribute('href'); }
    }
  }
  // Nothing in this page goes anywhere when pressed: a link is stopped before the page, or the viewer, hears of it.
  function stopLinks(ev) {
    for (var n = ev.target; n; n = n.parentNode) {
      if (n.getAttribute && /^a$/i.test(n.tagName || '') && n.getAttribute('href') !== null) {
        ev.preventDefault(); ev.stopPropagation();
        return;
      }
    }
  }
  document.addEventListener('click', stopLinks, true);
  document.addEventListener('auxclick', stopLinks, true);

  /* ---------- the finding's words ---------- */
  // The words of the card stand above the drawing as the page's own text, at its own size, never inside the drawing, where they
  // would shrink with it. Every word is set with textContent; a place in the code is plain text, never a link.
  var HEX = /^#[0-9A-Fa-f]{6}$/;
  function make(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined) { n.textContent = text; }
    return n;
  }
  function str(v, max) { return typeof v === 'string' ? v.slice(0, max || 2000) : ''; }
  function section(parent, label, text, cls) {
    text = str(text);
    if (!text) { return; }
    var s = make('section', 'panel-sec' + (cls ? ' ' + cls : ''));
    s.appendChild(make('h3', 'panel-h', label)); s.appendChild(make('p', 'panel-p', text));
    parent.appendChild(s);
  }
  function fold(parent, label, rows) {  // a folded block of (name, words) rows
    rows = rows.filter(function (r) { return r[1]; });
    if (!rows.length) { return; }
    var d = make('details', 'panel-fold'), dl = make('dl', 'panel-dl');
    d.appendChild(make('summary', 'panel-sum', label));
    rows.forEach(function (r) { dl.appendChild(make('dt', 'panel-dt', r[0])); dl.appendChild(make('dd', 'panel-dd', r[1])); });
    d.appendChild(dl); parent.appendChild(d);
  }
  function cardBox(card) {
    var box = make('article', 'panel-card'), top = make('div', 'panel-top'), t = card.tech && typeof card.tech === 'object' ? card.tech : {};
    var pill = make('span', 'panel-pill', str(card.sevLabel, 40));
    if (typeof card.sevColour === 'string' && HEX.test(card.sevColour)) { pill.setAttribute('style', 'background:' + card.sevColour); }
    top.appendChild(pill);
    if (card.n) { top.appendChild(make('span', 'panel-issue', 'Issue ' + String(card.n).slice(0, 8) + '.')); }
    box.appendChild(top);
    box.appendChild(make('h2', 'panel-title', str(card.title, 400)));
    section(box, 'Summary', card.summary); section(box, 'Why it matters', card.why); section(box, 'If it is not fixed', card.impact);
    var where = Array.isArray(card.where) ? card.where.slice(0, 12).filter(function (w) { return w && typeof w.t === 'string'; }) : [];
    if (where.length) {
      var ws = make('section', 'panel-sec'), ul = make('ul', 'panel-where');
      ws.appendChild(make('h3', 'panel-h', 'Where in the code'));
      where.forEach(function (w) { ul.appendChild(make('li', 'panel-code', w.t.slice(0, 300))); });
      ws.appendChild(ul); box.appendChild(ws);
    }
    section(box, 'What to do', card.todo, 'panel-todo'); section(box, 'How sure we are', card.sure);
    fold(box, 'Technical detail', [
      ['Check', (str(t.check, 100) + (t.id ? ' · ' + str(t.id, 100) : '')).trim()],
      ['Machine', t.machine && typeof t.machine === 'object' ? str(t.machine.t, 200) : ''],
      ['What the tool said', str(t.said)], ['Path', str(t.path)], ['Suggested fix', str(t.suggestion)], ['Verifier’s ruling', str(t.ruling)]]);
    var terms = Array.isArray(card.terms) ? card.terms.slice(0, 12).filter(function (x) { return x && typeof x === 'object'; }) : [];
    fold(box, 'Words used here', terms.map(function (x) { return [str(x.term, 100), (str(x.meaning, 600) + ' ' + str(x.here, 600)).trim()]; }));
    return box;
  }

  function mount(result) {
    var sc = result && typeof result === 'object' ? result.structuredContent : null;
    if (!sc || typeof sc !== 'object') { say('No drawing was sent.'); report(); return; }
    var parts = Array.isArray(sc.parts) ? sc.parts.slice(0, MAX_PARTS) : [];
    var size = 0;
    try { size = JSON.stringify(parts).length; } catch (err) { size = MAX_CHARS + 1; }
    if (!sc.drawing || !parts.length || size > MAX_CHARS) {
      say(typeof sc.reason === 'string' && sc.reason ? sc.reason.slice(0, 300) : 'No drawing for this finding.');
      report(); return;
    }
    app.textContent = '';
    var drawn = 0;
    parts.forEach(function (p) {
      var data = p && typeof p === 'object' ? inert(p.data, 0) : null;
      if (!data || !Array.isArray(data.states) || !Array.isArray(data.edges)) { return; }
      var fig = document.createElement('figure'); fig.className = 'panel-fig';
      if (drawn === 0 && data.card && typeof data.card === 'object') { fig.appendChild(cardBox(data.card)); }
      if (drawn > 0 && typeof data.title === 'string') {
        var cap = document.createElement('p'); cap.className = 'panel-cap'; cap.textContent = 'Another part: ' + data.title.slice(0, 200);
        fig.appendChild(cap);
      }
      var host = document.createElement('div'); host.className = 'smv-host';
      host.setAttribute('data-g', JSON.stringify(data));
      host.setAttribute('data-words-outside', '1');  // the card's words are the page's own text above (cardBox), not drawn inside the drawing
      host.setAttribute('data-fixed-height', '1');  // sized from its width and content, not from this frame's height (which the window sets from our report)
      fig.appendChild(host); app.appendChild(fig);
      drawn++;
      if (window.SMV && typeof window.SMV.ensure === 'function') { window.SMV.ensure(host); }  // the viewer's own start only scans at load
    });
    if (!drawn) { say('The drawing could not be shown.'); }
    deadLinks();
    mounted = true;
    watch();
    report();
  }

  /* ---------- size ---------- */
  // The window sizes this frame from what is reported here. The drawing sizes from its own width (data-fixed-height), never from the
  // frame's height, so the report settles; as a guard, a report is sent only when the height really changed, never above a cap,
  // and never more than a fixed number of times.
  function report() {
    var box = app.getBoundingClientRect ? app.getBoundingClientRect() : { height: 0 };
    // A drawing taken full screen inside this frame (the fallback when the window does not allow real full screen) is fixed to the
    // frame and takes no room in the page, so the page would measure empty and the window would shrink the frame to nothing. The
    // frame is asked for a taller, fixed height for as long as the drawing is full, and the measured height again after.
    var full = app.querySelector ? app.querySelector('.smv-full') : null;
    var h = full ? Math.min(MAX_HEIGHT, FULL_HEIGHT) : Math.min(MAX_HEIGHT, Math.ceil(box.height || 0));
    var w = Math.ceil((document.documentElement && document.documentElement.clientWidth) || 0);
    if (!h || Math.abs(h - lastH) < 2 || sizeSends >= MAX_SIZE_SENDS) { return; }
    lastH = h; sizeSends++;
    notify('ui/notifications/size-changed', { width: w, height: h });
  }
  function later() {
    if (frameQueued) { return; }
    frameQueued = true;
    var go = function () { frameQueued = false; report(); };
    if (window.requestAnimationFrame) { window.requestAnimationFrame(go); } else { setTimeout(go, 16); }
  }
  function watch() {
    if (mounted && window.ResizeObserver && !watch.on) { watch.on = true; new window.ResizeObserver(later).observe(app); }
  }

  /* ---------- start ---------- */
  if (window.parent === window) { say('This panel shows a drawing inside a chat window that supports panels.'); return; }
  say('Waiting for the drawing.');
  var gaveUp = setTimeout(function () {
    if (ready) { return; }
    // A window that never answers may still have sent the result: the drawing needs no answer to be drawn.
    if (queued) { var q = queued; queued = null; mount(q); }
    else { say('The chat window did not answer, so the drawing cannot be shown.'); }
  }, 10000);
  request('ui/initialize', { protocolVersion: PROTOCOL, appCapabilities: {}, clientInfo: { name: 'statemap-drawing', version: String(cfg.version || '1') } }, function (res) {
    clearTimeout(gaveUp);
    if (res.error || !res.result) { say('The chat window did not accept this panel.'); return; }
    ready = true;
    notify('ui/notifications/initialized', {});
    if (queued) { var q = queued; queued = null; mount(q); }
  });
})();
