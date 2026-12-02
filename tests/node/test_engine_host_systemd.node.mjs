import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import Module from 'node:module';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const macDir = path.join(root, 'macOS');
const require = Module.createRequire(path.join(macDir, 'x.js'));
const host = (f) => require(path.join(macDir, 'engine-host', f));
const queue = [];
function t(name, fn) { queue.push([name, fn]); }
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'engine-systemd-'));

function control(answers = {}) {
  const home = tmp();
  const calls = [];
  const fake = (args) => {
    const key = args.join(' ');
    calls.push(key);
    const a = answers[key];
    if (a && a.fail) { const e = new Error('fail'); e.stdout = a.out || ''; e.code = a.code || 1; throw e; }
    return a ? a.out || '' : '';
  };
  const logFile = path.join(home, '.local', 'share', 'Carnivore Menubar', 'logs', 'server.log');
  const spec = { python: path.join(home, 'Carnivore Menubar', 'payload', 'bin', 'python3'), cwd: path.join(home, '.local', 'share', 'Carnivore Menubar', 'server'), logFile,
    env: { PATH: '/usr/bin:/bin', PYTHONNOUSERSITE: '1', CARNIVORE_TMUX_STAGE_DIR: '/s/tmux', TOTP_SECRET: 'must-not-appear', API_TOKEN: 'must-not-appear', CARNIVORE_LOG_FILE: logFile } };
  const { createSystemdServiceControl } = host('service-control-systemd.js');
  const service = createSystemdServiceControl({
    execFile: (cmd, args, cb) => { calls.push(`async ${args.join(' ')}`); cb(null); },
    execFileSync: (cmd, args) => fake(cmd === 'systemctl' ? args.slice(1) : [cmd, ...args]),
    getSpec: () => spec, home, user: 'operator', env: {},
  });
  return { service, calls, home, spec };
}

t('a $ is doubled in ExecStart only, never in Environment=', () => {
  const { buildUnit } = host('systemd-unit.js');
  const text = buildUnit({ python: '/a$b/python3', cwd: '/d', logFile: '/d/l', env: { PATH: '/x$y:/bin' } });
  assert.ok(text.includes('ExecStart="/a$$b/python3"'));
  assert.ok(text.includes('Environment="PATH=/x$y:/bin"'));
});

t('a status read is reused briefly: one systemctl call for repeated isEnabled', () => {
  const { service, calls } = control({ 'is-enabled carnivore-engine.service': { out: 'enabled' } });
  service.isEnabled(); service.isEnabled(); service.isEnabled();
  assert.equal(calls.filter((c) => c.startsWith('is-enabled')).length, 1);
});

t('unit restart: only a registered systemd-user host gets one, and it rewrites the unit before restarting', async () => {
  const { unitRestartEngine } = host('unit-restart.js');
  assert.equal(unitRestartEngine({ name: 'detached', serviceOwnsEngine: () => true }, {}), undefined);
  assert.equal(unitRestartEngine({ name: 'systemd-user', serviceOwnsEngine: () => false }, {}), undefined);
  assert.equal(unitRestartEngine({ name: 'launchd-agent', serviceOwnsEngine: () => true }, {}), undefined);
  const order = [];
  const run = unitRestartEngine({ name: 'systemd-user', serviceOwnsEngine: () => true }, { syncUnit: () => order.push('sync'), kickstart: async (k) => { order.push(`kick:${k}`); return true; } });
  assert.deepEqual(await run(), { restarted: true });
  assert.deepEqual(order, ['sync', 'kick:true']);
});

