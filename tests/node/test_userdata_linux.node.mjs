import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

test('linux: userData is $XDG_DATA_HOME/Carnivore Menubar, mode 0700, legacy dir untouched', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xdg-ud-'));
  const priorXdg = process.env.XDG_DATA_HOME;
  process.env.XDG_DATA_HOME = root;
  delete process.env.CARNIVORE_KEEP_LEGACY_USERDATA;
  const legacy = path.join(root, 'cloude-code-menubar');
  fs.mkdirSync(legacy);
  const { relocateUserData } = require('../../macOS/userdata-migration.js');
  const calls = [];
  const result = relocateUserData({ setPath: (k, v) => calls.push([k, v]) }, 'linux');
  const want = path.join(root, 'Carnivore Menubar');
  if (priorXdg === undefined) delete process.env.XDG_DATA_HOME; else process.env.XDG_DATA_HOME = priorXdg;
  assert.equal(result.dir, want);
  assert.deepEqual(calls, [['userData', want]]);
  assert.equal(fs.statSync(want).mode & 0o777, 0o700);
  assert.ok(fs.existsSync(legacy), 'no legacy rename on linux');
  fs.rmSync(root, { recursive: true });
});
