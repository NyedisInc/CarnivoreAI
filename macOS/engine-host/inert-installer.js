'use strict';

function createInertInstaller() {
  const none = { ran: false, details: 'no LaunchAgent off macOS' };
  return {
    isEnabled: () => false,
    enable: () => {},
    disable: () => {},
    toggle: () => false,
    dropPlistFile: () => {},
    invalidateCache: () => {},
    migrateLegacyIfNeeded: () => none,
    upgradePlistIfNeeded: () => none,
  };
}

module.exports = { createInertInstaller };
