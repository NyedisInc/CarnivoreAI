// Kill Port Holder

'use strict';

const path = require('path');
const wslBridge = require('../engine-host/wsl-bridge');

/* Kill Port Holder */
const LSOF_PATH = process.platform === 'darwin' ? '/usr/sbin/lsof' : '/usr/bin/lsof';
const KILL_GRACE_MS = 3000;
/* Kill Port Holder */
const NEVER_KILL = Object.freeze(['tmux', 'Electron', 'Carnivore', 'launchd', 'kernel_task']);

function parseLsof(stdout) {
  const out = [];
  let cur = null;
  for (const line of String(stdout || '').split('\n')) {
    const tag = line[0];
    const value = line.slice(1);
    if (tag === 'p') {
      cur = { pid: parseInt(value, 10), command: null, uid: null };
      if (Number.isInteger(cur.pid)) out.push(cur);
    } else if (cur && tag === 'c') {
      cur.command = value;
    } else if (cur && tag === 'u') {
      const uid = parseInt(value, 10);
      cur.uid = Number.isInteger(uid) ? uid : null;
    }
  }
  return out;
}

function isCarnivoreHealth(body) {
  return Boolean(body && typeof body.status === 'string' && typeof body.uptime === 'number'
    && typeof body.version === 'string');
}

function holderRefusal(holders, myUid) {
  if (!Array.isArray(holders)) return { reason: 'unreadable', holder: null };
  if (holders.length === 0) return { reason: 'unknown', holder: null };
  if (!Number.isInteger(myUid) || myUid < 0) return { reason: 'unreadable', holder: null };
  const stranger = holders.find((h) => !Number.isInteger(h.uid) || h.uid < 0 || h.uid !== myUid);
  return stranger ? { reason: 'not_yours', holder: stranger } : null;
}

function holderError(refusal, port) {
  const who = refusal.holder ? ` (${describeHolder(refusal.holder)})` : ' and Carnivore could not confirm it is yours';
  const err = new Error(`Another program holds port ${port}${who}. Carnivore will not open a window onto it or stop it. Stop that program, or change the port in Settings.`);
  err.code = 'PORT_HOLDER_NOT_YOURS';
  err.port = port;
  return err;
}

/* could not be read */
function judgePort(input) {
  const holders = Array.isArray(input.holders) ? input.holders : null;
  const refusal = holderRefusal(holders, input.myUid);
  if (refusal && refusal.reason !== 'not_yours') return { trusted: null, reason: 'unknown', holder: null };
  if (refusal) return { trusted: false, reason: 'not_yours', holder: refusal.holder };
  if (!isCarnivoreHealth(input.health)) return { trusted: false, reason: 'not_carnivore', holder: holders[0] };
  return { trusted: true, reason: 'ok', holder: holders[0] };
}

function describeHolder(holder) {
  if (!holder) return 'unknown process';
  const bits = [holder.command, holder.uid === null || holder.uid === undefined ? null : `uid ${holder.uid}`]
    .filter(Boolean).join(', ');
  return bits ? `PID ${holder.pid} (${bits})` : `PID ${holder.pid}`;
}

function run(execFile, file, args, emptyExit, extraOpts) {
  return new Promise((resolve) => {
    execFile(file, args, { timeout: 5000, windowsHide: true, ...extraOpts }, (error, stdout) => {
      const none = emptyExit !== undefined && error && error.code === emptyExit && !String(stdout || '').trim();
      resolve(error && !none ? null : String(stdout || ''));
    });
  });
}

function parseWindowsNetstat(stdout, port) {
  const seen = new Map();
  const suffix = `:${port}`;
  for (const rawLine of String(stdout || '').split(/\r?\n/)) {
    const fields = rawLine.trim().split(/\s+/);
    if (fields.length < 5 || fields[0] !== 'TCP' || fields[3] !== 'LISTENING') continue;
    if (!fields[1].endsWith(suffix)) continue;
    const pid = parseInt(fields[4], 10);
    if (Number.isInteger(pid) && !seen.has(pid)) {
      seen.set(pid, { pid, command: 'windows-process', uid: null });
    }
  }
  return [...seen.values()];
}

