// agrees with whatever it was built to agree with.

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import { installCloudeWeb } from './helpers/cloude-web-sandbox.mjs';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

function read(relative) {
    return fs.readFileSync(path.join(ROOT, relative), 'utf8');
}

test('the committed bundle contains hashchange', () => {
    const bundle = read('client/dist/app.js');
    assert.ok(
        bundle.includes('hashchange'),
        'client/dist/app.js has no hashchange listener - the #catalog and '
        + '#ledger hash routes are not wired on a real boot. Run `npm run '
        + 'build` from web/ and commit the result.',
    );
});

test('booting the bundle with no document at all registers twenty-three hashchange listeners', () => {
    const context = vm.createContext({});
    const calls = [];
    context.window = context;
    context.addEventListener = (type, fn) => calls.push(type) || fn;
    context.removeEventListener = () => {};
    context.dispatchEvent = () => true;

    const web = installCloudeWeb(context);

    assert.equal(typeof web.openCatalogScreen, 'function');
    assert.equal(typeof web.closeLedgerScreen, 'function');
    assert.ok(
        calls.includes('hashchange'),
        `window.addEventListener was never called with 'hashchange' during boot. Calls seen: ${JSON.stringify(calls)}`,
    );
    assert.equal(
        calls.filter((type) => type === 'hashchange').length,
        26,
        'expected exactly twenty-six hashchange listeners to be installed at boot',
    );
});
