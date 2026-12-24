
'use strict';

const cp = require('child_process');
const crypto = require('crypto');
const net = require('net');
const os = require('os');
const path = require('path');
const { dataRoot } = require('./platform-dirs');
const wslBridge = require('./engine-host/wsl-bridge');
const policy = require('./app-window-policy');

const DOOR_TIMEOUT_MS = 5000;
const MAX_REPLY_BYTES = 16384;
const CHANNEL = 'carnivore:local-login';

function defaultStateDir(env, home) {
  const named = env.CARNIVORE_STATE_DIR || env.CLOUDE_STATE_DIR;
  return named || path.join(dataRoot(process.platform, env, home), 'Carnivore');
}

function doorPath(stateDir, home, doorFile, platform = process.platform) {
  if (platform === 'win32') {
    const id = wslBridge.readWslIdentity();
    const wslHome = home && home.startsWith('/') ? home : (id ? id.home : '/root');
    if (typeof doorFile === 'string' && /^door-[0-9a-f]{8}\.sock$/.test(doorFile)) {
      return `${wslHome}/.carnivore/fed/${doorFile}`;
    }
    const dir = (stateDir && stateDir.startsWith('/')) ? stateDir : `${wslHome}/.local/share/Carnivore`;
    const tag = crypto.createHash('sha256').update(dir, 'utf8').digest('hex').slice(0, 8);
    return `${wslHome}/.carnivore/fed/door-${tag}.sock`;
  }
  const h = home || os.homedir();
  if (typeof doorFile === 'string' && /^door-[0-9a-f]{8}\.sock$/.test(doorFile)) {
    return path.join(h, '.carnivore', 'fed', doorFile);
  }
  const dir = stateDir || defaultStateDir(process.env, h);
  const tag = crypto.createHash('sha256').update(dir, 'utf8').digest('hex').slice(0, 8);
  return path.join(h, '.carnivore', 'fed', `door-${tag}.sock`);
}

function wslDoorCall(sockPath, request, opts = {}) {
  const spawnFn = opts.spawn || cp.spawn;
  const timeoutMs = opts.timeoutMs || DOOR_TIMEOUT_MS;
  const env = opts.env || process.env;
  const distro = opts.distro !== undefined ? opts.distro : wslBridge.resolveWslDistro({ env });
  if (!distro || typeof sockPath !== 'string' || !sockPath.startsWith('/')) return Promise.resolve(null);
  const py = [
    'import socket, sys',
    's = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)',
    's.settimeout(4.0)',
    's.connect(sys.argv[1])',
    's.sendall(sys.stdin.buffer.readline())',
    'out = b""',
    'while len(out) < 16384:',
    '    chunk = s.recv(4096)',
    '    if not chunk: break',
    '    out += chunk',
    '    if b"\\n" in out: break',
    's.close()',
    'sys.stdout.buffer.write(out.split(b"\\n", 1)[0] + b"\\n")',
  ].join('\n');
  return new Promise((resolve) => {
    let buf = '';
    let settled = false;
    const done = (value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(value);
    };
    const child = spawnFn(
      wslBridge.resolveWslExe(env),
      wslBridge.wslArgs(distro, ['python3', '-I', '-c', py, sockPath]),
      { windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] },
    );
    const timer = setTimeout(() => { try { child.kill(); } catch (_) {} done(null); }, timeoutMs);
    child.on('error', () => done(null));
    if (child.stdin && typeof child.stdin.on === 'function') child.stdin.on('error', () => done(null));
    child.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      if (buf.length > MAX_REPLY_BYTES) { try { child.kill(); } catch (_) {} done(null); }
    });
    child.on('close', () => {
      const nl = buf.indexOf('\n');
      const line = (nl >= 0 ? buf.slice(0, nl) : buf).trim();
      if (!line) return done(null);
      try {
        const parsed = JSON.parse(line);
        return done(parsed && typeof parsed === 'object' ? parsed : null);
      } catch (_err) {
        return done(null);
      }
    });
    try {
      child.stdin.end(`${JSON.stringify(request)}\n`);
    } catch (_err) {
      done(null);
    }
  });
}

function doorCall(sockPath, request, opts = {}) {
  if (!opts.connect && (opts.platform || process.platform) === 'win32') {
    return wslDoorCall(sockPath, request, opts);
  }
  const connect = opts.connect || net.createConnection;
  const timeoutMs = opts.timeoutMs || DOOR_TIMEOUT_MS;
  return new Promise((resolve) => {
    let buf = '';
    let settled = false;
    const sock = connect({ path: sockPath });
    const done = (value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      sock.destroy();
      resolve(value);
    };
    const timer = setTimeout(() => done(null), timeoutMs);
    sock.on('error', () => done(null));
    sock.on('connect', () => sock.write(`${JSON.stringify(request)}\n`));
    sock.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      if (buf.length > MAX_REPLY_BYTES) return done(null);
      const nl = buf.indexOf('\n');
      if (nl < 0) return undefined;
      try {
        const parsed = JSON.parse(buf.slice(0, nl));
        return done(parsed && typeof parsed === 'object' ? parsed : null);
      } catch (err) {
        return done(null);
      }
    });
    sock.on('end', () => done(null));
  });
}

/* could not be reached */
async function doorLogin(sockPath, opts) {
  const reply = await doorCall(sockPath, { op: 'login' }, opts);
  if (!reply || typeof reply.access_token !== 'string' || typeof reply.refresh_token !== 'string') return null;
  return { access_token: reply.access_token, refresh_token: reply.refresh_token, expires_in: reply.expires_in };
}

async function doorMainLabel(sockPath, opts) {
  const reply = await doorCall(sockPath, { op: 'status' }, opts);
  return reply && typeof reply.main_label === 'string' && reply.main_label ? reply.main_label : null;
}

function mayLoginLocally({ joined, fromAppWindow, senderOrigin, windowOrigin }) {
  return joined === true && fromAppWindow === true && policy.isLoopbackOrigin(senderOrigin) &&
    senderOrigin === windowOrigin;
}

function registerLocalLogin(deps) {
  const login = deps.login || doorLogin;
  deps.ipcMain.handle(CHANNEL, async (event) => {
    if (!event || !event.senderFrame || !event.sender || event.senderFrame !== event.sender.mainFrame) return null;
    const frameUrl = event.senderFrame.url;
    const allowed = mayLoginLocally({
      joined: deps.isJoined(),
      fromAppWindow: deps.isAppSender(event),
      senderOrigin: deps.originOf(frameUrl),
      windowOrigin: deps.windowOrigin(),
    });
    if (!allowed) return null;
    return login(deps.getDoorPath());
  });
}

module.exports = {
  CHANNEL, defaultStateDir, doorPath, doorCall, wslDoorCall, doorLogin, doorMainLabel,
  mayLoginLocally, registerLocalLogin,
};
