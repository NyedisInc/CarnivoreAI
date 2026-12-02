'use strict';

const fs = require('fs');
const path = require('path');
const { SERVICE_UNIT, buildUnit } = require('./systemd-unit');

const STRATEGY = 'systemd-user';
const CALL_TIMEOUT_MS = 5000;
const STATUS_TTL_MS = 3000;
const STATUS_FAIL_TTL_MS = 30000;

function userUnitDir(env, home) {
  const base = env.XDG_CONFIG_HOME && path.isAbsolute(env.XDG_CONFIG_HOME) ? env.XDG_CONFIG_HOME : path.join(home, '.config');
  return path.join(base, 'systemd', 'user');
}

function createSystemdServiceControl({ execFile, execFileSync, getSpec, home, user = '', env = process.env, fsImpl = fs }) {
  const dir = userUnitDir(env, home);
  const unitPath = path.join(dir, SERVICE_UNIT);
  const sctl = (args) => {
    try {
      return { ok: true, out: String(execFileSync('systemctl', ['--user', ...args], { encoding: 'utf8', timeout: CALL_TIMEOUT_MS, stdio: ['ignore', 'pipe', 'pipe'] })).trim() };
    } catch (err) {
      return { ok: false, out: err && err.stdout ? String(err.stdout).trim() : '', code: err && err.code };
    }
  };
  let cached = null;
  const readStatus = () => {
    const r = sctl(['is-enabled', SERVICE_UNIT]);
    if (r.ok) return r.out === 'enabled' || r.out === 'enabled-runtime' ? 'enabled' : 'unknown';
    if (r.code === 'ENOENT') return 'unknown';
    if (r.out === 'disabled') return 'not-registered';
    return r.out === '' ? 'not-found' : 'unknown';
  };
  const status = () => {
    if (cached && Date.now() < cached.until) return cached.value;
    const value = readStatus();
    cached = { value, until: Date.now() + (value === 'unknown' ? STATUS_FAIL_TTL_MS : STATUS_TTL_MS) };
    return value;
  };
  const fresh = () => { cached = null; return status(); };
  const writeUnit = () => {
    const spec = getSpec();
    const text = buildUnit(spec);
    const logDir = path.dirname(spec.logFile);
    fsImpl.mkdirSync(logDir, { recursive: true, mode: 0o700 });
    fsImpl.closeSync(fsImpl.openSync(spec.logFile, 'a', 0o600));
    let same = false;
    try { same = fsImpl.readFileSync(unitPath, 'utf8') === text; } catch (err) { same = false; }
    if (same) return false;
    fsImpl.mkdirSync(dir, { recursive: true });
    const tmp = `${unitPath}.${process.pid}.tmp`;
    fsImpl.writeFileSync(tmp, text, { mode: 0o644 });
    fsImpl.renameSync(tmp, unitPath);
    return true;
  };
  return {
    strategy: STRATEGY,
    unitPath,
    status,
    isEnabled: () => status() === 'enabled',
    usable: () => sctl(['show-environment']).ok,
    syncUnit: () => {
      const changed = writeUnit();
      if (changed) sctl(['daemon-reload']);
      return changed;
    },
    register: () => {
      writeUnit();
      sctl(['daemon-reload']);
      sctl(['enable', '--now', SERVICE_UNIT]);
      return fresh();
    },
    unregister: () => {
      sctl(['disable', '--now', SERVICE_UNIT]);
      try { fsImpl.unlinkSync(unitPath); } catch (err) { if (err.code !== 'ENOENT') throw err; }
      sctl(['daemon-reload']);
      return fresh();
    },
    stop: () => new Promise((resolve) => { execFile('systemctl', ['--user', 'stop', SERVICE_UNIT], (err) => { cached = null; resolve(!err); }); }),
    kickstart: (kill = false) => new Promise((resolve) => { execFile('systemctl', ['--user', kill ? 'restart' : 'start', SERVICE_UNIT], (err) => resolve(!err)); }),
    linger: () => {
      try {
        const out = String(execFileSync('loginctl', ['show-user', user, '-p', 'Linger', '--value'], { encoding: 'utf8', timeout: CALL_TIMEOUT_MS, stdio: ['ignore', 'pipe', 'ignore'] })).trim();
        return out === 'yes' || out === 'no' ? out : 'unknown';
      } catch (err) { return 'unknown'; }
    },
    enableLinger: () => {
      try {
        execFileSync('loginctl', ['enable-linger', user], { timeout: CALL_TIMEOUT_MS, stdio: 'ignore' });
        return { ok: true, message: 'linger is on' };
      } catch (err) { return { ok: false, message: `could not enable linger; run: sudo loginctl enable-linger ${user}` }; }
    },
  };
}

module.exports = { createSystemdServiceControl, userUnitDir, STRATEGY };
