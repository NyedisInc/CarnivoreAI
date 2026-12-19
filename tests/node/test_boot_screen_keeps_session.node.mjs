
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const ROUTER_SRC = fs.readFileSync(process.argv[2] || path.join(ROOT, 'client/js/router.js'), 'utf8');
const NAVGEN_SRC = fs.readFileSync(path.join(ROOT, 'client/js/navigation-generation.js'), 'utf8');

function load() {
    let announced = 0;
    const w = {
        location: { pathname: '/', search: '', hash: '' },
        addEventListener() {},
        dispatchEvent: () => true,
        AppBootComplete: { announce: () => { announced += 1; } },
    };
    w.window = w;
    w.history = { pushState() {}, replaceState() {} };
    const box = {
        window: w,
        document: { getElementById: () => null },
        console: { log() {}, warn() {}, debug() {}, error() {} },
        setTimeout: () => 0,
        clearTimeout() {},
        Promise,
        CustomEvent: class {},
    };
    vm.createContext(box);
    vm.runInContext(NAVGEN_SRC, box);
    vm.runInContext(ROUTER_SRC, box);
    return { router: w.Router, announced: () => announced };
}

test('bootScreen leaves a session that is already on screen alone, and still announces the boot', () => {
    const { router, announced } = load();
    let launchpad = 0;
    router.bootScreen({ currentScreen: 'terminal', showLaunchpad: () => { launchpad += 1; } });
    assert.equal(launchpad, 0);
    assert.equal(announced(), 1);
});

test('control: bootScreen paints home on a plain boot with no screen up', () => {
    const { router } = load();
    let launchpad = 0;
    router.bootScreen({ currentScreen: null, showLaunchpad: () => { launchpad += 1; } });
    assert.equal(launchpad, 1);
});


function page(pathname, hash) {
    const replaced = [];
    const w = { location: { pathname, search: '', hash }, addEventListener() {}, dispatchEvent: () => true, AppBootComplete: { announce() {} } };
    w.window = w;
    w.history = { pushState() {}, replaceState: (_s, _t, url) => { replaced.push(url); } };
    const box = { window: w, document: { getElementById: () => null }, console: { log() {}, warn() {}, debug() {}, error() {} }, setTimeout: () => 0, clearTimeout() {}, Promise, CustomEvent: class {} };
    vm.createContext(box);
    vm.runInContext(NAVGEN_SRC, box);
    vm.runInContext(ROUTER_SRC, box);
    const app = { currentScreen: 'auth', showLaunchpad() { if (this.currentScreen) w.NavigationGeneration.begin('launchpad', { gesture: false }); this.currentScreen = 'launchpad'; w.Router.resetToLauncher(); } };
    return { w, app, replaced };
}

test('home painted right after a sign-in does not supersede the session a link is already opening', () => {
    const { w, app } = page('/', '');
    const link = w.NavigationGeneration.begin('open:ses_a', { gesture: true });
    w.Router.bootScreen(app);
    assert.equal(app.currentScreen, 'launchpad');
    assert.equal(w.NavigationGeneration.isCurrent(link), true);
});

test('a chat link on a session path is the one target, and home keeps it in the address while the list is read', () => {
    const { w, app, replaced } = page('/session/bravo', '#chat/u1');
    w.Router.init();
    assert.equal(w.DeepLinkTarget, undefined);
    w.Router.bootScreen(app);
    assert.deepEqual(replaced, ['/#chat/u1']);
});

test('control: a session path with no chat link is still delivered', () => {
    const { w } = page('/session/bravo', '');
    w.Router.init();
    assert.equal(w.DeepLinkTarget, 'bravo');
});