t('unit text: KillMode=process, restart on failure, spaced paths quoted, appended log, no UMask, no secret', () => {
  const { service, spec } = control();
  service.register();
  const text = fs.readFileSync(service.unitPath, 'utf8');
  for (const line of ['KillMode=process', 'Restart=on-failure', 'RestartSec=10', 'WantedBy=default.target', 'Type=simple',
    `WorkingDirectory=${spec.cwd}`, `ExecStart="${spec.python}" -m src.main`, `StandardOutput=append:${spec.logFile}`, `StandardError=append:${spec.logFile}`,
    'Environment="PYTHONNOUSERSITE=1"', 'Environment="CARNIVORE_TMUX_STAGE_DIR=/s/tmux"', `Environment="CARNIVORE_LOG_FILE=${spec.logFile}"`]) {
    assert.ok(text.split('\n').includes(line), `missing line: ${line}`);
  }
  assert.ok(!/TOTP|API_TOKEN|must-not-appear/.test(text), 'a secret reached the world-readable unit');
  assert.ok(!/UMask/.test(text), 'UMask would be inherited by every tmux pane');
  assert.ok(spec.cwd.includes('Carnivore Menubar'));
  assert.equal(fs.statSync(service.unitPath).mode & 0o777, 0o644);
  assert.equal(fs.statSync(spec.logFile).mode & 0o777, 0o600);
  assert.equal(fs.statSync(path.dirname(spec.logFile)).mode & 0o777, 0o700);
});

t('unit text: a newline in a path is refused, % and $ are escaped', () => {
  const { buildUnit } = host('systemd-unit.js');
  assert.throws(() => buildUnit({ python: '/p/py\nExecStartPost=/bin/evil', cwd: '/c', logFile: '/l' }), /control character/);
  const text = buildUnit({ python: '/p/100%/py$x', cwd: '/c', logFile: '/l/100%.log' });
  assert.ok(text.includes('ExecStart="/p/100%%/py$$x" -m src.main'));
  assert.ok(text.includes('StandardOutput=append:/l/100%%.log'));
  assert.ok(/^WorkingDirectory=\/c$/m.test(text), 'WorkingDirectory must not be quoted (systemd: path is not absolute)');
});

t('register: unit written, then daemon-reload, then enable --now, in that order; kickstart and unregister', () => {
  const { service, calls } = control({ 'is-enabled carnivore-engine.service': { out: 'enabled' } });
  assert.equal(service.register(), 'enabled');
  const reload = calls.indexOf('daemon-reload');
  const enable = calls.indexOf('enable --now carnivore-engine.service');
  assert.ok(reload >= 0 && enable > reload, calls.join(' | '));
  assert.ok(fs.existsSync(service.unitPath));
  return service.kickstart(true).then(async () => {
    await service.kickstart(false);
    await service.stop();
    assert.deepEqual(calls.filter((c) => c.startsWith('async')), ['async --user restart carnivore-engine.service', 'async --user start carnivore-engine.service', 'async --user stop carnivore-engine.service']);
    service.unregister();
    assert.ok(!fs.existsSync(service.unitPath));
    assert.ok(calls.includes('disable --now carnivore-engine.service'));
  });
});

t('syncUnit: rewrites and reloads only when the text changed (an update moved the interpreter)', () => {
  const { service, calls, spec } = control();
  assert.equal(service.syncUnit(), true);
  assert.equal(service.syncUnit(), false);
  assert.equal(calls.filter((c) => c === 'daemon-reload').length, 1);
  spec.python = '/new/python3';
  assert.equal(service.syncUnit(), true);
  assert.equal(calls.filter((c) => c === 'daemon-reload').length, 2);
});

t('status: enabled, disabled, no unit, no systemctl, usable', () => {
  const answers = { 'is-enabled carnivore-engine.service': { out: 'enabled' }, 'show-environment': { out: 'HOME=/h' } };
  assert.equal(control(answers).service.status(), 'enabled');
  assert.equal(control(answers).service.usable(), true);
  assert.equal(control({ 'is-enabled carnivore-engine.service': { fail: true, out: 'disabled' } }).service.status(), 'not-registered');
  assert.equal(control({ 'is-enabled carnivore-engine.service': { fail: true } }).service.status(), 'not-found');
  assert.equal(control({ 'is-enabled carnivore-engine.service': { fail: true, code: 'ENOENT' } }).service.status(), 'unknown');
  assert.equal(control({ 'show-environment': { fail: true } }).service.usable(), false);
  const c = control({ 'loginctl show-user operator -p Linger --value': { out: 'no' } });
  assert.equal(c.service.linger(), 'no');
  const refused = control({ 'loginctl enable-linger operator': { fail: true } }).service.enableLinger();
  assert.equal(refused.ok, false);
  assert.match(refused.message, /sudo loginctl enable-linger operator/);
});

