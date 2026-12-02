import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import path from 'node:path';
import Module from 'node:module';
import { fileURLToPath } from 'node:url';

const macDir = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'macOS');
const require = Module.createRequire(path.join(macDir, 'x.js'));
const feed = require(path.join(macDir, 'linux-update-feed.js'));
const A = require(path.join(macDir, 'auto-update.js'));

const queue = [];
/** Queue one named case; they run in order at the end. */
function t(name, fn) { queue.push([name, fn]); }

function makeKey() {
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');
  const raw = publicKey.export({ format: 'der', type: 'spki' }).subarray(-32);
  const keyId = crypto.randomBytes(8);
  const pubLine = Buffer.concat([Buffer.from('Ed'), keyId, raw]).toString('base64');
  const sign = (message, algo = 'Ed', trusted = 'timestamp:1') => {
    const sig = crypto.sign(null, message, privateKey);
    const global = crypto.sign(null, Buffer.concat([sig, Buffer.from(trusted)]), privateKey);
    return `untrusted comment: test\n${Buffer.concat([Buffer.from(algo), keyId, sig]).toString('base64')}\ntrusted comment: ${trusted}\n${global.toString('base64')}\n`;
  };
  return { pubLine, sign };
}
const key = makeKey();
const manifest = (version, url) => Buffer.from(JSON.stringify({ version, releaseUrl: url ?? `https://github.com/NyedisInc/CarnivoreAI/releases/tag/v${version}` }));
const evaluate = (bytes, sig, cur = '1.16.10', keys = [key.pubLine]) => feed.evaluateManifest({ manifestBytes: bytes, signatureText: sig, currentVersion: cur, publicKeys: keys });

t('a manifest signed by a pinned key and strictly newer is offered', () => {
  const m = manifest('1.17.0');
  const r = evaluate(m, key.sign(m));
  assert.equal(r.ok, true); assert.equal(r.newer, true); assert.equal(r.version, '1.17.0');
});

t('the same or an older version is verified but never offered (no downgrade)', () => {
  for (const v of ['1.16.10', '1.16.9']) { const m = manifest(v); const r = evaluate(m, key.sign(m)); assert.equal(r.ok, true); assert.equal(r.newer, false); }
});

t('fail closed: no pinned key, a tampered manifest, a foreign key and a prehashed ED signature are all refused', () => {
  const m = manifest('1.17.0');
  assert.match(evaluate(m, key.sign(m), '1.16.10', []).reason, /no release public key is pinned/);
  const tampered = Buffer.from(m.toString().replace('1.17.0', '9.9.9'));
  assert.match(evaluate(tampered, key.sign(m)).reason, /does not verify/);
  assert.match(evaluate(m, makeKey().sign(m)).reason, /does not pin/);
  assert.match(evaluate(m, key.sign(m, 'ED')).reason, /legacy Ed/);
  assert.match(evaluate(m, 'garbage').reason, /malformed/);
});

t('the trusted comment is authenticated: changing it breaks the signature', () => {
  const m = manifest('1.17.0');
  const sig = key.sign(m).replace('trusted comment: timestamp:1', 'trusted comment: timestamp:2');
  assert.match(evaluate(m, sig).reason, /does not verify/);
});

t('the spare key verifies too', () => {
  const spare = makeKey();
  const m = manifest('1.17.0');
  assert.equal(evaluate(m, spare.sign(m), '1.16.10', [key.pubLine, spare.pubLine]).ok, true);
});

t('the release page must be this version\'s tag page of the one release repository', () => {
  for (const url of ['https://evil.example/x', 'https://github.com/NyedisInc/CarnivoreAI/releases/tag/v1.18.0', 'https://github.com/NyedisInc/CarnivoreAI/releases/tag/v1.17.0/../x', 'http://github.com/NyedisInc/CarnivoreAI/releases/tag/v1.17.0']) {
    const m = manifest('1.17.0', url);
    assert.match(evaluate(m, key.sign(m)).reason, /release page/);
  }
});

