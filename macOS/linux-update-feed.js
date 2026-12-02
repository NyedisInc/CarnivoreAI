'use strict';

const crypto = require('node:crypto');
const semver = require('semver');
const { RELEASE_PUBLIC_KEYS } = require('./release-keys');

const RELEASE_URL_RE = /^https:\/\/github\.com\/NyedisInc\/CarnivoreAI\/releases\/tag\/v(\d+\.\d+\.\d+(?:-beta\.\d+)?)$/;
const MANIFEST_NAME = 'latest-linux.json';
const MAX_BYTES = 64 * 1024;
const ED25519_SPKI_PREFIX = Buffer.from('302a300506032b6570032100', 'hex');

function parseMinisig(text) {
  const lines = String(text).split(/\r?\n/);
  if (lines.length < 4 || !lines[0].startsWith('untrusted comment:') || !lines[2].startsWith('trusted comment:')) return null;
  const raw = Buffer.from(lines[1], 'base64');
  const globalSig = Buffer.from(lines[3], 'base64');
  if (raw.length !== 74 || globalSig.length !== 64) return null;
  return { algo: raw.subarray(0, 2).toString('latin1'), keyId: raw.subarray(2, 10), sig: raw.subarray(10), trusted: lines[2].slice('trusted comment: '.length), globalSig };
}

function edVerify(key, message, sig) {
  try {
    const pub = crypto.createPublicKey({ key: Buffer.concat([ED25519_SPKI_PREFIX, key]), format: 'der', type: 'spki' });
    return crypto.verify(null, message, pub, sig);
  } catch {
    return false;
  }
}

function verifyMinisign({ message, signatureText, publicKeys = RELEASE_PUBLIC_KEYS }) {
  if (!publicKeys.length) return { ok: false, reason: 'no release public key is pinned in this build' };
  const parsed = parseMinisig(signatureText);
  if (!parsed) return { ok: false, reason: 'the release signature is malformed' };
  if (parsed.algo !== 'Ed') return { ok: false, reason: 'the release signature is not the legacy Ed form' };
  for (const line of publicKeys) {
    const raw = Buffer.from(line, 'base64');
    if (raw.length !== 42 || raw.subarray(0, 2).toString('latin1') !== 'Ed' || !raw.subarray(2, 10).equals(parsed.keyId)) continue;
    const key = raw.subarray(10);
    if (edVerify(key, message, parsed.sig) && edVerify(key, Buffer.concat([parsed.sig, Buffer.from(parsed.trusted)]), parsed.globalSig)) return { ok: true, reason: null };
    return { ok: false, reason: 'the release signature does not verify' };
  }
  return { ok: false, reason: 'the release signature was made by a key this build does not pin' };
}

function evaluateManifest({ manifestBytes, signatureText, currentVersion, publicKeys }) {
  const refuse = (reason) => ({ ok: false, reason, version: null, releaseUrl: null, newer: false });
  const verdict = verifyMinisign({ message: manifestBytes, signatureText, publicKeys });
  if (!verdict.ok) return refuse(verdict.reason);
  let doc;
  try { doc = JSON.parse(manifestBytes.toString('utf8')); } catch { return refuse('the release manifest is not json'); }
  const version = doc && typeof doc.version === 'string' ? doc.version : '';
  if (!semver.valid(version) || semver.clean(version) !== version) return refuse('the release manifest version is not a plain semver');
  const url = typeof doc.releaseUrl === 'string' ? doc.releaseUrl : '';
  const m = RELEASE_URL_RE.exec(url);
  if (!m || m[1] !== version) return refuse('the release page is not this version\'s tag page of the release repository');
  return { ok: true, reason: null, version, releaseUrl: url, newer: semver.gt(version, currentVersion) };
}

async function fetchBytesVia(fetchFn, url) {
  const res = await fetchFn(url, { redirect: 'follow' });
  if (!res.ok) throw Object.assign(new Error(`HTTP ${res.status} for ${MANIFEST_NAME}`), { status: res.status });
  const body = Buffer.from(await res.arrayBuffer());
  if (body.length > MAX_BYTES) throw new Error('the release manifest is too large');
  return body;
}

function create({ currentVersion, fetchBytes, openExternal, publicKeys }) {
  const handlers = {};
  let feedUrl = null;
  let offered = null;
  const emit = (name, payload) => (handlers[name] || []).forEach((fn) => fn(payload));
  return {
    autoDownload: false,
    allowDowngrade: false,
    allowPrerelease: false,
    autoInstallOnAppQuit: false,
    on(name, fn) { (handlers[name] = handlers[name] || []).push(fn); return this; },
    setFeedURL({ url }) { feedUrl = url; },
    async checkForUpdates() {
      if (!feedUrl) throw new Error('no update feed is set');
      emit('checking-for-update');
      let manifestBytes;
      let signatureText;
      try {
        manifestBytes = await fetchBytes(`${feedUrl}/${MANIFEST_NAME}`);
        signatureText = (await fetchBytes(`${feedUrl}/${MANIFEST_NAME}.minisig`)).toString('utf8');
      } catch (err) {
        if (err && err.status === 404) throw Object.assign(new Error(`Cannot find channel "${MANIFEST_NAME}" update info: 404`), { code: 'ERR_UPDATER_CHANNEL_FILE_NOT_FOUND' });
        throw err;
      }
      if (manifestBytes.length > MAX_BYTES) throw new Error('the release manifest is too large');
      const result = evaluateManifest({ manifestBytes, signatureText, currentVersion: currentVersion(), publicKeys });
      if (!result.ok) throw new Error(result.reason);
      if (!result.newer) { offered = null; emit('update-not-available', { version: result.version }); return; }
      offered = result;
      emit('update-available', { version: result.version });
    },
    async downloadUpdate() {},
    quitAndInstall() {},
    async openRelease(version) {
      if (!offered || offered.version !== version) return false;
      await openExternal(offered.releaseUrl);
      return true;
    },
  };
}

module.exports = { create, fetchBytesVia, evaluateManifest, verifyMinisign, parseMinisig, RELEASE_URL_RE, MANIFEST_NAME };
