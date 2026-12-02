'use strict';

const launchd = require('./launchd-agent');

const NAME = 'systemd-user';
const SURVIVES_QUIT = true;

async function start(manager, ctx) {
  const { service, log } = ctx;
  if (service && service.isEnabled() && service.syncUnit) {
    try {
      if (service.syncUnit()) log('[engine-host] the engine unit was rewritten for this app version and systemd reloaded');
    } catch (err) {
      log(`[engine-host] could not refresh the engine unit: ${err.message}`);
    }
  }
  return launchd.start(manager, ctx);
}

module.exports = { NAME, SURVIVES_QUIT, WAIT_MS: launchd.WAIT_MS, start, stop: launchd.stop };
