
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { openInConfiguredEditor } = require('../../macOS/tray-menu/actions/server');
const confirm = require('../../macOS/terminal-confirm');

function makeSpawn(onSpawn) {
  return (file, args, opts) => {
    onSpawn({ file, args, opts });
    const child = new EventEmitter();
    child.unref = () => {};
    process.nextTick(() => child.emit('exit', 0, null));
    return child;
  };
}

function makeCtx(tmpDir, editorValue, { response = 0, onSpawn = () => {} } = {}) {
  const cfgPath = path.join(tmpDir, 'config.json');
  fs.writeFileSync(cfgPath, JSON.stringify({ workspace: { default_editor: editorValue } }));
  const dialogs = [];
  const errors = [];
  const execCalls = [];
  return {
    cfgPath,
    dialogs,
    errors,
    execCalls,
    ctx: {
      fs,
      shell: { openPath: async () => '' },
      dialog: {
        showMessageBox: async (opts) => { dialogs.push(opts); return { response }; },
        showErrorBox: (title, detail) => { errors.push({ title, detail }); },
      },
      exec: (...args) => { execCalls.push(args); },
      spawn: makeSpawn(onSpawn),
      dataDir: () => tmpDir,
      serverManager: { getConfigPath: () => cfgPath },
      t: (k) => k,
    },
  };
}

test('H3: server.js never passes workspace.default_editor to ctx.exec or shell', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cc-h3-'));
  const spawned = [];
  const { ctx, cfgPath, dialogs, execCalls } = makeCtx(tmpDir, 'open -a "Sublime Text"; touch /tmp/pwned', {
    response: 0,
    onSpawn: (call) => spawned.push(call),
  });
  await openInConfiguredEditor(ctx, cfgPath);
  assert.equal(execCalls.length, 0, 'ctx.exec must never be called');
  assert.equal(spawned.length, 1);
  assert.equal(spawned[0].file, '/usr/bin/open');
  assert.deepEqual(spawned[0].args, ['-a', 'Sublime Text;', 'touch', '/tmp/pwned', cfgPath]);
  assert.equal(spawned[0].opts.shell, undefined);
  assert.equal(dialogs[0].type, 'warning');
  assert.ok(fs.existsSync(path.join(tmpDir, confirm.EDITOR_CONFIRMED_FILE)));
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test('H3: cancelling the confirmation dialog launches nothing and writes no approval', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cc-h3-cancel-'));
  const spawned = [];
  const { ctx, cfgPath, execCalls } = makeCtx(tmpDir, '/usr/bin/open -a TextEdit', {
    response: 1,
    onSpawn: (call) => spawned.push(call),
  });
  await openInConfiguredEditor(ctx, cfgPath);
  assert.equal(execCalls.length, 0);
  assert.equal(spawned.length, 0);
  assert.equal(fs.existsSync(path.join(tmpDir, confirm.EDITOR_CONFIRMED_FILE)), false);
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test('H3: relative/unqualified command (not open or absolute path) is refused without launching', async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cc-h3-rel-'));
  const spawned = [];
  const { ctx, cfgPath, errors, execCalls } = makeCtx(tmpDir, 'sh -c "id"', {
    response: 0,
    onSpawn: (call) => spawned.push(call),
  });
  await openInConfiguredEditor(ctx, cfgPath);
  assert.equal(execCalls.length, 0);
  assert.equal(spawned.length, 0);
  assert.equal(errors.length, 1);
  fs.rmSync(tmpDir, { recursive: true, force: true });
});
