import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createDockVisibility } = require('../../macOS/dock-visibility.js');

function fixture() {
  const calls = [];
  const handlers = {};
  const makeWin = ({ focusable = true } = {}) => {
    const w = { visible: true, destroyed: false, isDestroyed: () => w.destroyed, isFocusable: () => focusable, isVisible: () => w.visible, isMinimized: () => false, on: () => {} };
    return w;
  };
  const win = makeWin();
  const windows = [win];
  const app = {
    on: (name, fn) => { handlers[name] = fn; },
    dock: { show: () => { calls.push('show'); return Promise.resolve(); }, hide: () => calls.push('hide') },
  };
  let repaints = 0;
  const dv = createDockVisibility({ app, BrowserWindow: { getAllWindows: () => windows }, platform: 'darwin', onShown: () => { repaints += 1; } });
  return { dv, win, windows, makeWin, calls, repaints: () => repaints };
}

test('every show re-paints the icon once it finishes; closing all windows hides the Dock icon', async () => {
  const f = fixture();
  f.dv.refresh();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(f.calls, ['show']);
  assert.equal(f.repaints(), 1);
  f.win.destroyed = true;
  f.windows.length = 0;
  f.dv.refresh();
  f.windows.push(f.makeWin());
  f.dv.refresh();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(f.calls, ['show', 'hide', 'show']);
  assert.equal(f.repaints(), 2);
});

test('hiding the app (Cmd-H) keeps the Dock icon and Cmd-Tab presence while a focusable window stays open (#3679)', async () => {
  const f = fixture();
  f.dv.refresh();
  await new Promise((r) => setImmediate(r));
  f.win.visible = false;
  f.dv.refresh();
  assert.deepEqual(f.calls, ['show']);
  f.win.destroyed = true;
  f.windows.splice(0, f.windows.length, f.makeWin({ focusable: false }));
  f.dv.refresh();
  assert.deepEqual(f.calls, ['show', 'hide']);
});
