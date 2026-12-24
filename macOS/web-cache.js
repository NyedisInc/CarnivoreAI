'use strict';

const nodeFs = require('fs');
const path = require('path');

const LIMIT_BYTES = 209715200;
const FILE = 'web-cache.json';

function clearedBy(file, version, fs) {
  try {
    const note = JSON.parse(fs.readFileSync(file, 'utf8'));
    return note && note.version === version && Array.isArray(note.cleared) ? note.cleared : [];
  } catch (_err) {
    return [];
  }
}

function wireWebCache(app, { fs = nodeFs } = {}) {
  app.commandLine.appendSwitch('disk-cache-size', String(LIMIT_BYTES));
  app.on('session-created', async (session) => {
    if (!session.isPersistent() || !session.storagePath) return;
    const name = path.basename(session.storagePath);
    const file = path.join(app.getPath('userData'), FILE);
    const version = app.getVersion();
    if (clearedBy(file, version, fs).includes(name)) return;
    try {
      await session.clearCache();
      fs.writeFileSync(file, JSON.stringify({ version, cleared: [...clearedBy(file, version, fs), name] }), { mode: 0o600 });
    } catch (err) {
      console.warn('[web-cache] could not clear the old web cache:', err.message);
    }
  });
}

module.exports = { wireWebCache, LIMIT_BYTES, FILE };
