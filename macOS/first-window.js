'use strict';
// the first window

const POLL_MS = [50, 100, 150, 250];
const SLOW_AFTER_MS = 30000;
const SLOW_POLL_MS = 1000;
const realSleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForHealth({ serverManager, timeoutMs = Infinity, stop = () => false, hold = () => false, sleep = realSleep, now = Date.now }) {
  const start = now();
  for (let attempt = 0; !stop() && (attempt === 0 || now() - start < timeoutMs); attempt += 1) {
    if (!hold()) {
      const up = (serverManager.getState() === 'running' && serverManager.getCachedHealth(1500)) || (await serverManager.getHealth());
      if (up && !stop() && !hold()) return true;
    }
    await sleep(now() - start < SLOW_AFTER_MS ? POLL_MS[Math.min(attempt, POLL_MS.length - 1)] : SLOW_POLL_MS);
  }
  return false;
}

function waitForFirstHealth({ serverManager, appWindow, isQuitting, ...clock }) {
  let ownerOpened = false;
  const guardRefused = () => !!serverManager.startBlockedReason && serverManager.startBlockedReason === serverManager.startBlockedByGuard;
  return waitForHealth({
    serverManager,
    stop: () => {
      const open = appWindow.isOpen();
      ownerOpened = ownerOpened || open;
      return (ownerOpened && !open) || (!!serverManager.startBlockedReason && !guardRefused());
    },
    hold: () => isQuitting() || guardRefused(),
    ...clock,
  });
}

module.exports = { waitForHealth, waitForFirstHealth };
