import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const repo = path.join(import.meta.dirname, '..', '..');
const macDir = path.join(repo, 'macOS');

const wslBridge = require(path.join(macDir, 'engine-host', 'wsl-bridge.js'));
const { createWslServiceControl } = require(path.join(macDir, 'engine-host', 'service-control-wsl.js'));
const { pickStrategy } = require(path.join(macDir, 'engine-host', 'settings.js'));
const { isServiceStrategy, STRATEGIES } = require(path.join(macDir, 'engine-host', 'constants.js'));
const platformDirs = require(path.join(macDir, 'platform-dirs.js'));
const windowChrome = require(path.join(macDir, 'window-chrome.js'));
const lifecycle = require(path.join(macDir, 'app-lifecycle-policy.js'));
const portTrust = require(path.join(macDir, 'tray-menu', 'port-trust.js'));
const localLogin = require(path.join(macDir, 'local-login.js'));
const { selectUpdater } = require(path.join(macDir, 'updater-select.js'));
const { unitRestartEngine } = require(path.join(macDir, 'engine-host', 'unit-restart.js'));

test('wsl-bridge: strips UTF-16LE NULs, prefers Carnivore distro over default, honors CARNIVORE_WSL_DISTRO', () => {
  const utf16ish = Buffer.from('\uFEFFUbuntu-24.04\r\nCarnivore\r\n', 'utf16le');
  assert.deepEqual(wslBridge.parseDistroList(utf16ish), ['Ubuntu-24.04', 'Carnivore']);

  const pickedPref = wslBridge.resolveWslDistro({ env: {}, execFileSync: () => utf16ish });
  assert.equal(pickedPref, 'Carnivore');

  const pickedDefault = wslBridge.resolveWslDistro({ env: {}, execFileSync: () => 'Ubuntu-24.04\r\nDebian\r\n' });
  assert.equal(pickedDefault, 'Ubuntu-24.04');

  const pickedOverride = wslBridge.resolveWslDistro({ env: { CARNIVORE_WSL_DISTRO: 'CustomWSL' }, execFileSync: () => { throw new Error('should not invoke wsl'); } });
  assert.equal(pickedOverride, 'CustomWSL');
});

test('wsl-bridge: UNC and Windows <-> WSL path conversion refuses traversal and control chars', () => {
  assert.equal(wslBridge.wslPathToUnc('/home/alice/carnivore-engine', 'Ubuntu-24.04'), '\\\\wsl.localhost\\Ubuntu-24.04\\home\\alice\\carnivore-engine');
  assert.equal(wslBridge.wslPathToUnc('/home/alice/../etc/passwd', 'Ubuntu-24.04'), null);
  assert.equal(wslBridge.wslPathToUnc('/a\\..\\..\\other-distro\\etc', 'Ubuntu-24.04'), null, 'must reject backslashes in POSIX paths');
  assert.equal(wslBridge.wslPathToUnc('relative/path', 'Ubuntu-24.04'), null);
  assert.equal(wslBridge.wslPathToUnc('/home/alice', '../bad'), null);
  assert.equal(wslBridge.wslPathToUnc('/home/alice\nfoo', 'Ubuntu-24.04'), null);
  assert.deepEqual(wslBridge.wslArgs('Ubuntu-24.04', ['/bin/ps', '-p', '1']), ['-d', 'Ubuntu-24.04', '--exec', '/bin/ps', '-p', '1']);

  assert.equal(wslBridge.winPathToWsl('C:\\Users\\Alice\\proj'), '/mnt/c/Users/Alice/proj');
  assert.equal(wslBridge.winPathToWsl('\\\\wsl.localhost\\Ubuntu-24.04\\home\\alice\\proj'), '/home/alice/proj');
  assert.equal(wslBridge.winPathToWsl('C:\\Users\\Alice\\..\\Secret'), null, 'must reject traversal in drive paths');
  assert.equal(wslBridge.winPathToWsl('\\\\wsl.localhost\\Ubuntu-24.04\\home\\..\\etc'), null, 'must reject traversal in UNC paths');
  assert.equal(wslBridge.winPathToWsl('/home/alice/proj'), '/home/alice/proj');
  assert.equal(wslBridge.winPathToWsl('bad\u0000path'), null);
});

