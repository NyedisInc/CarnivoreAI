'use strict';


const os = require('os');
const path = require('path');

function xdg(name, fallback, env, home) {
  const raw = env[name];
  return raw && path.isAbsolute(raw) ? raw : path.join(home, ...fallback);
}

function winLocalAppData(env, home) {
  const raw = env.LOCALAPPDATA || env.APPDATA;
  return raw && path.win32.isAbsolute(raw) ? raw : path.join(home, 'AppData', 'Local');
}

function dataRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Application Support');
  if (platform === 'win32') return winLocalAppData(env, home);
  return xdg('XDG_DATA_HOME', ['.local', 'share'], env, home);
}

function logRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Logs');
  if (platform === 'win32') return path.join(winLocalAppData(env, home), 'Carnivore', 'Logs');
  return xdg('XDG_STATE_HOME', ['.local', 'state'], env, home);
}

function cacheRoot(platform = process.platform, env = process.env, home = os.homedir()) {
  if (platform === 'darwin') return path.join(home, 'Library', 'Caches');
  if (platform === 'win32') return path.join(winLocalAppData(env, home), 'Carnivore', 'Cache');
  return xdg('XDG_CACHE_HOME', ['.cache'], env, home);
}

module.exports = { dataRoot, logRoot, cacheRoot };