t('strategy pick: systemd-user is the default only when a user systemd answers; explicit settings win', () => {
  const { pickStrategy } = host('settings.js');
  assert.equal(pickStrategy({ env: {}, systemdUsable: () => true }).name, 'systemd-user');
  assert.equal(pickStrategy({ env: {}, systemdUsable: () => false }).name, 'detached');
  assert.equal(pickStrategy({ env: {} }).name, 'detached');
  assert.equal(pickStrategy({ env: { CARNIVORE_ENGINE_HOST: 'detached' }, systemdUsable: () => true }).name, 'detached');
  assert.equal(pickStrategy({ env: { CARNIVORE_ENGINE_HOST: 'systemd-user' } }).name, 'systemd-user');
  const { createEngineHost } = host('index.js');
  const service = { isEnabled: () => true };
  assert.equal(createEngineHost({ name: 'systemd-user', service }).serviceOwnsEngine(), true);
  assert.equal(createEngineHost({ name: 'systemd-user', service }).survivesQuit(), true);
});

t('strategy start: the unit is refreshed before the engine is awaited', async () => {
  const order = [];
  const service = { isEnabled: () => true, syncUnit: () => { order.push('sync'); return true; }, kickstart: async () => true };
  const manager = { getHealth: async () => { order.push('health'); return { version: '1' }; }, getBundleVersion: () => '1', start: async () => { order.push('start'); } };
  await host('strategies/systemd-user.js').start(manager, { service, log: () => {} });
  assert.deepEqual(order, ['sync', 'health', 'start']);
});

t('headless installer writes the same unit (KillMode=process, quoted spaced log path, no secrets) and reloads before enable', () => {
  const home = tmp();
  const bin = path.join(home, 'bin');
  fs.mkdirSync(bin);
  const log = path.join(home, 'calls.log');
  fs.writeFileSync(path.join(bin, 'systemctl'), `#!/bin/sh\necho "$@" >> "${log}"\ncase "$*" in *show-environment*) echo A=b;; esac\n`, { mode: 0o755 });
  const env = { PATH: `${bin}:${process.env.PATH}`, HOME: home, XDG_DATA_HOME: path.join(home, 'data dir'), TOTP_SECRET: 'must-not-appear', SYSTEMCTL: path.join(bin, 'systemctl') };
  const py = path.join(home, 'py3'); fs.writeFileSync(py, '#!/bin/sh\n', { mode: 0o755 });
  execFileSync('bash', [path.join(root, 'scripts', 'linux', 'install-engine-unit.sh'), '--python', py, '--cwd', home], { env, stdio: 'pipe' });
  const text = fs.readFileSync(path.join(home, '.config', 'systemd', 'user', 'carnivore-engine.service'), 'utf8');
  const logFile = path.join(home, 'data dir', 'Carnivore Menubar', 'logs', 'server.log');
  for (const line of ['KillMode=process', 'Restart=on-failure', `WorkingDirectory=${home}`, `StandardOutput=append:${logFile}`, `Environment="CARNIVORE_LOG_FILE=${logFile}"`]) {
    assert.ok(text.split('\n').includes(line), `missing line: ${line}`);
  }
  assert.ok(!/TOTP|must-not-appear/.test(text));
  assert.equal(fs.statSync(logFile).mode & 0o777, 0o600);
  const calls = fs.readFileSync(log, 'utf8').split('\n');
  assert.ok(calls.indexOf('--user daemon-reload') >= 0 && calls.indexOf('--user enable --now carnivore-engine.service') > calls.indexOf('--user daemon-reload'));
});

(async () => {
  let failed = 0;
  for (const [name, fn] of queue) {
    try { await fn(); console.log(`ok - ${name}`); } catch (err) { failed += 1; console.log(`not ok - ${name}\n${err && err.stack}`); }
  }
  process.exit(failed ? 1 : 0);
})();
