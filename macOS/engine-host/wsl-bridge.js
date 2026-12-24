'use strict';

const cp = require('child_process');
const path = require('path');

const WSL_TIMEOUT_MS = 8000;
const PREFERRED_DISTRO = 'Carnivore';
const DISTRO_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;

let cachedIdentity = null;

function resolveWslExe(env = process.env) {
  if (env.CARNIVORE_WSL_EXE && String(env.CARNIVORE_WSL_EXE).trim()) {
    return String(env.CARNIVORE_WSL_EXE).trim();
  }
  const sysRoot = env.SystemRoot || env.SYSTEMROOT || 'C:\\Windows';
  return path.win32.join(sysRoot, 'System32', 'wsl.exe');
}

function cleanWslOutput(raw) {
  if (Buffer.isBuffer(raw)) {
    const isUtf16Le = (raw.length >= 2 && raw[0] === 0xff && raw[1] === 0xfe)
      || (raw.length >= 2 && raw[1] === 0x00 && raw.includes(0x00));
    const text = raw.toString(isUtf16Le ? 'utf16le' : 'utf8');
    return text.replace(/\u0000/g, '').replace(/^\uFEFF/, '');
  }
  return String(raw || '').replace(/\u0000/g, '').replace(/^\uFEFF/, '');
}

function parseDistroList(raw) {
  return cleanWslOutput(raw)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => DISTRO_NAME_RE.test(line));
}