test('wsl-bridge: parses WorkingDirectory and StandardOutput from systemd unit', () => {
  const unit = [
    '[Service]',
    'WorkingDirectory=/home/alice/carnivore-engine',
    'StandardOutput=append:/home/alice/.local/share/Carnivore Menubar/logs/server.log',
  ].join('\n');
  assert.deepEqual(wslBridge.parseEngineUnitPaths(unit), {
    workingDir: '/home/alice/carnivore-engine',
    logFile: '/home/alice/.local/share/Carnivore Menubar/logs/server.log',
  });
});

test('engine-host: wsl-systemd is a service strategy and default on win32 when WSL systemd answers', async () => {
  assert.ok(STRATEGIES.includes('wsl-systemd'));
  assert.equal(isServiceStrategy('wsl-systemd'), true);
  assert.equal(pickStrategy({ env: {}, wslUsable: () => true }).name, 'wsl-systemd');
  assert.equal(pickStrategy({ env: {}, wslUsable: () => false }).name, 'detached');

  const calls = [];
  const svc = createWslServiceControl({
    distro: 'Ubuntu-24.04',
    execFileSync: (exe, args, opts) => {
      calls.push({ exe, args, windowsHide: opts.windowsHide });
      if (args.includes('show-environment')) return 'PATH=/usr/bin\n';
      if (args.includes('is-enabled')) return 'enabled\n';
      return '';
    },
    execFile: (exe, args, opts, cb) => {
      calls.push({ exe, args, windowsHide: opts.windowsHide });
      cb(null, '');
    },
  });
  assert.equal(svc.usable(), true);
  assert.equal(svc.isEnabled(), true);
  assert.equal(await svc.kickstart(true), true);
  assert.equal(await svc.stop(), true);
  assert.ok(calls.every((c) => c.windowsHide === true), 'every wsl.exe call must hide console windows');

  const restartFn = unitRestartEngine({ name: 'wsl-systemd', serviceOwnsEngine: () => true }, svc);
  assert.equal(typeof restartFn, 'function');
  assert.deepEqual(await restartFn(), { restarted: true });
});

test('port-trust on win32: accepts WSL user listener, refuses root/IPv4/IPv6 squatters, fails closed when netstat or WSL fails', async () => {
  const winNetstatClean = '  TCP    127.0.0.1:5055         0.0.0.0:0              LISTENING       412\r\n';
  const winNetstatSquat = '  TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       9999\r\n';
  const winNetstatIpv6Squat = '  TCP    [::1]:8000             [::]:0                 LISTENING       8888\r\n';
  const wslLsofMine = 'p1589478\ncpython3\nu1000\n';
  const wslLsofRoot = 'p777\ncpython3\nu0\n';

  const makeExec = (netstatOut, wslOut) => (file, args, opts, cb) => {
    assert.equal(opts.windowsHide, true);
    if (file.toLowerCase().includes('netstat')) {
      if (netstatOut instanceof Error) return cb(netstatOut, '');
      return cb(null, netstatOut);
    }
    if (wslOut instanceof Error) return cb(wslOut, '');
    return cb(null, wslOut);
  };

  const mine = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(winNetstatClean, wslLsofMine) });
  assert.deepEqual(mine, [{ pid: 1589478, command: 'python3', uid: 1000 }]);
  assert.equal(portTrust.holderRefusal(mine, 1000), null);

  const root = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(winNetstatClean, wslLsofRoot) });
  assert.equal(portTrust.holderRefusal(root, 1000).reason, 'not_yours');

  const squat = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(winNetstatSquat, wslLsofMine) });
  assert.equal(squat[0].uid, null);
  assert.equal(portTrust.holderRefusal(squat, 1000).reason, 'not_yours');
  assert.equal(portTrust.holderRefusal(squat, null).reason, 'unreadable');
  assert.equal(portTrust.holderRefusal(squat, -1).reason, 'unreadable');

  const squat6 = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(winNetstatIpv6Squat, wslLsofMine) });
  assert.equal(portTrust.holderRefusal(squat6, 1000).reason, 'not_yours');

  const netstatFail = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(new Error('netstat fail'), wslLsofMine) });
  assert.equal(netstatFail, null);

  const failed = await portTrust.listeners(8000, { platform: 'win32', distro: 'Ubuntu-24.04', execFile: makeExec(winNetstatClean, new Error('wsl down')) });
  assert.equal(failed, null);
  assert.equal(portTrust.holderRefusal(failed, 1000).reason, 'unreadable');

  assert.equal(portTrust.effectiveUid('win32', { env: {}, execFileSync: () => { throw new Error('no wsl'); } }), null);

  let hostKilled = false;
  const wslKillCalls = [];
  let psCount = 0;
  const killRes = await portTrust.killHolder(8000, { pid: 1589478, uid: 1000, start: 'Sat Dec 19 15:53:51 2026', exe: 'python3', name: 'python3' }, {
    platform: 'win32',
    distro: 'Ubuntu-24.04',
    myUid: 1000,
    myPid: 1589478,
    kill: () => { hostKilled = true; },
    sleep: async () => {},
    execFile: (file, args, opts, cb) => {
      if (file.toLowerCase().includes('netstat')) return cb(null, winNetstatClean);
      if (args.includes('/usr/bin/lsof')) return cb(null, wslLsofMine);
      if (args.includes('/bin/ps')) {
        psCount += 1;
        return cb(null, psCount === 1 ? 'Sat Dec 19 15:53:51 2026 python3\n' : '');
      }
      if (args.includes('/bin/kill')) {
        wslKillCalls.push(args);
        return cb(null, '');
      }
      return cb(new Error('unexpected exec'), '');
    },
  });
  assert.equal(killRes.stopped, true);
  assert.equal(hostKilled, false, 'must never call Windows host process.kill with a WSL Linux PID');
  assert.equal(wslKillCalls.length, 1);
  assert.ok(wslKillCalls[0].includes('--exec') && wslKillCalls[0].includes('/bin/kill') && wslKillCalls[0].includes('-TERM'));
});

