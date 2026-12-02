'use strict';

const path = require('path');
const { app } = require('electron');

function engineSpawnEnv(manager) {
  const binDir = path.join(manager.baseDir, 'bin');
  const env = manager.engineBaseEnv(binDir, process.env);

  env.HOST = manager.getBindHost();
  console.log(`[spawn] HOST=${env.HOST}`);

  try {
    env.CLOUDE_APP_VERSION = app.getVersion();
    console.log(`[spawn] CLOUDE_APP_VERSION=${env.CLOUDE_APP_VERSION}`);
  } catch (err) {
    console.warn('[spawn] could not resolve app version:', err.message);
  }

  if (app.isPackaged) {
    const bundle = path.resolve(app.getPath('exe'), '..', '..', '..');
    if (bundle.endsWith('.app')) env.CARNIVORE_LAUNCHER_APP = bundle;
  }

  env.CARNIVORE_LOG_FILE = manager.logFile;
  return env;
}

function engineUnitSpec(manager) {
  return { python: manager.pythonPath, cwd: manager.baseDir, logFile: manager.logFile, env: engineSpawnEnv(manager) };
}

module.exports = { engineSpawnEnv, engineUnitSpec };
