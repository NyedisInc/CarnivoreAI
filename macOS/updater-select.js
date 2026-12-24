'use strict';

function selectUpdater({ platform = process.platform, app, shell, net = null }) {
  if (platform !== 'linux' && platform !== 'win32') return { updater: require('electron-updater').autoUpdater, openRelease: null };
  const feed = require('./linux-update-feed');
  const fetchFn = (net || require('electron').net).fetch;
  const updater = feed.create({
    currentVersion: () => app.getVersion(),
    fetchBytes: (url) => feed.fetchBytesVia(fetchFn, url),
    openExternal: (url) => shell.openExternal(url),
  });
  return { updater, openRelease: (version) => updater.openRelease(version) };
}

module.exports = { selectUpdater };
