import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { wireWebCache, FILE } = require('../../macOS/web-cache.js');

function start(dir, version) {
  const switches = {};
  let handler = null;
  wireWebCache({
    commandLine: { appendSwitch: (name, value) => { switches[name] = value; } },
    on: (name, fn) => { if (name === 'session-created') handler = fn; },
    getVersion: () => version,
    getPath: () => dir,
  });
  return {
    switches,
    async open(name, { persistent = true, fail = false } = {}) {
      const calls = [];
      const session = new Proxy({ storagePath: persistent ? path.join(dir, 'Partitions', name) : null }, {
        get: (target, key) => {
          if (key === 'storagePath') return target.storagePath;
          if (key === 'isPersistent') return () => persistent;
          return async () => { calls.push(String(key)); if (fail) throw new Error('busy'); };
        },
      });
      await handler(session);
      return calls;
    },
  };
}

test('each saved partition is cleared once per version, its http cache alone', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'web-cache-'));
  try {
    const first = start(dir, '1.0.0');
    assert.deepEqual(first.switches, { 'disk-cache-size': '209715200' });
    assert.deepEqual(await first.open('a'), ['clearCache']);
    assert.deepEqual(await first.open('b'), ['clearCache']);
    assert.deepEqual(await first.open('memory', { persistent: false }), []);

    const again = start(dir, '1.0.0');
    assert.deepEqual(await again.open('a'), []);
    assert.deepEqual(await again.open('b'), []);

    const updated = start(dir, '1.0.1');
    assert.deepEqual(await updated.open('a', { fail: true }), ['clearCache']);
    assert.deepEqual(await start(dir, '1.0.1').open('a'), ['clearCache']);
    assert.deepEqual(await start(dir, '1.0.1').open('a'), []);

    fs.writeFileSync(path.join(dir, FILE), '{"version"');
    assert.deepEqual(await start(dir, '1.0.1').open('a'), ['clearCache']);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
