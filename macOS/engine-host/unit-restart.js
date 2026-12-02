'use strict';

function unitRestartEngine(host, service) {
  if (host.name !== 'systemd-user' || !service || !host.serviceOwnsEngine()) return undefined;
  return async () => {
    service.syncUnit();
    return { restarted: await service.kickstart(true) };
  };
}

module.exports = { unitRestartEngine };
