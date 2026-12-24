'use strict';

const cp = require('child_process');
const os = require('os');

function createPlatformServices({ platform = process.platform, app, LaunchAgentInstaller, serverManager }) {
  if (platform === 'darwin') {
    return {
      launchAgentInstaller: new LaunchAgentInstaller(),
      loginService: require('./service-control').createServiceControl({ app, execFile: cp.execFile, uid: process.getuid() }),
    };
  }
  const launchAgentInstaller = require('./inert-installer').createInertInstaller();
  if (platform === 'linux') {
    return {
      launchAgentInstaller,
      loginService: require('./service-control-systemd').createSystemdServiceControl({
        execFile: cp.execFile,
        execFileSync: cp.execFileSync,
        getSpec: () => require('../engine/spawn-env').engineUnitSpec(serverManager),
        home: os.homedir(),
        user: os.userInfo().username,
      }),
    };
  }
  if (platform === 'win32') {
    return {
      launchAgentInstaller,
      loginService: require('./service-control-wsl').createWslServiceControl({ execFile: cp.execFile, execFileSync: cp.execFileSync }),
    };
  }
  return { launchAgentInstaller, loginService: null };
}

async function showWslMissingDialog({ dialog, clipboard, details }) {
  const result = await dialog.showMessageBox({
    type: 'error',
    title: 'WSL2 required',
    message: 'Carnivore on Windows runs its engine inside WSL2.',
    detail: `${details || ''}\n\nRun in an elevated PowerShell:\n\n  wsl --install -d Ubuntu-24.04\n\nThen re-launch Carnivore.`,
    buttons: ['Copy command', 'Quit'],
    defaultId: 0,
  });
  if (result.response === 0) clipboard.writeText('wsl --install -d Ubuntu-24.04');
}

module.exports = { createPlatformServices, showWslMissingDialog };
