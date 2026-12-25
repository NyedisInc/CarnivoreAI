import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const macDir = path.resolve(import.meta.dirname, '../../macOS');
const { wireWebHeap, ENGINE_SWITCHES } = require(path.join(macDir, 'web-heap.js'));

test('the windows get exactly these engine switches, in one js-flags value', () => {
  const set = [];
  wireWebHeap({ commandLine: { appendSwitch: (...args) => set.push(args) } });
  assert.deepEqual(set, [['js-flags', '--heap-growing-percent=50 --max-semi-space-size=16']]);
});

test('main.js hands them over before the app is ready, and nothing else in the shell sets js-flags', () => {
  const main = fs.readFileSync(path.join(macDir, 'main.js'), 'utf8');
  const at = main.indexOf("require('./web-heap').wireWebHeap(app);");
  assert.ok(at > 0 && at < main.indexOf('app.whenReady()'), 'a window reads the switches when its process starts');
  const others = fs.readdirSync(macDir, { recursive: true })
    .filter((f) => f.endsWith('.js') && f !== 'web-heap.js' && !/(^|\/)(node_modules|dist)\//.test(f))
    .filter((f) => /['"]js-flags['"]/.test(fs.readFileSync(path.join(macDir, f), 'utf8')));
  assert.deepEqual(others, [], 'a second js-flags value replaces the first');
});

test('the installed Electron knows every switch', (t) => {
  const pkg = path.join(macDir, 'node_modules', 'electron');
  const exe = fs.existsSync(path.join(pkg, 'path.txt')) && path.join(pkg, 'dist', fs.readFileSync(path.join(pkg, 'path.txt'), 'utf8').trim());
  if (!exe || !fs.existsSync(exe)) return t.skip('no Electron installed in macOS/node_modules');
  const out = spawnSync(exe, ['--v8-options'], { env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' }, encoding: 'utf8', timeout: 30000 });
  if (out.status !== 0) return t.skip(`Electron does not run here: ${out.error?.message || out.stderr.slice(0, 200)}`);
  for (const flag of ENGINE_SWITCHES) {
    const name = flag.split('=')[0];
    assert.match(out.stdout, new RegExp(`^\\s*${name} \\(`, 'm'), `${name} is gone from this Electron: it and every switch after it are dropped until it is replaced`);
  }
  return undefined;
});