function effectiveUid(platform = process.platform, opts = {}) {
  if (platform !== 'win32') return typeof process.getuid === 'function' ? process.getuid() : null;
  const id = wslBridge.readWslIdentity(opts);
  return id && Number.isInteger(id.uid) && id.uid >= 0 ? id.uid : null;
}

async function listenersOnWindows(port, deps) {
  const env = deps.env || process.env;
  const sysRoot = env.SystemRoot || env.SYSTEMROOT || 'C:\\Windows';
  const netstatExe = path.win32.join(sysRoot, 'System32', 'netstat.exe');
  const winOut = await run(deps.execFile, netstatExe, ['-ano']);
  if (winOut === null) return null; // could not be read
  const winHolders = parseWindowsNetstat(winOut, port);
  if (winHolders.length > 0) return winHolders;
  const distro = deps.distro !== undefined ? deps.distro : wslBridge.resolveWslDistro({ env });
  if (!distro) return null;
  const out = await run(
    deps.execFile,
    wslBridge.resolveWslExe(env),
    wslBridge.wslArgs(distro, ['/usr/bin/lsof', '-nP', `-iTCP:${port}`, '-sTCP:LISTEN', '-F', 'pcu']),
    1,
  );
  return out === null ? null : parseLsof(wslBridge.cleanWslOutput(out));
}

function parseNetstat(stdout, port) {
  const text = String(stdout || '');
  if (!/process:pid/.test(text)) return null;
  const seen = new Map();
  for (const line of text.split('\n')) {
    const fields = line.trim().split(/\s+/);
    if (fields[5] !== 'LISTEN' || !String(fields[3]).endsWith(`.${port}`)) continue;
    const m = /LISTEN\s+\d+\s+\d+\s+\d+\s+\d+\s+(.+?):(\d+)\s+[0-9a-f]{5}\s/.exec(line);
    const pid = m ? parseInt(m[2], 10) : NaN;
    if (Number.isInteger(pid) && !seen.has(pid)) seen.set(pid, { pid, command: m[1] });
  }
  return [...seen.values()];
}

async function listenersViaNetstat(port, deps) {
  const found = parseNetstat(await run(deps.execFile, '/usr/sbin/netstat', ['-anv', '-p', 'tcp']), port);
  if (found === null) return null;
  const out = [];
  for (const { pid, command } of found) {
    const uidText = await run(deps.execFile, '/bin/ps', ['-o', 'uid=', '-p', String(pid)], 1);
    if (uidText === null) return null;
    const uid = parseInt(uidText.trim(), 10);
    if (Number.isInteger(uid)) out.push({ pid, command, uid });
  }
  return out;
}

/* could not be read */
async function listenersViaLsof(port, deps) {
  const out = await run(deps.execFile, LSOF_PATH, ['-nP', `-iTCP:${port}`, '-sTCP:LISTEN', '-F', 'pcu'], 1);
  return out === null ? null : parseLsof(out);
}

async function listeners(port, deps) {
  if (!Number.isInteger(port)) return null;
  if ((deps && deps.platform ? deps.platform : process.platform) === 'win32') {
    return listenersOnWindows(port, deps);
  }
  const viaNetstat = await listenersViaNetstat(port, deps);
  return viaNetstat !== null ? viaNetstat : listenersViaLsof(port, deps);
}

const STRICT_ATTEMPTS = 3;
const STRICT_RETRY_DELAY_MS = 250;
const STRICT_WINDOW_MS = 6000;

async function listenersStrict(port, deps, attempts = STRICT_ATTEMPTS) {
  const sleep = deps.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const now = deps.now || Date.now;
  const log = deps.log || ((message) => console.log(message));
  const began = now();
  let tries = 0;
  while (tries < attempts) {
    tries += 1;
    const found = await listeners(port, deps);
    if (found !== null) return found;
    if (tries >= attempts || now() - began >= STRICT_WINDOW_MS) break;
    await sleep(STRICT_RETRY_DELAY_MS);
  }
  log(`[port-trust] the listener check on port ${port} could not run after ${tries} ${tries === 1 ? 'try' : 'tries'}`);
  return null;
}

