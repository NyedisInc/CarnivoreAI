import assert from 'node:assert/strict';
import path from 'node:path';
import Module from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const macDir = path.join(root, 'macOS');
const require = Module.createRequire(path.join(macDir, 'x.js'));
const policy = require(path.join(macDir, 'app-lifecycle-policy.js'));

const queue = [];
/** Queue one named case; they run in order at the end. */
function t(name, fn) { queue.push([name, fn]); }

t('a plain Cmd-Q or Dock Quit (no deliberate flag) is held back and only hides the app', () => {
  assert.deepEqual(policy.quitGateDecision({ realQuit: false, systemQuit: false }), { allowQuit: false, hideApp: true });
});

t('the tray Quit, Quit and Stop Engine and the app update install (realQuit) really quit', () => {
  assert.deepEqual(policy.quitGateDecision({ realQuit: true, systemQuit: false }), { allowQuit: true, hideApp: false });
});

t('a system quit (logout, shutdown, SIGTERM, failed first run, update install) really quits', () => {
  assert.deepEqual(policy.quitGateDecision({ realQuit: false, systemQuit: true }), { allowQuit: true, hideApp: false });
});

t('the Dock icon shows only while a window is on screen or minimized', () => {
  assert.equal(policy.dockVisibilityDecision({ presentWindows: 0 }), 'hide');
  assert.equal(policy.dockVisibilityDecision({ presentWindows: 1 }), 'show');
  assert.equal(policy.dockVisibilityDecision({ presentWindows: 3 }), 'show');
});

t('the gate: Cmd-Q is cancelled and hides everything; the tray Quit and a system quit pass untouched', () => {
  const { createQuitGate } = require(path.join(macDir, 'quit-gate.js'));
  const calls = { quit: 0, hidden: 0, onQuit: 0 };
  let system = false;
  const gate = createQuitGate({ app: { quit: () => { calls.quit++; } }, appWindow: { setQuitting() {} }, dockVisibility: { hideAll: () => { calls.hidden++; } },
    isSystemQuit: () => system, setSystemQuit: () => { system = true; }, setQuitIntent() {}, onQuit: () => { calls.onQuit++; }, platform: 'darwin' });
  let prevented = 0;
  const event = { preventDefault: () => { prevented++; } };
  gate.onBeforeQuit(event);
  assert.deepEqual([prevented, calls.hidden, calls.onQuit, gate.isHeld()], [1, 1, 0, true]);
  gate.requestRealQuit();
  gate.onBeforeQuit(event);
  assert.deepEqual([prevented, calls.quit, calls.onQuit, gate.isHeld()], [1, 1, 1, false]);
  gate.cancelRealQuit();
  gate.onBeforeQuit(event);
  assert.equal(prevented, 2);
  gate.quitWithoutNotice();
  gate.onBeforeQuit(event);
  assert.deepEqual([prevented, gate.isHeld()], [2, false]);
});

t('the gate on linux lets a plain quit through and hides nothing (no tray host can leave an invisible process, DAR 8)', () => {
  const { createQuitGate } = require(path.join(macDir, 'quit-gate.js'));
  const calls = { hidden: 0, onQuit: 0 };
  const gate = createQuitGate({ app: { quit() {} }, appWindow: { setQuitting() {} }, dockVisibility: { hideAll: () => { calls.hidden++; } },
    isSystemQuit: () => false, setSystemQuit() {}, setQuitIntent() {}, onQuit: () => { calls.onQuit++; }, platform: 'linux' });
  let prevented = 0;
  gate.onBeforeQuit({ preventDefault: () => { prevented++; } });
  assert.deepEqual([prevented, calls.hidden, calls.onQuit, gate.isHeld()], [0, 0, 1, false]);
});

for (const [name, fn] of queue) {
  await fn();
  console.log(`ok - ${name}`);
}
console.log(`${queue.length} passed`);
