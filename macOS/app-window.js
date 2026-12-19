
'use strict';

const { Notification, ipcMain } = require('electron');
const policy = require('./app-window-policy');
const { createWindowHost } = require('./window-host');

const MAX_TITLE = 200;
const MAX_BODY = 1000;
const ASK_ID_PATTERN = /^[A-Za-z0-9_:.-]{1,200}$/;
const NEEDS_YOU = 'needs_you';

/* grouped by session */
function bannerOptions(title, body, meta) {
  const opts = { title: title.slice(0, MAX_TITLE), body: body.slice(0, MAX_BODY) };
  const m = meta && typeof meta === 'object' ? meta : {};
  const ok = (v) => typeof v === 'string' && ASK_ID_PATTERN.test(v);
  if (ok(m.id)) opts.id = m.id;
  const groupId = ok(m.session_id) ? m.session_id : (ok(m.tmux_name) ? m.tmux_name : '');
  if (groupId) opts.groupId = groupId;
  if (typeof m.subtitle === 'string' && m.subtitle.trim()) opts.subtitle = m.subtitle.slice(0, MAX_TITLE);
  opts.silent = true;
  return opts;
}

function idOf(meta, field) {
  const v = meta && typeof meta === 'object' ? meta[field] : '';
  return typeof v === 'string' && ASK_ID_PATTERN.test(v) ? v : '';
}

function createAppWindow({ getUrl, windowState, shouldMirror, toastBanner, guard, bounceDock }) {
  const host = createWindowHost({ getUrl, windowState, guard });
  let handlersWired = false;

  function mainOnPublishedOrigin() {
    return host.mainWindow() && host.mainOrigin() === policy.originOf(getUrl()) ? host.mainWindow() : null;
  }

  async function onNotify(event, title, body, askSessionId, meta) {
    const win = host.mainWindow();
    if (!win || event.sender !== win.webContents) return;
    if (!event.senderFrame || event.senderFrame !== event.sender.mainFrame) return;
    const frameUrl = event.senderFrame.url;
    if (policy.originOf(frameUrl) !== host.mainOrigin()) return;
    if (typeof title !== 'string' || typeof body !== 'string') return;
    if (meta && meta.group === NEEDS_YOU && bounceDock) bounceDock();
    if (shouldMirror) {
      let mirror = true;
      try {
        mirror = (await shouldMirror(typeof askSessionId === 'string' ? askSessionId : '')) !== false;
      } catch (error) {
        console.warn('[app-window] the asks-only check failed, mirroring:', error && error.message);
      }
      if (!mirror) return;
    }
    if (!Notification.isSupported()) return;
    const opts = bannerOptions(title, body, meta);
    const quiet = !!(watched && win.isFocused() && meta && typeof meta === 'object' && meta.session_id === watched);
    if (quiet) { opts.silent = true; delete opts.sound; }
    if (toastBanner && opts.id) {
      try {
        const open = (extra) => (askSessionId ? openApproval(askSessionId) : openTarget({ ...(meta && typeof meta === 'object' ? meta : {}), ...(extra && typeof extra === 'object' ? extra : {}) }));
        if (await toastBanner.present({ title: opts.title, body: opts.body, askSessionId, meta: { id: opts.id, session_id: idOf(meta, 'session_id'), tmux_name: idOf(meta, 'tmux_name') }, silent: quiet, open })) return;
      } catch (error) {
        console.warn('[app-window] the per-kind banner failed, posting the plain one:', error && error.message);
      }
    }
    const note = new Notification(opts);
    note.on('click', () => (askSessionId ? openApproval(askSessionId) : openTarget(meta)));
    if (opts.id) shown.set(opts.id, note);
    if (shown.size > MAX_HELD) shown.delete(shown.keys().next().value);
    note.show();
  }

  let watched = '';

  function onWatching(event, sessionId) {
    const win = host.mainWindow();
    if (!win || event.sender !== win.webContents || !event.senderFrame || event.senderFrame !== event.sender.mainFrame) return;
    if (policy.originOf(event.senderFrame.url) !== host.mainOrigin()) return;
    watched = typeof sessionId === 'string' && ASK_ID_PATTERN.test(sessionId) ? sessionId : '';
  }

  function watchedSession() {
    const win = host.mainWindow();
    return win && !win.isDestroyed() && win.isFocused() ? watched : '';
  }

  const shown = new Map();
  const MAX_HELD = 200;

  function onUnnotify(event, id) {
    const win = host.mainWindow();
    if (!win || event.sender !== win.webContents || !event.senderFrame || event.senderFrame !== event.sender.mainFrame) return;
    if (policy.originOf(event.senderFrame.url) !== host.mainOrigin()) return;
    if (typeof id !== 'string' || !ASK_ID_PATTERN.test(id)) return;
    shown.delete(id);
    if (toastBanner) toastBanner.close(id);
    if (typeof Notification.remove === 'function') Notification.remove(id);
  }

  function openTarget(meta) {
    const m = meta && typeof meta === 'object' ? meta : {};
    const id = typeof m.session_id === 'string' && ASK_ID_PATTERN.test(m.session_id) ? m.session_id : '';
    const tmux = typeof m.tmux_name === 'string' && ASK_ID_PATTERN.test(m.tmux_name) ? m.tmux_name : '';
    const toastId = typeof m.id === 'string' && ASK_ID_PATTERN.test(m.id) ? m.id : '';
    const mediaId = typeof m.media_id === 'string' && /^[0-9a-f]{32}$/.test(m.media_id) ? m.media_id : '';
    const before = mainOnPublishedOrigin();
    let coldQuery;
    if (!before && (toastId || mediaId)) {
      const qs = new URLSearchParams();
      if (toastId) qs.set('notify_toast', toastId);
      if (mediaId) qs.set('notify_media', mediaId);
      if (id) qs.set('notify_session', id);
      coldQuery = `?${qs.toString()}`;
    }
    if (!open(coldQuery)) return false;
    if ((id || tmux || toastId || mediaId) && before && host.mainWindow() === before) {
      before.webContents.send('carnivore:notify-click', { session_id: id, tmux_name: tmux, toast_id: toastId, media_id: mediaId });
    }
    return true;
  }

  function open(hash) {
    if (!handlersWired && policy.originOf(getUrl()) !== null) {
      ipcMain.on('carnivore:notify', onNotify);
      ipcMain.on('carnivore:unnotify', onUnnotify);
      ipcMain.on('carnivore:watching', onWatching);
      handlersWired = true;
    }
    return host.open(hash);
  }

  function openApproval(askSessionId) {
    const ask = typeof askSessionId === 'string' && ASK_ID_PATTERN.test(askSessionId) ? askSessionId : '';
    if (!ask) return open();
    const before = mainOnPublishedOrigin();
    if (!open(before ? undefined : `?approvals=${encodeURIComponent(ask)}`)) return false;
    if (before && host.mainWindow() === before) before.webContents.send('carnivore:open-approval', ask);
    return true;
  }

  function sendMenuCommand(verb) {
    const before = mainOnPublishedOrigin();
    if (!open()) return false;
    if (before && host.mainWindow() === before) before.webContents.send('carnivore:menu-command', verb);
    return true;
  }

  return { ...host, open, openApproval, sendMenuCommand, watchedSession };
}

module.exports = { createAppWindow };