function rig({ version = '1.17.0', current = '1.16.10', fetchFails = null } = {}) {
  const m = manifest(version);
  const sig = key.sign(m);
  const calls = { opened: [], beforeInstall: 0, recover: 0, verify: 0, fetched: [] };
  const updater = feed.create({
    currentVersion: () => current, publicKeys: [key.pubLine],
    fetchBytes: async (url) => { calls.fetched.push(url); if (fetchFails) throw fetchFails; return url.endsWith('.minisig') ? Buffer.from(sig) : m; },
    openExternal: async (url) => { calls.opened.push(url); },
  });
  const states = [];
  const controller = A.createUpdateController({
    updater, getFeed: () => ({ url: A.DEFAULT_FEED_URL, source: 'default', error: null, channel: 'stable' }),
    getAutoUpdate: () => true,
    verifyUpdate: async () => { calls.verify++; return { ok: true }; },
    beforeInstall: async () => { calls.beforeInstall++; }, recoverEngine: async () => { calls.recover++; },
    openRelease: (v) => updater.openRelease(v), onChange: (s) => states.push(s.state),
  });
  return { controller, calls, states };
}

t('controller: check finds the update, install opens the tag page, the engine is never stopped and nothing downloads', async () => {
  const { controller, calls, states } = rig();
  await controller.check();
  assert.equal(controller.getState().state, 'available');
  assert.equal(controller.isNotifyOnly(), true);
  assert.equal(controller.isAutoUpdate(), false);
  assert.equal(await controller.download(), false);
  assert.equal(await controller.install(), true);
  assert.deepEqual(calls.opened, ['https://github.com/NyedisInc/CarnivoreAI/releases/tag/v1.17.0']);
  assert.equal(calls.beforeInstall, 0); assert.equal(calls.verify, 0); assert.equal(calls.recover, 0);
  assert.equal(controller.getState().state, 'available');
  assert.ok(!states.includes('downloading') && !states.includes('ready'));
  assert.deepEqual(calls.fetched, [`${A.DEFAULT_FEED_URL}/latest-linux.json`, `${A.DEFAULT_FEED_URL}/latest-linux.json.minisig`]);
});

t('controller: a prerelease on the stable feed is refused, an up-to-date build is current, a 404 is quiet', async () => {
  const pre = rig({ version: '1.17.0-beta.1' });
  await pre.controller.check();
  assert.equal(pre.controller.getState().state, 'update_refused');
  const cur = rig({ version: '1.16.10' });
  await cur.controller.check();
  assert.equal(cur.controller.getState().state, 'current');
  assert.equal(await cur.controller.install(), false);
  const none = rig({ fetchFails: Object.assign(new Error('HTTP 404'), { status: 404 }) });
  await none.controller.check();
  assert.equal(none.controller.getState().state, 'unknown');
});

t('controller: with no pinned release key the check ends in a named error, never an offer', async () => {
  const updater = feed.create({ currentVersion: () => '1.16.10', publicKeys: [], fetchBytes: async () => manifest('1.17.0'), openExternal: async () => {} });
  const c = A.createUpdateController({ updater, getFeed: () => ({ url: A.DEFAULT_FEED_URL, error: null, channel: 'stable' }), openRelease: (v) => updater.openRelease(v) });
  await c.check();
  assert.equal(c.getState().state, 'error');
  assert.match(c.getState().detail, /no release public key is pinned/);
});

t('the repo ships no pinned key until the operator generates one: the shipped list is a fail-closed value', () => {
  const { RELEASE_PUBLIC_KEYS } = require(path.join(macDir, 'release-keys.js'));
  assert.ok(Array.isArray(RELEASE_PUBLIC_KEYS));
  for (const k of RELEASE_PUBLIC_KEYS) assert.equal(Buffer.from(k, 'base64').length, 42);
});

let failed = 0;
for (const [name, fn] of queue) {
  try { await fn(); } catch (e) { failed++; console.error(`FAIL: ${name}\n  ${e.stack || e.message}`); }
}
console.log(`${queue.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
