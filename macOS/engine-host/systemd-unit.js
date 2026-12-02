'use strict';

const SERVICE_UNIT = 'carnivore-engine.service';
const UNIT_ENV_KEYS = Object.freeze(['PATH', 'HOST', 'LANG', 'LC_ALL', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'CARNIVORE_STATE_DIR', 'CLOUDE_STATE_DIR', 'CLOUDE_APP_VERSION', 'CARNIVORE_LOG_FILE', 'CARNIVORE_BUNDLED_TMUX',
  'CARNIVORE_TMUX_STAGE_DIR', 'CARNIVORE_PAYLOAD_PYTHON', 'PYTHONNOUSERSITE', 'PYTHONPYCACHEPREFIX', 'PYTHONDONTWRITEBYTECODE']);

function plain(name, value) {
  if (typeof value !== 'string' || value === '' || /[\u0000-\u001f\u007f]/.test(value)) throw new Error(`systemd unit: ${name} is empty or has a control character`);
  return value;
}

function quote(word, expand = false) {
  const esc = word.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/%/g, '%%');
  return `"${expand ? esc.replace(/\$/g, '$$$$') : esc}"`;
}

function buildUnit({ python, cwd, logFile, env = {} }) {
  const lines = [];
  for (const key of UNIT_ENV_KEYS) {
    if (env[key] === undefined || env[key] === null) continue;
    lines.push(`Environment=${quote(`${key}=${plain(key, String(env[key]))}`)}`);
  }
  return [
    '[Unit]',
    'Description=Carnivore engine',
    'After=network.target',
    '',
    '[Service]',
    'Type=simple',
    `WorkingDirectory=${plain('cwd', cwd).replace(/%/g, '%%')}`,
    `ExecStart=${quote(plain('python', python), true)} -m src.main`,
    ...lines,
    `StandardOutput=append:${plain('logFile', logFile).replace(/%/g, '%%')}`,
    `StandardError=append:${logFile.replace(/%/g, '%%')}`,
    'KillMode=process',
    'Restart=on-failure',
    'RestartSec=10',
    '',
    '[Install]',
    'WantedBy=default.target',
    '',
  ].join('\n');
}

module.exports = { SERVICE_UNIT, UNIT_ENV_KEYS, buildUnit, quote };
