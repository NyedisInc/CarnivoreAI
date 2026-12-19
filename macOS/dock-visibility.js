'use strict';

const { dockVisibilityDecision } = require('./app-lifecycle-policy');

function createDockVisibility({ app, BrowserWindow, platform = process.platform, log = () => {}, onShown = () => {} }) {
  let shown = null;

  function presentWindows() {
    return BrowserWindow.getAllWindows().filter((w) => !w.isDestroyed() && w.isFocusable() && (w.isVisible() || w.isMinimized())).length;
  }

  function refresh() {
    if (platform !== 'darwin' || !app.dock) return;
    const want = dockVisibilityDecision({ presentWindows: presentWindows() }) === 'show';
    if (want === shown) return;
    shown = want;
    try {
      if (want) {
        Promise.resolve(app.dock.show())
          .then(onShown)
          .catch((err) => log(`[dock-visibility] after showing the Dock icon: ${err.message}`));
      } else if (platform === 'darwin') app.dock.hide();
    } catch (err) {
      log(`[dock-visibility] could not ${want ? 'show' : 'hide'} the Dock icon: ${err.message}`);
    }
  }

  function hideAll() {
    for (const w of BrowserWindow.getAllWindows()) if (!w.isDestroyed()) w.close();
    refresh();
  }

  function install() {
    app.on('browser-window-created', (_event, win) => {
      for (const name of ['show', 'hide', 'minimize', 'restore', 'closed']) win.on(name, refresh);
      refresh();
    });
  }

  return { install, refresh, hideAll };
}

module.exports = { createDockVisibility };
