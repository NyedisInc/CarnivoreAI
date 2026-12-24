'use strict';

const wsl = require('./wsl-bridge');
const { SERVICE_UNIT } = require('./systemd-unit');

const STRATEGY = 'wsl-systemd';
const STATUS_TTL_MS = 3000;
const STATUS_FAIL_TTL_MS = 30000;

function createWslServiceControl(deps = {}) {
  const env = deps.env || process.env;
  const execFile = deps.execFile;
  const execFileSync = deps.execFileSync;
  const getDistro = () => (deps.distro !== undefined ? deps.distro : wsl.resolveWslDistro({ env, execFileSync }));

  const sctl = (args) => {
    const distro = getDistro();
    if (!distro) return { ok: false, stdout: '', code: 'NO_WSL' };
    return wsl.execWslSync(['systemctl', '--user', ...args], { distro, env, execFileSync });
  };

  let cached = null;
  const readStatus = () => {
    const r = sctl(['is-enabled', SERVICE_UNIT]);
    const out = r.stdout.trim();
    if (r.ok) return out === 'enabled' || out === 'enabled-runtime' ? 'enabled' : 'unknown';
    if (r.code === 'NO_WSL' || r.code === 'ENOENT') return 'unknown';
    if (out === 'disabled') return 'not-registered';
    return out === '' ? 'not-found' : 'unknown';
  };
  const status = () => {
    if (cached && Date.now() < cached.until) return cached.value;
    const value = readStatus();
    cached = { value, until: Date.now() + (value === 'unknown' ? STATUS_FAIL_TTL_MS : STATUS_TTL_MS) };
    return value;
  };
  const fresh = () => { cached = null; return status(); };

  return {
    strategy: STRATEGY,
    distro: getDistro,
    uid: () => {
      const id = wsl.readWslIdentity({ env, execFileSync });
      return id ? id.uid : null;
    },
    status,
    isEnabled: () => status() === 'enabled',
    usable: () => sctl(['show-environment']).ok,
    syncUnit: () => false,
    register: () => {
      sctl(['daemon-reload']);
      sctl(['enable', '--now', SERVICE_UNIT]);
      return fresh();
    },
    unregister: () => {
      sctl(['disable', '--now', SERVICE_UNIT]);
      return fresh();
    },
    stop: async () => {
      const distro = getDistro();
      if (!distro) return false;
      const res = await wsl.execWsl(['systemctl', '--user', 'stop', SERVICE_UNIT], { distro, env, execFile });
      cached = null;
      return res.ok;
    },
    kickstart: async (kill = false) => {
      const distro = getDistro();
      if (!distro) return false;
      const res = await wsl.execWsl(['systemctl', '--user', kill ? 'restart' : 'start', SERVICE_UNIT], { distro, env, execFile });
      cached = null;
      return res.ok;
    },
    linger: () => {
      const id = wsl.readWslIdentity({ env, execFileSync });
      if (!id) return 'unknown';
      const res = wsl.execWslSync(['loginctl', 'show-user', id.user, '-p', 'Linger', '--value'], { distro: id.distro, env, execFileSync });
      const val = res.ok ? res.stdout.trim() : '';
      return val === 'yes' || val === 'no' ? val : 'unknown';
    },
    enableLinger: () => {
      const id = wsl.readWslIdentity({ env, execFileSync });
      if (!id) return { ok: false, message: 'WSL2 distro not reachable' };
      const res = wsl.execWslSync(['loginctl', 'enable-linger', id.user], { distro: id.distro, env, execFileSync });
      return res.ok
        ? { ok: true, message: 'linger is on' }
        : { ok: false, message: `could not enable linger; run in WSL: sudo loginctl enable-linger ${id.user}` };
    },
  };
}

module.exports = { createWslServiceControl, STRATEGY };