test('local-login on win32: resolves POSIX door path and sends request on stdin (never argv)', async () => {
  const p = localLogin.doorPath('/home/alice/.local/share/Carnivore', '/home/alice', 'door-1234abcd.sock', 'win32');
  assert.equal(p, '/home/alice/.carnivore/fed/door-1234abcd.sock');

  let capturedArgv = null;
  let capturedStdin = '';
  const fakeSpawn = (_exe, argv, opts) => {
    capturedArgv = argv;
    assert.equal(opts.windowsHide, true);
    const child = new EventEmitter();
    child.stdout = new EventEmitter();
    child.stdin = {
      end(data) {
        capturedStdin = String(data);
        setImmediate(() => {
          child.stdout.emit('data', Buffer.from('{"access_token":"tok-a","refresh_token":"tok-r","expires_in":900}\n'));
          child.emit('close', 0);
        });
      },
    };
    child.kill = () => {};
    return child;
  };
  const reply = await localLogin.doorCall(p, { op: 'login' }, { platform: 'win32', distro: 'Ubuntu-24.04', spawn: fakeSpawn });
  assert.deepEqual(reply, { access_token: 'tok-a', refresh_token: 'tok-r', expires_in: 900 });
  assert.equal(capturedStdin, '{"op":"login"}\n');
  assert.ok(!capturedArgv.join(' ').includes('login'), 'request must ride stdin, never argv');
});

test('win32 platform dirs, window chrome, lifecycle policy, and notify-only updater', () => {
  const env = { LOCALAPPDATA: 'C:\\Users\\Alice\\AppData\\Local' };
  assert.equal(platformDirs.dataRoot('win32', env, 'C:\\Users\\Alice'), 'C:\\Users\\Alice\\AppData\\Local');
  assert.ok(platformDirs.logRoot('win32', env, 'C:\\Users\\Alice').endsWith(path.join('Carnivore', 'Logs')));
  assert.ok(platformDirs.cacheRoot('win32', env, 'C:\\Users\\Alice').endsWith(path.join('Carnivore', 'Cache')));

  const chrome = windowChrome.chromeOptions('main', 'win32');
  assert.equal(chrome.titleBarStyle, 'default');
  assert.equal('trafficLightPosition' in chrome, false);
  assert.deepEqual(windowChrome.chromeState({ isFullScreen: () => false }, 'win32'), {
    titleBar: 'default',
    inset: { top: 0, left: 0 },
    fullScreen: false,
  });

  assert.deepEqual(lifecycle.windowCloseDecision({ platform: 'win32' }), { quitApp: true });
  assert.deepEqual(lifecycle.quitGateDecision({ realQuit: false, systemQuit: false, platform: 'win32' }), { allowQuit: true, hideApp: false });

  const upd = selectUpdater({ platform: 'win32', app: { getVersion: () => '1.16.13' }, shell: { openExternal: async () => {} }, net: { fetch: async () => {} } });
  assert.equal(typeof upd.openRelease, 'function');
});
