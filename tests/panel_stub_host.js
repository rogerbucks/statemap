/* A stub chat window for the results panel (tests/test_mcp_panel.py). Usage: node panel_stub_host.js <resource.html> <tool-result.json>
   It loads the HTML resource the server served, runs the panel's own scripts against a fake page (the drawing component is a
   recorder here: the real one is driven by the browser test), plays the chat window's side of the handshake, and prints what
   the panel sent and what it did, as JSON. No packages. */
'use strict';
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');
const toolResult = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

function scripts() {  // the page's script elements, in order: the panel's settings, the drawing component, the bootstrap
  const found = [];
  const re = /<script([^>]*)>([\s\S]*?)<\/script>/g;
  let m;
  while ((m = re.exec(html))) { found.push({ attrs: m[1], text: m[2] }); }
  return found;
}
const parts = scripts();
const config = parts.find(s => /application\/json/.test(s.attrs)).text;
const viewer = parts.filter(s => !/application\/json/.test(s.attrs))[0].text;
const boot = parts.filter(s => !/application\/json/.test(s.attrs))[1].text;

function El(tag) {
  this.tagName = String(tag).toUpperCase(); this.attrs = {}; this.children = []; this.parentNode = null; this.own = '';
  this.className = ''; this.height = 420;
}
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.appendChild = function (c) { c.parentNode = this; this.children.push(c); return c; };
El.prototype.walk = function (fn) { this.children.forEach(c => { fn(c); c.walk(fn); }); };
El.prototype.querySelectorAll = function (sel) { const out = []; this.walk(c => { if (sel === 'a' && c.tagName === 'A') { out.push(c); } }); return out; };
El.prototype.getBoundingClientRect = function () { return { height: this.height }; };
Object.defineProperty(El.prototype, 'textContent', {
  get() { return this.own + this.children.map(c => c.textContent).join(''); },
  set(v) { this.own = String(v); this.children = []; }
});

function run(scenario) {
  const sent = [], enters = [], listeners = {}, docListeners = {}, observers = [];
  const host = { postMessage(msg, origin) { sent.push({ msg: JSON.parse(JSON.stringify(msg)), origin }); } };
  const app = new El('main');
  const els = { 'sm-app': app, 'sm-panel': { textContent: config } };
  const timers = [], frames = [];
  const win = {
    parent: scenario.alone ? null : host,
    SMV: scenario.noViewer ? undefined : { ensure(h) { enters.push(h); if (scenario.viewerAnchor) { const a = new El('a'); a.setAttribute('href', 'javascript:globalThis.PWNED=1'); h.appendChild(a); } } },
    addEventListener(t, fn) { (listeners[t] = listeners[t] || []).push(fn); },
    requestAnimationFrame(fn) { frames.push(fn); },
    ResizeObserver: scenario.observer ? function (cb) { observers.push(cb); this.observe = function () {}; } : undefined
  };
  if (scenario.alone) { win.parent = win; }
  Object.defineProperty(win, 'localStorage', { configurable: true, get() { throw new Error('SecurityError'); } });  // a sandboxed frame
  const doc = {
    getElementById: id => els[id], createElement: t => new El(t), documentElement: { clientWidth: 640 },
    addEventListener(t, fn, cap) { (docListeners[t] = docListeners[t] || []).push({ fn, cap: !!cap }); }
  };
  const setT = fn => { timers.push(fn); return timers.length; };
  const fn = new Function('window', 'document', 'setTimeout', 'clearTimeout', boot);
  fn(win, doc, setT, () => {});
  const api = {
    deliver(msg, from) { (listeners.message || []).forEach(l => l({ source: from === undefined ? host : from, data: msg })); },
    flush() { while (frames.length) { frames.shift()(); } },
    click(target) {
      const ev = { target, prevented: false, stopped: false, preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; } };
      (docListeners.click || []).filter(l => l.cap).forEach(l => l.fn(ev));
      return ev;
    },
    sent, enters, app, win, observers, docListeners, host, timers
  };
  return api;
}

const reply = (id) => ({ jsonrpc: '2.0', id, result: { protocolVersion: '2026-01-26', hostCapabilities: {}, hostInfo: { name: 'stub', version: '1' }, hostContext: { theme: 'dark' } } });
const result = (sc) => ({ jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: { content: [{ type: 'text', text: 'summary' }], structuredContent: sc } });
const methods = p => p.sent.map(s => s.msg.method || ('response:' + (s.msg.error ? 'error' : 'result')));
const out = {};

