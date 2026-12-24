'use strict';

const launchd = require('./launchd-agent');

const NAME = 'wsl-systemd';
const SURVIVES_QUIT = true;

async function start(manager, ctx) {
  return launchd.start(manager, ctx);
}

module.exports = { NAME, SURVIVES_QUIT, WAIT_MS: launchd.WAIT_MS, start, stop: launchd.stop };
