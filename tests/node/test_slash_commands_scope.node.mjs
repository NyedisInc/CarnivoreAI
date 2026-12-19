import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import url from 'node:url';
import vm from 'node:vm';
import test from 'node:test';

const ROOT = path.resolve(path.dirname(url.fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const settle = () => new Promise((r) => setTimeout(r, 0));
const groupsFor = (id) => ({ groups: [{ id, label: id, commands: [{ command: `/${id}`, description: '' }] }] });

function makeRealm() {
    const pending = new Map();
    const calls = [];
    const sandbox = {
        console: { log() {}, warn() {}, error() {}, debug() {} }, Promise, setTimeout, clearTimeout, Date,
        document: { createElement: () => { let t = ''; return { set textContent(v) { t = String(v); }, get innerHTML() { return t; } }; } },
        API: {
            getCommonCommands: async () => ({ commands: [], command_details: [] }),
            getSlashCommands: (dir, agentType) => {
                const key = `${dir}|${agentType}`;
                calls.push(key);
                return new Promise((resolve, reject) => {
                    if (!pending.has(key)) pending.set(key, []);
                    pending.get(key).push({ resolve, reject });
                });
            },
        },
        TerminalController: { insertText() {} },
    };
    sandbox.window = sandbox;
    const push = { callbacks: [], pushOrPoll(cb, ms, topics) { push.callbacks.push({ cb, topics }); return () => {}; } };
    sandbox.window.ResourcePush = push;
    vm.createContext(sandbox);
    for (const f of ['command-description.js', 'slash-command-filter.js', 'slash-favorites.js', 'slash-commands.js', 'slash-commands-boot.js']) {
        vm.runInContext(read(`client/js/${f}`), sandbox, { filename: f });
    }
    const answer = (dir, agentType, id) => pending.get(`${dir}|${agentType}`).shift().resolve(groupsFor(id));
    const fail = (dir, agentType) => pending.get(`${dir}|${agentType}`).shift().reject(new Error('down'));
    return { Boot: sandbox.window.SlashCommandsBoot, modal: sandbox.window.SlashCommandsModal, calls, answer, fail, push };
}
const ids = (modal) => JSON.stringify(modal.groups.map((g) => g.id));
const want = (...v) => JSON.stringify(v);

test('the same folder on two launch profiles is two palettes, and the profile reaches the fetch', async () => {
    const { Boot, modal, calls, answer } = makeRealm();
    Boot.start('/proj', 'claude-main');
    answer('/proj', 'claude-main', 'claude');
    await settle();
    Boot.start('/proj', 'agy-main');
    assert.equal(JSON.stringify(calls), JSON.stringify(['/proj|claude-main', '/proj|agy-main']));
    answer('/proj', 'agy-main', 'agy');
    await settle();
    assert.equal(ids(modal), want('agy'));
});

test('a caller that sends no profile keeps the bare folder as its key', async () => {
    const { Boot, modal, calls, answer } = makeRealm();
    Boot.start('/proj');
    answer('/proj', null, 'a');
    await settle();
    assert.equal(Boot.state().loadedFor, '/proj');
    Boot.start('/proj');
    assert.equal(calls.length, 1);
    assert.equal(ids(modal), want('a'));
});

test('six switches between two scopes cost two fetches, and each switch shows its own palette', async () => {
    const { Boot, modal, calls, answer } = makeRealm();
    Boot.start('/a', 'claude-main'); answer('/a', 'claude-main', 'claude-main'); await settle();
    Boot.start('/a', 'agy-main'); answer('/a', 'agy-main', 'agy-main'); await settle();
    for (const type of ['claude-main', 'agy-main', 'claude-main', 'agy-main']) {
        Boot.start('/a', type);
        await settle();
        assert.equal(ids(modal), want(type), `after switching to ${type}`);
    }
    assert.equal(calls.length, 2);
});

test('a late reply for the previous session never paints or is stored under the session switched to (adopt path)', async () => {
    const { Boot, modal, calls, answer } = makeRealm();
    Boot.start('/b', 'claude-main'); answer('/b', 'claude-main', 'claude-b'); await settle();
    Boot.start('/a', 'agy-main');
    Boot.start('/b', 'claude-main');
    assert.equal(ids(modal), want('claude-b'));
    answer('/a', 'agy-main', 'agy-a'); await settle();
    assert.equal(ids(modal), want('claude-b'), 'the late reply must not paint');
    Boot.start('/a', 'agy-main');
    assert.equal(calls.filter((c) => c === '/a|agy-main').length, 2, 'and it was not stored as /a\'s answer: /a fetches again');
});

test('a late reply for another scope is dropped when the early exit is "already loaded here"', async () => {
    const { Boot, modal, calls, answer } = makeRealm();
    Boot.start('/b', 'claude-main'); answer('/b', 'claude-main', 'claude-b'); await settle();
    Boot.start('/a', 'agy-main');
    Boot.start('/b', 'claude-main');
    answer('/a', 'agy-main', 'agy-a'); await settle();
    assert.equal(ids(modal), want('claude-b'));
    assert.equal(Boot.state().held, 1, 'only the real /b answer is held');
    assert.equal(calls.length, 2);
});

test('a failed fetch is not cached as an answer and the next entry retries', async () => {
    const { Boot, modal, calls, fail, answer } = makeRealm();
    Boot.start('/p', 'agy-main');
    fail('/p', 'agy-main'); await settle();
    assert.equal(modal.loaded, false);
    assert.equal(Boot.state().held, 0);
    Boot.start('/p', 'agy-main');
    assert.equal(calls.length, 2, 'retried');
    answer('/p', 'agy-main', 'agy'); await settle();
    assert.equal(Boot.state().held, 1);
});

const later = (ms = 30) => new Promise((r) => setTimeout(r, ms));

test('a skills push (local_skills or catalog) forgets every held palette and fetches the current scope again, after a short quiet', async () => {
    const { Boot, modal, calls, answer, push } = makeRealm();
    Boot.setRefreshDelay(5);
    Boot.start('/p', 'agy-main'); answer('/p', 'agy-main', 'old'); await settle();
    assert.equal(JSON.stringify(push.callbacks.map((c) => c.topics)), '[["local_skills","catalog"]]');
    assert.equal(Boot.state().held, 1);
    push.callbacks[0].cb();
    assert.equal(Boot.state().held, 0, 'forgotten at once');
    assert.equal(calls.length, 1, 'the refetch waits for the quiet');
    await later();
    assert.equal(calls.length, 2);
    answer('/p', 'agy-main', 'new'); await settle();
    assert.equal(ids(modal), want('new'));
});

test('a burst of pushes (card art, summaries) costs one refetch', async () => {
    const { Boot, calls, answer, push } = makeRealm();
    Boot.setRefreshDelay(10);
    Boot.start('/p', 'agy-main'); answer('/p', 'agy-main', 'x'); await settle();
    for (let i = 0; i < 6; i += 1) { push.callbacks[0].cb(); await later(2); }
    await later(40);
    assert.equal(calls.length, 2);
});

test('a change during a running fetch supersedes it and fetches again; the superseded reply paints and stores nothing', async () => {
    const { Boot, modal, calls, answer, push } = makeRealm();
    Boot.setRefreshDelay(5);
    Boot.start('/p', 'agy-main');                 // running
    push.callbacks[0].cb();
    answer('/p', 'agy-main', 'stale'); await settle();
    assert.equal(Boot.state().held, 0, 'a superseded reply is not stored');
    await later();
    assert.equal(calls.length, 2, 'fetched again');
    answer('/p', 'agy-main', 'fresh'); await settle();
    assert.equal(ids(modal), want('fresh'));
});

test('a failed refresh keeps the palette of the same scope instead of blanking it', async () => {
    const { Boot, modal, fail, answer, push } = makeRealm();
    Boot.setRefreshDelay(5);
    Boot.start('/p', 'agy-main'); answer('/p', 'agy-main', 'good'); await settle();
    push.callbacks[0].cb(); await later();
    fail('/p', 'agy-main'); await settle();
    assert.equal(ids(modal), want('good'));
    // the empty state
    Boot.start('/q', 'agy-main'); fail('/q', 'agy-main'); await settle();
    assert.equal(ids(modal), want());
});

test('the cache is bounded', async () => {
    const { Boot, calls, answer } = makeRealm();
    for (let i = 0; i < 12; i += 1) { Boot.start(`/d${i}`, 'x'); answer(`/d${i}`, 'x', `g${i}`); await settle(); }
    assert.equal(Boot.state().held, 8);
    Boot.start('/d0', 'x');
    assert.equal(calls.length, 13, 'the oldest palette was evicted and is fetched again');
});

test('the palette folder is read from the inner session row, the profile from the wrapper', () => {
    const sandbox = { console: { log() {}, warn() {}, debug() {}, error() {} }, setTimeout };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(read('client/js/app-screen-entry.js'), sandbox);
    const scope = sandbox.window.AppScreenEntry.paletteScope;
    const got = scope({ agent_type: 'agy-main', session: {} }, { working_dir: '/work/x' });
    assert.equal(got.workingDir, '/work/x');
    assert.equal(got.agentType, 'agy-main');
    assert.equal(scope({ working_dir: '/w', agent_type: 'c' }, null).workingDir, '/w');
    assert.equal(scope(null, null).workingDir, null);
});
