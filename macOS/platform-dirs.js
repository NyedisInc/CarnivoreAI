'use strict';


const os = require('os');
const path = require('path');

function xdg(name, fallback, env, home) {
  const raw = env[name];
  return raw && path.isAbsolute(raw) ? raw : path.join(home, ...fallback);
}

function dataRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Application Support');
  return xdg('XDG_DATA_HOME', ['.local', 'share'], env, home);
}

function logRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Logs');
  return xdg('XDG_STATE_HOME', ['.local', 'state'], env, home);
}

function cacheRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Caches');
  return xdg('XDG_CACHE_HOME', ['.cache'], env, home);
}

module.exports = { dataRoot, logRoot, cacheRoot };