async function processIdentity(pid, deps) {
  let out;
  if ((deps && deps.platform ? deps.platform : process.platform) === 'win32') {
    const env = deps.env || process.env;
    const distro = deps.distro !== undefined ? deps.distro : wslBridge.resolveWslDistro({ env });
    if (!distro) return null;
    out = await run(
      deps.execFile,
      wslBridge.resolveWslExe(env),
      wslBridge.wslArgs(distro, ['/bin/ps', '-o', 'lstart=,comm=', '-p', String(pid)]),
    );
    if (out !== null) out = wslBridge.cleanWslOutput(out);
  } else {
    out = await run(deps.execFile, '/bin/ps', ['-o', 'lstart=,comm=', '-p', String(pid)]);
  }
  const line = out && out.trim();
  if (!line) return null;
  const parts = line.split(/\s+/);
  return { start: parts.slice(0, 5).join(' '), exe: parts.slice(5).join(' ') };
}

/* Kill Port Holder */
async function identifyHolder(port, deps) {
  const found = await listeners(port, deps);
  if (!found || found.length === 0) return null;
  const holder = found[0];
  const ident = await processIdentity(holder.pid, deps);
  if (!ident) return null;
  return { pid: holder.pid, uid: holder.uid, start: ident.start, exe: ident.exe, name: path.basename(ident.exe) };
}

function killRefusal(holder, me) {
  if (!holder) return 'nothing is listening on the port';
  if (!Number.isInteger(me.myUid) || me.myUid < 0 || !Number.isInteger(holder.uid) || holder.uid < 0 || holder.uid !== me.myUid) {
    return `PID ${holder.pid} belongs to another user (uid ${holder.uid})`;
  }
  const samePid = (me.platform || process.platform) !== 'win32' && holder.pid === me.myPid;
  if (samePid || NEVER_KILL.includes(holder.name)) return `PID ${holder.pid} (${holder.name}) is never stopped from here`;
  return null;
}

async function killHolder(port, confirmed, deps) {
  const platform = deps.platform || process.platform;
  const now = await identifyHolder(port, deps);
  if (!now || now.pid !== confirmed.pid || now.start !== confirmed.start || now.uid !== confirmed.uid) {
    return { stopped: false, detail: 'the process on the port changed since you confirmed; nothing was stopped' };
  }
  const refusal = killRefusal(now, { ...deps, platform });
  if (refusal) return { stopped: false, detail: refusal };
  const signalOne = async (sig) => {
    if (platform === 'win32') {
      const flag = sig === 'SIGKILL' ? '-KILL' : '-TERM';
      const res = await wslBridge.execWsl(['/bin/kill', flag, String(now.pid)], { distro: deps.distro, env: deps.env, execFile: deps.execFile });
      if (!res.ok) throw new Error(`wsl kill ${flag} failed (${res.code})`);
      return;
    }
    deps.kill(now.pid, sig);
  };
  try {
    await signalOne('SIGTERM');
  } catch (error) {
    return { stopped: false, detail: `SIGTERM failed: ${error.message}` };
  }
  await deps.sleep(KILL_GRACE_MS);
  const after = await processIdentity(now.pid, deps);
  if (after && after.start === now.start) {
    try {
      await signalOne('SIGKILL');
    } catch (error) {
      return { stopped: false, detail: `SIGKILL failed: ${error.message}` };
    }
  }
  return { stopped: true, detail: `stopped PID ${now.pid} (${now.name})` };
}

module.exports = {
  listenersStrict, parseNetstat, parseWindowsNetstat, listenersOnWindows, effectiveUid, STRICT_ATTEMPTS,
  KILL_GRACE_MS, NEVER_KILL, parseLsof, isCarnivoreHealth, holderRefusal, holderError, judgePort, describeHolder, listeners, processIdentity,
  identifyHolder, killRefusal, killHolder,
};
