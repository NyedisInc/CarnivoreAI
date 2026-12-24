'use strict';


const fs = require('fs');
const os = require('os');
const path = require('path');
const { dataRoot } = require('./platform-dirs');
const { ensureDirMode } = require('./engine/fs-perms');
const {
  MENUBAR_STATE_DIR_NAME,
  LEGACY_MENUBAR_STATE_DIR_NAMES,
} = require('./product-identity');

const OPT_OUT_ENV_VAR = 'CARNIVORE_KEEP_LEGACY_USERDATA';

function relocateUserData(appModule, platform = process.platform) {
  const supportDir = dataRoot(platform);
  const newDir = path.join(supportDir, MENUBAR_STATE_DIR_NAME);

  if (platform === 'linux' || platform === 'win32') {
    if (platform === 'linux') {
      ensureDirMode(newDir, undefined, { log: (m) => console.warn(m) });
    } else {
      fs.mkdirSync(newDir, { recursive: true });
    }
    appModule.setPath('userData', newDir);
    return { migrated: false, usingLegacyPath: false, dir: newDir };
  }
  const legacyDir = path.join(supportDir, LEGACY_MENUBAR_STATE_DIR_NAMES[0]);

  if (process.env[OPT_OUT_ENV_VAR]) {
    console.log(`[userdata] ${OPT_OUT_ENV_VAR} is set; staying on the legacy directory: ${legacyDir}`);
    appModule.setPath('userData', legacyDir);
    return { migrated: false, usingLegacyPath: true, dir: legacyDir };
  }

  const newExists = fs.existsSync(newDir);
  const legacyExists = fs.existsSync(legacyDir);

  if (newExists) {
    if (legacyExists) {
      console.log(`[userdata] both ${newDir} and ${legacyDir} exist; using the new one, leaving the legacy one in place`);
    }
    appModule.setPath('userData', newDir);
    return { migrated: false, usingLegacyPath: false, dir: newDir };
  }

  if (!legacyExists) {
    appModule.setPath('userData', newDir);
    return { migrated: false, usingLegacyPath: false, dir: newDir };
  }

  try {
    fs.renameSync(legacyDir, newDir);
    console.log(`[userdata] migrated ${legacyDir} -> ${newDir}`);
    appModule.setPath('userData', newDir);
    return { migrated: true, usingLegacyPath: false, dir: newDir };
  } catch (err) {
    console.warn(`[userdata] could not migrate ${legacyDir} -> ${newDir} (${err.message}); staying on the legacy directory`);
    appModule.setPath('userData', legacyDir);
    return { migrated: false, usingLegacyPath: true, dir: legacyDir };
  }
}

module.exports = { relocateUserData, OPT_OUT_ENV_VAR };
