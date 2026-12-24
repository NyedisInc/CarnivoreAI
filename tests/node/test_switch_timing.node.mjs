import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (name) => fs.readFileSync(path.join(ROOT, 'client/js', name), 'utf8');

const ALLOWED = new Set(
    [...fs.readFileSync(path.join(ROOT, 'src/api/perf_routes.py'), 'utf8')
        .split('class SwitchRecord')[1].split('class SwitchBatch')[0].matchAll(/^    (\w+): /gm)].map((m) => m[1]),
);

function page(pathname = '/') {
    let clock = 0;
    const timers = [];
    const posts = [];
    const listeners = {};
    const win = {
        performance: { now: () => clock },
        location: { pathname },
        navigator: { userActivation: { hasBeenActive: true } },
        document: { visibilityState: 'visible', addEventListener: (name, fn) => { listeners[name] = fn; } },
        addEventListener: (name, fn) => { listeners[name] = fn; },
        setTimeout: (fn) => timers.push(fn),
        clearTimeout: () => {},
        fetch: (url, options) => { posts.push({ url, options }); return Promise.resolve(); },
        API: { baseURL: 'http://x/api/v1', getToken: () => 'tok' },
        App: { currentScreen: 'terminal' },
        console: { log() {}, debug() {} },
    };
    win.window = win;
    vm.createContext(win);
    vm.runInContext(read('switch-timing.js'), win);
    vm.runInContext(read('navigation-generation.js'), win);
    const ctl = { _navToken: null, _sessionId: () => 'ses_1' };
    win.TerminalController = ctl;
    return {
        win, ctl, listeners, timing: win.SwitchTiming, nav: win.NavigationGeneration,
        at: (ms) => { clock = ms; },
        sent: () => {
            while (timers.length) timers.shift()();
            return posts.flatMap((post) => JSON.parse(post.options.body).records);
        },
        posts,
    };
}

const same = (record, expected) => assert.deepEqual({ ...record }, expected);

function started(p) {
    p.timing.mark('list_ms');
    p.timing.mark('live_ms');
    p.timing.mark('screen_ms', p.ctl);
}

test('a whole agent switch: every step from the click, one request, after the switch', () => {
    const p = page();
    started(p);
    p.at(1000);
    p.timing.from('sidebar');
    p.at(1010);
    const nav = p.nav.begin('session:cloude_secret_name', { gesture: true });
    p.at(1100); p.timing.mark('details_ms', nav, 'remote:peer-1:ses_9');
    p.ctl._navToken = nav;
    p.at(1150); p.timing.mark('box_ms', p.ctl);
    p.at(1200); p.timing.mark('socket_ms', p.ctl);
    p.at(1300); p.timing.mark('history_ms', p.ctl);
    p.at(1400); p.timing.mark('screen_ms', p.ctl);
    assert.equal(p.posts.length, 0, 'nothing is sent while the owner is still looking');
    const [boot, record] = p.sent();
    same(boot, { what: 'app_start', how: 'other', list_ms: 0, live_ms: 0, screen_ms: 0 });
    same(record, {
        what: 'agent', how: 'sidebar', details_ms: 100, remote: true, box_ms: 150, socket_ms: 200, screen_ms: 300, history_ms: 300,
    });
    assert.equal(p.posts[0].url, 'http://x/api/v1/dev/perf/switches');
    assert.equal(p.posts[0].options.keepalive, true);
    assert.ok(!p.posts.some((post) => /secret|peer-1|ses_/.test(post.options.body)), 'no name and no id leaves the page');
});

test('abandoned: written with what it reached, and a late mark from the old switch is ignored', () => {
    const p = page();
    started(p);
    p.at(100);
    const first = p.nav.begin('session:a', { gesture: true });
    p.at(150); p.timing.mark('details_ms', first);
    p.at(200);
    const second = p.nav.begin('session:b', { gesture: true });
    p.at(260); p.timing.mark('details_ms', first);
    p.timing.mark('screen_ms', { ...p.ctl, _navToken: first });
    p.ctl._navToken = second;
    p.at(300); p.timing.mark('socket_ms', p.ctl);
    p.at(320); p.timing.mark('gave_up', p.ctl);
    p.at(330); p.timing.mark('screen_ms', p.ctl);
    const [, a, b] = p.sent();
    same(a, { what: 'agent', how: 'other', details_ms: 50, abandoned: true });
    same(b, { what: 'agent', how: 'other', socket_ms: 100, history: 'gave_up', screen_ms: 130 });
});

test('a wake that lands on the agent it woke is one switch', () => {
    const p = page();
    started(p);
    p.at(10);
    p.nav.begin('wake:a', { gesture: true });
    p.at(5000);
    p.ctl._navToken = p.nav.begin('session:a', { gesture: true });
    p.at(5100); p.timing.mark('socket_ms', p.ctl); p.timing.mark('history_ms', p.ctl);
    same(p.sent()[1], { what: 'agent', how: 'wake', socket_ms: 5090, screen_ms: 5090, history_ms: 5090 });
});

test('a layout ends when its last visible pane is painted, and counts the panes still alive', () => {
    const p = page();
    started(p);
    p.at(100);
    p.timing.from('layout');
    const nav = p.nav.begin('layout:uuid', { gesture: false });
    const kept = { _navToken: 0, _bytesEverSeen: true };
    const covered = { _navToken: nav, _paintHeld: true };
    p.at(120); p.timing.reuse([kept]);
    p.timing.panes(nav, 3, [kept]);
    p.at(200); p.timing.mark('screen_ms', covered);
    p.ctl._navToken = nav;
    p.at(300); p.timing.mark('history_ms', p.ctl); p.timing.mark('screen_ms', p.ctl);
    p.at(450); p.timing.mark('screen_ms', { _navToken: nav });
    same(p.sent()[1], { what: 'layout', how: 'layout', reused: 1, first_pane_ms: 20, panes: 3, last_pane_ms: 350 });
});

test('nothing is timed for a move the owner did not ask for, and a page that went hidden says so', () => {
    const p = page('/session/x');
    p.nav.begin('restart:a', { gesture: true });
    p.nav.begin('session:a', { gesture: false });
    p.at(50); p.win.document.visibilityState = 'hidden'; p.listeners.visibilitychange();
    p.at(90); p.listeners.pagehide();
    const records = p.sent();
    assert.equal(records.length, 1);
    same(records[0], { what: 'app_start', how: 'link', hidden: true, abandoned: true });
});

test('a record holds only the keys the server takes, and a broken page never throws', () => {
    const p = page();
    p.timing.from('sidebar');
    const nav = p.nav.begin('create', { gesture: true });
    p.at(30); p.timing.mark('open_ms', nav);
    p.timing.opened('question_card', 10);
    const records = p.sent();
    assert.deepEqual(records.map((r) => r.what), ['app_start', 'new_agent_window', 'question_card']);
    assert.ok(ALLOWED.size > 15, 'the server model was found');
    for (const record of records) for (const key of Object.keys(record)) assert.ok(ALLOWED.has(key), key);
    p.win.performance.now = () => { throw new Error('gone'); };
    p.timing.from('sidebar');
    p.timing.mark('screen_ms', p.ctl);
    assert.equal(p.nav.begin('session:a', { gesture: true }), nav + 1, 'the navigation itself is untouched');
});