function resolveWslDistro(opts = {}) {
  const env = opts.env || process.env;
  const execFileSync = opts.execFileSync || cp.execFileSync;
  const override = env.CARNIVORE_WSL_DISTRO && String(env.CARNIVORE_WSL_DISTRO).trim();
  if (override && DISTRO_NAME_RE.test(override)) return override;
  try {
    const raw = execFileSync(resolveWslExe(env), ['--list', '--quiet'], {
      timeout: WSL_TIMEOUT_MS,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    const distros = parseDistroList(raw);
    if (distros.length === 0) return null;
    if (distros.includes(PREFERRED_DISTRO)) return PREFERRED_DISTRO;
    return distros[0];
  } catch (_err) {
    return null;
  }
}

function wslArgs(distro, argv) {
  const args = [];
  if (distro && DISTRO_NAME_RE.test(distro)) args.push('-d', distro);
  args.push('--exec', ...argv);
  return args;
}

function execWslSync(argv, opts = {}) {
  const env = opts.env || process.env;
  const execFileSync = opts.execFileSync || cp.execFileSync;
  const distro = opts.distro !== undefined ? opts.distro : resolveWslDistro({ env, execFileSync });
  try {
    const out = execFileSync(resolveWslExe(env), wslArgs(distro, argv), {
      encoding: 'utf8',
      timeout: opts.timeout || WSL_TIMEOUT_MS,
      windowsHide: true,
      input: opts.input,
      stdio: [opts.input !== undefined ? 'pipe' : 'ignore', 'pipe', 'pipe'],
    });
    return { ok: true, stdout: cleanWslOutput(out), code: 0 };
  } catch (err) {
    return {
      ok: false,
      stdout: err && err.stdout ? cleanWslOutput(err.stdout) : '',
      code: (err && (err.status ?? err.code)) || 'ERR',
    };
  }
}

function execWsl(argv, opts = {}) {
  const env = opts.env || process.env;
  const execFile = opts.execFile || cp.execFile;
  const distro = opts.distro !== undefined ? opts.distro : resolveWslDistro({ env });
  return new Promise((resolve) => {
    execFile(resolveWslExe(env), wslArgs(distro, argv), {
      encoding: 'utf8',
      timeout: opts.timeout || WSL_TIMEOUT_MS,
      windowsHide: true,
    }, (err, stdout) => {
      if (err) {
        resolve({ ok: false, stdout: cleanWslOutput(stdout || ''), code: err.code ?? 1 });
      } else {
        resolve({ ok: true, stdout: cleanWslOutput(stdout || ''), code: 0 });
      }
    });
  });
}

function readWslIdentity(opts = {}) {
  const custom = Boolean(opts.env || opts.execFileSync);
  if (!custom && !opts.refresh && cachedIdentity) return cachedIdentity;
  const env = opts.env || process.env;
  const execFileSync = opts.execFileSync || cp.execFileSync;
  const distro = resolveWslDistro({ env, execFileSync });
  if (!distro) return null;
  const res = execWslSync(
    ['/bin/sh', '-c', 'printf "%s\\n%s\\n%s\\n" "$(id -un)" "$(id -u)" "$HOME"'],
    { distro, env, execFileSync },
  );
  if (!res.ok) return null;
  const lines = res.stdout.trim().split(/\r?\n/);
  const user = (lines[0] || '').trim();
  const uid = parseInt((lines[1] || '').trim(), 10);
  const home = (lines[2] || '').trim();
  if (!user || !Number.isInteger(uid) || !home.startsWith('/')) return null;
  const identity = { distro, user, uid, home };
  if (!custom) cachedIdentity = identity;
  return identity;
}

function wslPathToUnc(linuxPath, distro) {
  // eslint-disable-next-line no-control-regex
  if (typeof linuxPath !== 'string' || !linuxPath.startsWith('/') || linuxPath.includes('\\') || /[\u0000-\u001f\u007f]/.test(linuxPath)) return null;
  if (typeof distro !== 'string' || !DISTRO_NAME_RE.test(distro)) return null;
  const parts = linuxPath.split('/').filter(Boolean);
  if (parts.some((seg) => seg === '..' || seg === '.')) return null;
  return `\\\\wsl.localhost\\${distro}${parts.length ? `\\${parts.join('\\')}` : ''}`;
}

function winPathToWsl(winPath) {
  // eslint-disable-next-line no-control-regex
  if (typeof winPath !== 'string' || !winPath.trim() || /[\u0000-\u001f\u007f]/.test(winPath)) return null;
  const s = winPath.trim();
  const hasTraversal = (p) => p.split('/').some((seg) => seg === '..');
  const unc = /^\\\\wsl(?:\.localhost|\$)\\[^\\]+(.*)$/i.exec(s);
  if (unc) {
    const rest = (unc[1] || '').replace(/\\/g, '/');
    if (hasTraversal(rest)) return null;
    return rest.startsWith('/') ? rest : `/${rest}`;
  }
  const drive = /^([A-Za-z]):[\\/](.*)$/.exec(s);
  if (drive) {
    const rest = drive[2].replace(/\\/g, '/').replace(/\/+$/, '');
    if (hasTraversal(rest)) return null;
    return rest ? `/mnt/${drive[1].toLowerCase()}/${rest}` : `/mnt/${drive[1].toLowerCase()}`;
  }
  if (s.startsWith('/') && !s.includes('\\') && !hasTraversal(s)) return s;
  return null;
}

function parseEngineUnitPaths(unitText) {
  let workingDir = null;
  let logFile = null;
  for (const rawLine of String(unitText || '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (line.startsWith('WorkingDirectory=')) {
      workingDir = line.slice('WorkingDirectory='.length).trim().replace(/^"(.*)"$/, '$1');
    } else if (line.startsWith('StandardOutput=append:')) {
      logFile = line.slice('StandardOutput=append:'.length).trim();
    }
  }
  return { workingDir, logFile };
}

function readWslEngineMeta(opts = {}) {
  const id = readWslIdentity(opts);
  if (!id) return null;
  const res = execWslSync(
    ['/bin/sh', '-c', 'cat "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/carnivore-engine.service" 2>/dev/null || true'],
    { distro: id.distro, env: opts.env, execFileSync: opts.execFileSync },
  );
  const parsed = res.ok ? parseEngineUnitPaths(res.stdout) : { workingDir: null, logFile: null };
  const linuxDir = parsed.workingDir || `${id.home}/carnivore-engine`;
  const linuxLogFile = parsed.logFile || `${id.home}/.local/share/Carnivore Menubar/logs/server.log`;
  const uncDir = wslPathToUnc(linuxDir, id.distro);
  if (!uncDir) return null;
  return {
    ...id,
    linuxDir,
    uncDir,
    linuxLogFile,
    uncLogFile: wslPathToUnc(linuxLogFile, id.distro),
  };
}

function resetCache() { cachedIdentity = null; }

module.exports = {
  WSL_TIMEOUT_MS,
  PREFERRED_DISTRO,
  DISTRO_NAME_RE,
  resolveWslExe,
  cleanWslOutput,
  parseDistroList,
  resolveWslDistro,
  wslArgs,
  execWslSync,
  execWsl,
  readWslIdentity,
  wslPathToUnc,
  winPathToWsl,
  parseEngineUnitPaths,
  readWslEngineMeta,
  resetCache,
};