// A. The handshake, a tool result with hostile links, then what the window may ask of the panel.
{
  const p = run({ viewerAnchor: true });
  out.first = p.sent.map(s => s.msg);
  out.firstOrigin = p.sent.map(s => s.origin);
  p.deliver({ jsonrpc: '2.0', method: 'ui/notifications/tool-input', params: { arguments: {} } });
  const early = p.sent.length;
  p.deliver(reply(out.first[0].id));
  p.deliver({ jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: { theme: 'light' } });
  p.deliver(result(toolResult));
  p.flush();
  out.methodsA = methods(p);
  out.sentBeforeReply = early;
  out.mounted = p.enters.map(h => h.getAttribute('data-g'));
  out.hostClasses = p.enters.map(h => h.className);
  out.fixedHeights = p.enters.map(h => h.getAttribute('data-fixed-height'));
  out.storage = (() => { try { return p.win.localStorage.getItem('x'); } catch (e) { return 'threw'; } })();
  out.size = p.sent.filter(s => s.msg.method === 'ui/notifications/size-changed').map(s => s.msg.params);
  let anchors = [];
  p.app.walk(c => { if (c.tagName === 'A') { anchors.push(c.getAttribute('href')); } });
  out.anchorsLeft = anchors;  // the viewer's own anchor with a javascript: href was made dead
  // answers to what the window asks
  const before = p.sent.length;
  p.deliver({ jsonrpc: '2.0', id: 'td', method: 'ui/resource-teardown', params: { reason: 'done' } });
  p.deliver({ jsonrpc: '2.0', id: 7, method: 'ping' });
  p.deliver({ jsonrpc: '2.0', id: 8, method: 'tools/call', params: { name: 'list_bundles' } });
  p.deliver({ jsonrpc: '2.0', id: 9, method: 'ui/open-link', params: { url: 'https://example.org/' } });
  out.answers = p.sent.slice(before).map(s => s.msg);
  // a message from anywhere but the window that holds the frame is ignored
  const n = p.sent.length, mounts = p.enters.length;
  p.deliver(result(toolResult), { postMessage() {} });
  p.deliver({ jsonrpc: '2.0', id: 11, method: 'ping' }, { postMessage() {} });
  out.strangerChanged = p.sent.length !== n || p.enters.length !== mounts;
  // links: the page stops every anchor press before it goes anywhere
  globalThis.PWNED = undefined;
  const mk = (href, depth) => { const a = new El('a'); a.setAttribute('href', href); let t = a; for (let i = 0; i < depth; i++) { const c = new El('text'); a.appendChild(c); t = c; } return t; };
  out.clicks = ['javascript:globalThis.PWNED=1', 'data:text/html,<script>globalThis.PWNED=2<\/script>', 'https://example.org/', '#m-x', 'JaVaScRiPt:globalThis.PWNED=3']
    .map(h => { const ev = p.click(mk(h, 1)); return { href: h, prevented: ev.prevented, stopped: ev.stopped }; });
  out.pwned = globalThis.PWNED === undefined ? null : globalThis.PWNED;
  out.clickCapture = (p.docListeners.click || []).every(l => l.cap);
}

// B. A result that arrives before the window has answered is held, then drawn.
{
  const p = run({});
  p.deliver(result(toolResult));
  out.heldMounts = p.enters.length;
  p.deliver(reply(p.sent[0].msg.id));
  p.flush();
  out.methodsB = methods(p);
  out.afterMounts = p.enters.length;
}

// C. A finding with no drawing: the reason is shown, nothing is built.
{
  const p = run({});
  p.deliver(reply(p.sent[0].msg.id));
  p.deliver(result({ notice: 'n', bundle: 'b', id: 'F-1', drawing: false, reason: 'Drawing out of date; re-run render.' }));
  p.flush();
  out.noDrawing = { built: p.enters.length, text: p.app.textContent, methods: methods(p) };
}

// D. The size is never reported in a loop.
{
  const p = run({ observer: true });
  p.deliver(reply(p.sent[0].msg.id));
  p.deliver(result(toolResult));
  p.flush();
  for (let i = 0; i < 200; i++) { p.app.height = 500 + i * 40; p.observers.forEach(cb => cb()); p.flush(); }
  const sizes = p.sent.filter(s => s.msg.method === 'ui/notifications/size-changed').map(s => s.msg.params.height);
  out.loop = { count: sizes.length, max: Math.max.apply(null, sizes), methods: Array.from(new Set(methods(p))).sort() };
}

// E. Opened outside any window, or with no result: nothing is sent.
{
  const p = run({ alone: true });
  out.alone = { sent: p.sent.length, text: p.app.textContent };
  const q = run({});
  q.timers.forEach(f => f());  // the wait for the window runs out
  out.timedOut = q.app.textContent;
}

// G. A window that sends the result but never answers the handshake: when the wait runs out the drawing is drawn all the same.
{
  const p = run({});
  p.deliver(result(toolResult));
  p.timers.forEach(f => f());
  out.lateMounts = p.enters.length;
  out.lateText = p.app.textContent;
}

// F. The bootstrap never builds markup or opens anything.
out.bootText = { usesInnerHTML: /innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function/.test(boot),
                 methodsNamed: Array.from(new Set((boot.match(/'(ui\/[a-z\/-]+|tools\/call)'/g) || []))).sort(),
                 viewerInResource: viewer.length > 1000, viewerIsCalled: /SMV\.ensure/.test(boot) };
process.stdout.write(JSON.stringify(out));
