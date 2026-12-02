'use strict';

const { quitGateDecision } = require('./app-lifecycle-policy');

function createQuitGate({ app, appWindow, dockVisibility, isSystemQuit, setSystemQuit, setQuitIntent, onQuit = () => {}, log = () => {}, platform = process.platform }) {
  let realQuit = false;
  let held = false;
  return {
    onBeforeQuit(event) {
      const gate = quitGateDecision({ realQuit, systemQuit: isSystemQuit(), platform });
      held = gate.hideApp;
      if (!held) { onQuit(); return; }
      event.preventDefault();
      log('[quit-gate] Cmd-Q / Dock Quit held back: windows closed, Dock icon hidden; quit from the tray icon.');
      appWindow.setQuitting(true);
      dockVisibility.hideAll();
      setImmediate(() => appWindow.setQuitting(false));
    },
    quitWithoutNotice() { setSystemQuit(); app.quit(); },
    quitAndStopEngine() { setQuitIntent('engine'); realQuit = true; app.quit(); },
    requestRealQuit() { realQuit = true; app.quit(); },
    cancelRealQuit() { realQuit = false; },
    isHeld: () => held,
  };
}

module.exports = { createQuitGate };
