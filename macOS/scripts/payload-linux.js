'use strict';
// with a plain

const fs = require('node:fs');
const path = require('node:path');
const { cacheKey, ensureTree, KEY_FILE } = require('./payload-cache');
const { writeNoticesTo, run, BUILD_SCRIPT } = require('./payload-after-pack');

const LINUX_TARGET = 'x86_64-unknown-linux-gnu';
const LINUX_ARCH = 'x86_64';
const built = new Set();

function closeWriteBits(dir) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    if (ent.isSymbolicLink()) continue;
    const p = path.join(dir, ent.name);
    if (ent.isDirectory()) closeWriteBits(p);
    fs.chmodSync(p, fs.statSync(p).mode & 0o7755);
  }
  fs.chmodSync(dir, fs.statSync(dir).mode & 0o7755);
}

function linuxOutDir() {
  const cache = process.env.CARNIVORE_PAYLOAD_CACHE || path.join(process.env.HOME || '', '.cache', 'carnivore-payload');
  return process.env.CARNIVORE_PAYLOAD_OUT || path.join(cache, 'out-linux');
}

function electronDist() {
  return path.join(path.dirname(require.resolve('electron/package.json', { paths: [path.join(__dirname, '..')] })), 'dist');
}

function stageLinuxPayload(appOutDir, arch = 'x64') {
  if (!(arch === 1 || arch === 'x64')) throw new Error(`the Linux payload exists for x64 only (build arch: ${arch})`);
  const resources = path.join(appOutDir, 'resources');
  if (!fs.statSync(resources, { throwIfNoEntry: false })?.isDirectory()) throw new Error(`afterPack: ${resources} not found`);
  const out = linuxOutDir();
  if (!built.has(out)) {
    ensureTree({ arch: LINUX_ARCH, out, key: cacheKey(LINUX_ARCH, { target: LINUX_TARGET, os: 'linux' }),
      force: process.env.CARNIVORE_PAYLOAD_REBUILD === '1', log: console.log,
      build: (tmpOut) => run('bash', [BUILD_SCRIPT, LINUX_TARGET, tmpOut]) });
    built.add(out);
  }
  const dest = path.join(resources, 'payload');
  fs.rmSync(dest, { recursive: true, force: true });
  const tree = path.join(dest, `payload-${LINUX_ARCH}`);
  fs.cpSync(path.join(out, `payload-${LINUX_ARCH}`), tree, { recursive: true, verbatimSymlinks: true, preserveTimestamps: true });
  fs.rmSync(path.join(tree, KEY_FILE), { force: true });
  closeWriteBits(tree);
  console.log(`[payload] wrote ${writeNoticesTo(resources, [tree], electronDist())}`);
  return [tree];
}

module.exports = { stageLinuxPayload, closeWriteBits, linuxOutDir, LINUX_TARGET };
