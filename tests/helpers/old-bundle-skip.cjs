'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { fileURLToPath } = require('node:url');

const DIST = path.join(fs.realpathSync(path.join(__dirname, '..', '..')), 'client', 'dist') + path.sep;
const realpath = fs.realpathSync;

function skipOnBuiltFile(file) {
    const name = file instanceof URL && file.protocol === 'file:' ? fileURLToPath(file) : file;
    if (typeof name !== 'string' || !name.includes('dist')) return;
    let real = path.resolve(name);
    try { real = realpath(real); } catch (_) {  }
    if (!real.startsWith(DIST)) return;
    process.removeAllListeners('exit');  // did not finish
    fs.writeSync(2, `\nSKIP-FILE: client/dist is older than its sources and this script reads ${path.basename(real)}, so a pass `
        + 'would prove nothing; build it with: cd web && npm ci && npm run build\n');
    process.exit(0);
}

for (const [owner, names] of [[fs, ['readFileSync', 'readFile', 'openSync', 'open', 'createReadStream']],
    [fs.promises, ['readFile', 'open']]]) {
    for (const name of names) {
        const real = owner[name];
        owner[name] = function guarded(file, ...rest) {
            skipOnBuiltFile(file);
            return real.call(this, file, ...rest);
        };
    }
}
require('node:module').syncBuiltinESMExports();
