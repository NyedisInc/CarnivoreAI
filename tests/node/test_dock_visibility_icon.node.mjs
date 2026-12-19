import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createDockVisibility } = require('../../macOS/dock-visibility.js');

function fixture() {
  const calls = [];
  const handlers = {};
  const win = { visible: true, isDestroyed: () => false, isFocusable: () => true, isVisible: () => win.visible, isMinimized: () => false, on: () => {} };
  const app = {
    on: (name, fn) => { handlers[name] = fn; },
    dock: { show: () => { calls.push('show'); return Promise.resolve(); }, hide: () => calls.push('hide') },
  };
  let repaints = 0;
  const dv = createDockVisibility({ app, BrowserWindow: { getAllWindows: () => [win] }, platform: 'darwin', onShown: () => { repaints += 1; } });
  return { dv, win, calls, repaints: () => repaints };
}

test('every show re-paints the icon once it finishes; a hide does not', async () => {
  const f = fixture();
  f.dv.refresh();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(f.calls, ['show']);
  assert.equal(f.repaints(), 1);
  f.win.visible = false;
  f.dv.refresh();
  f.win.visible = true;
  f.dv.refresh();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(f.calls, ['show', 'hide', 'show']);
  assert.equal(f.repaints(), 2);
});
