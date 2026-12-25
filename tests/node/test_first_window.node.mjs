import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const macDir = path.join(import.meta.dirname, '..', '..', 'macOS');
const source = fs.readFileSync(path.join(macDir, 'main.js'), 'utf8');
const cut = (from, to) => {
  const start = source.indexOf(from);
  assert.ok(start >= 0, `main.js lost "${from}"`);
  return source.slice(start, source.indexOf(to, start) + to.length);
};
const code = `${cut('const waitForServerHealth =', ';\n')}${cut('const waitForFirstWindow =', ';\n')}${cut('function openWindowForThisLaunch() {', '\n}\n')}
return { openWindowForThisLaunch, waitForServerHealth, waitForFirstWindow, quit: (v) => { systemQuit = v; } };`;

function launch(t, { upAt = Infinity, argv = [], windowAtLogin = true } = {}) {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 0 });
  t.after(() => mock.timers.reset());
  const w = { opens: 0, restores: 0, asked: [], open: false, log: [] };
  const serverManager = {
    startBlockedReason: null, startBlockedByGuard: null, quitting: false, getState: () => 'starting', getCachedHealth: () => null,
    getHealth: async () => { w.asked.push(Date.now()); return Date.now() >= upAt ? { status: 'healthy' } : null; },
  };
  const appWindow = { isOpen: () => w.open, open: () => { w.opens += 1; w.open = true; return true; }, restore: () => { w.restores += 1; } };
  const names = {
    ...require(path.join(macDir, 'first-window.js')), serverManager, appWindow, systemQuit: false,
    lifecycle: require(path.join(macDir, 'app-lifecycle-policy.js')), app: { getPath: () => '' }, launchAgentInstaller: {}, process: { argv },
    loginItems: { readLogin: () => ({ window: windowAtLogin, launchWindow: windowAtLogin }) }, rebindDeps: () => ({}),
    rebindAfterPair: { settleBeforeFirstWindow: async () => {} }, console: { log: (m) => w.log.push(m), warn: (m) => w.log.push(m) },
  };
  const main = new Function(...Object.keys(names), code)(...Object.values(names));
  const run = async (ms) => {
    for (let at = 0; at < ms; at += 50) {
      for (let i = 0; i < 4; i += 1) await new Promise((r) => setImmediate(r));
      mock.timers.tick(50);
    }
    for (let i = 0; i < 8; i += 1) await new Promise((r) => setImmediate(r));
  };
  return { w, serverManager, main, run };
}

test('a server that answers after 40 s still gets its window, once, and is asked once a second after 30 s', async (t) => {
  const { w, main, run } = launch(t, { upAt: 40000 });
  main.openWindowForThisLaunch();
  await run(39000);
  assert.equal(w.opens, 0);
  await run(4000);
  assert.deepEqual([w.opens, w.restores], [1, 1]);
  assert.ok(w.log.includes('[launch] window opened at launch'));
  const late = w.asked.filter((at) => at > 30500);
  assert.ok(late.length >= 9 && late.length <= 12, `asked ${late.length} times after 30 s`);
  await run(5000);
  assert.equal(w.opens, 1);
});

test('the bounded wait keeps its 30 s for the callers that need an answer', async (t) => {
  const { main, run } = launch(t);
  let answer = null;
  main.waitForServerHealth().then((up) => { answer = up; });
  await run(29000);
  assert.equal(answer, null);
  await run(2000);
  assert.equal(answer, false);
});

test('a refused start ends the wait, also when the refusal is over before the server answers', async (t) => {
  const { w, serverManager, main, run } = launch(t, { upAt: 40000 });
  main.openWindowForThisLaunch();
  await run(33000);
  serverManager.startBlockedReason = 'holder-not_yours';
  await run(5000);
  serverManager.startBlockedReason = null;
  await run(5000);
  assert.equal(w.opens, 0);
});

test('a refusal by the window guard and a quit that is called off only hold the window', async (t) => {
  const { w, serverManager, main, run } = launch(t, { upAt: 0 });
  serverManager.startBlockedReason = serverManager.startBlockedByGuard = 'holder-unknown';
  main.waitForFirstWindow().then((up) => { if (up) w.opens += 1; });
  await run(3000);
  assert.equal(w.opens, 0);
  serverManager.startBlockedReason = serverManager.startBlockedByGuard = null;
  serverManager.quitting = true;
  await run(3000);
  main.quit(true);
  serverManager.quitting = false;
  await run(3000);
  assert.equal(w.opens, 0);
  main.quit(false);
  await run(1000);
  assert.equal(w.opens, 1);
});

test('a window the owner opened is not opened twice, and one he closed again stays closed', async (t) => {
  const kept = launch(t, { upAt: 40000 });
  kept.main.openWindowForThisLaunch();
  await kept.run(10000);
  kept.w.open = true;
  await kept.run(33000);
  assert.deepEqual([kept.w.opens, kept.w.restores], [0, 1]);
  mock.timers.reset();
  const closed = launch(t, { upAt: 40000 });
  closed.main.openWindowForThisLaunch();
  await closed.run(10000);
  closed.w.open = true;
  await closed.run(2000);
  closed.w.open = false;
  await closed.run(33000);
  assert.equal(closed.w.opens, 0);
});

test('a login start with the window setting off asks nothing and opens nothing', async (t) => {
  const { LOGIN_LAUNCH_ARG } = require(path.join(macDir, 'app-lifecycle-policy.js'));
  const { w, main, run } = launch(t, { upAt: 0, argv: [LOGIN_LAUNCH_ARG], windowAtLogin: false });
  main.openWindowForThisLaunch();
  await run(3000);
  assert.deepEqual([w.opens, w.asked.length], [0, 0]);
});

test('the first-run setup window waits the same way', () => {
  assert.match(source, /maybeAutoOpenFirstRun\(\{ serverManager, appWindow, waitForServerHealth: waitForFirstWindow,/);
});
