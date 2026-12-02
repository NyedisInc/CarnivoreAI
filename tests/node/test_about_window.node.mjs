import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { showAboutDialog } = require('../../macOS/about-window.js');

test('about-window validates http(s) before shell.openExternal and denies will-navigate', () => {
  let windowOpenHandler = null;
  const listeners = new Map();
  const opened = [];

  class FakeBrowserWindow {
    constructor() {
      this.webContents = {
        setWindowOpenHandler(fn) {
          windowOpenHandler = fn;
        },
        on(event, fn) {
          listeners.set(event, fn);
        },
      };
    }
    loadURL() {}
    once() {}
    setMenu() {}
    show() {}
  }

  showAboutDialog({
    app: { isPackaged: false, getVersion: () => '1.0.0' },
    BrowserWindow: FakeBrowserWindow,
    shell: { openExternal: (url) => opened.push(url) },
  });

  assert.equal(typeof windowOpenHandler, 'function');
  assert.deepEqual(windowOpenHandler({ url: 'https://github.com/example/repo' }), { action: 'deny' });
  assert.deepEqual(windowOpenHandler({ url: 'http://example.com' }), { action: 'deny' });
  assert.deepEqual(windowOpenHandler({ url: 'file:///etc/passwd' }), { action: 'deny' });
  assert.deepEqual(windowOpenHandler({ url: 'javascript:alert(1)' }), { action: 'deny' });
  assert.deepEqual(windowOpenHandler({ url: 'smb://evil/share' }), { action: 'deny' });
  assert.deepEqual(opened, ['https://github.com/example/repo', 'http://example.com']);

  const onNavigate = listeners.get('will-navigate');
  assert.equal(typeof onNavigate, 'function', 'will-navigate handler must be registered');
  let prevented = false;
  onNavigate({ preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true, 'will-navigate must preventDefault()');
});
