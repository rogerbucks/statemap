/* Drives a headless Chrome over DevTools (node 22+, no packages): shared by browser_check.js and browser_sizes.js. */
'use strict';
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chrome = process.env.SM_CHROME || process.argv[2];

async function launch() {
  const port = 9300 + Math.floor(Math.random() * 600);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'statemap-chrome-'));
  const proc = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--remote-debugging-port=' + port,
    '--user-data-dir=' + dir, 'about:blank'], { stdio: 'ignore' });
  let info = null;
  for (let i = 0; i < 100 && !info; i++) {
    try { info = await (await fetch('http://127.0.0.1:' + port + '/json/version')).json(); } catch (e) { await new Promise(r => setTimeout(r, 150)); }
  }
  if (!info) { proc.kill(); throw new Error('chrome did not start'); }
  const ws = new WebSocket(info.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r));
  let id = 0;
  const pending = {};
  const listeners = [];
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending[m.id]) { const p = pending[m.id]; delete pending[m.id]; if (m.error) { p.rej(new Error(JSON.stringify(m.error))); } else { p.res(m.result); } }
    else { listeners.forEach(l => l(m)); }
  });
  const send = (method, params, sessionId) => new Promise((res, rej) => { const i = ++id; pending[i] = { res, rej }; ws.send(JSON.stringify({ id: i, method, params: params || {}, sessionId })); });
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
  const s = (m, p) => send(m, p, sessionId);
  await s('Page.enable'); await s('Runtime.enable');
  const errors = [];
  // A sandboxed frame the top page cannot reach into may run in a process of its own: it is then a target of its own, and is
  // driven through the session it is attached with.
  const frames = [];
  await s('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
  listeners.push(m => {
    if (m.sessionId === sessionId && m.method === 'Target.attachedToTarget' && m.params.targetInfo.type === 'iframe') {
      frames.push(m.params.sessionId);
      send('Runtime.enable', {}, m.params.sessionId).catch(() => {});
    }
    if (m.method === 'Target.detachedFromTarget') {
      const i = frames.indexOf(m.params.sessionId);
      if (i >= 0) { frames.splice(i, 1); }
    }
  });
  listeners.push(m => {
    if ((m.sessionId === sessionId || frames.indexOf(m.sessionId) >= 0) && m.method === 'Runtime.exceptionThrown') { errors.push(m.params.exceptionDetails.text + ' ' + JSON.stringify(m.params.exceptionDetails.exception || {}).slice(0, 200)); }
  });
  const page = {
    errors,
    size: (w, h) => s('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false }),
    media: m => s('Emulation.setEmulatedMedia', { media: m }),
    sleep: ms => new Promise(r => setTimeout(r, ms)),
    async eval(expr) {
      const r = await s('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) { throw new Error(r.exceptionDetails.exception ? r.exceptionDetails.exception.description : r.exceptionDetails.text); }
      return r.result.value;
    },
    // Runs a script inside the page's sandboxed iframe, when that frame is a target of its own.
    async evalInFrame(expr) {
      const fs = frames[frames.length - 1];
      if (!fs) { throw new Error('the page holds no frame of its own to drive'); }
      const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }, fs);
      if (r.exceptionDetails) { throw new Error(r.exceptionDetails.exception ? r.exceptionDetails.exception.description : r.exceptionDetails.text); }
      return r.result.value;
    },
    async goto(url) {
      await s('Page.navigate', { url });
      for (let i = 0; i < 150; i++) {  // the new document, not the blank one it replaces
        await page.sleep(100);
        if (await page.eval("location.href.indexOf('file:') === 0 && document.readyState === 'complete'")) { break; }
      }
    },
  };
  return { page, close: async () => { try { await send('Browser.close'); } catch (e) { /* already gone */ } proc.kill(); } };
}

module.exports = { launch };
