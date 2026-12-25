// ----------------------------------------------------------------------

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import url from 'node:url';
import vm from 'node:vm';
import test from 'node:test';

const ROOT = path.resolve(path.dirname(url.fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function makeGate() {
    const sandbox = {
        console: { log() {}, warn() {}, debug() {}, error() {} },
        Uint8Array, TextEncoder, TextDecoder, Promise, setTimeout, clearTimeout,
        atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    };
    sandbox.window = sandbox;
    vm.createContext(sandbox);
    for (const f of ['terminal-write-queue.js', 'terminal-scrollback-paint.js', 'terminal-history-gate.js']) {
        vm.runInContext(read('client/js/' + f), sandbox, { filename: f });
    }
    assert.ok(sandbox.TerminalHistoryGate, 'terminal-history-gate.js did not export itself');
    return { Gate: sandbox.TerminalHistoryGate, sandbox };
}

function deferred() {
    let resolve;
    const promise = new Promise((r) => { resolve = r; });
    return { promise, resolve };
}

const b64Of = (text) => Buffer.from(text, 'binary').toString('base64');

function fakeController(Gate) {
    const writes = [];
    const ctl = {
        _connGen: 7,
        navCurrent: true,
        term: {
            write(b, done) {
                const text = typeof b === 'string' ? b : Buffer.from(b).toString('binary');
                if (text) writes.push(text);
                if (done) done();
            },
        },
        _navCurrent() { return this.navCurrent; },
        enqueue(bytes) {
            if (Gate.offer(this, bytes)) return;
            writes.push(Buffer.from(bytes).toString('binary'));
        },
    };
    return { ctl, writes };
}

const frame = (s) => new Uint8Array(Buffer.from(s, 'binary'));
const tick = () => new Promise((r) => setImmediate(r));
const RESET = '\x1b[?1049l\x1b[2J\x1b[H';
const UNDER = '\x1bc\x1b]7791;\x07' + RESET;

test('live frames are on screen at once, then written again under the history in one write', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    assert.equal(Gate.holding(ctl), true);
    ctl.enqueue(frame('A'));
    ctl.enqueue(frame('B'));
    assert.deepEqual(writes, ['A', 'B'], 'no blank pane while the history is pending');
    hist.resolve(b64Of('HISTORY'));
    await tick();
    ctl.enqueue(frame('C'));
    assert.deepEqual(writes, ['A', 'B', UNDER + 'HISTORY' + 'A' + 'B', 'C']);
    assert.equal(Gate.holding(ctl), false);
});

test('history that beats every live byte is painted as before, with no reset', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    Gate.begin(ctl, Promise.resolve(b64Of('HISTORY')));
    await tick();
    ctl.enqueue(frame('A'));
    assert.deepEqual(writes, [RESET, 'HISTORY', 'A']);
});

test('a terminal that is not painted is not written, and the order holds once one frame has waited', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    ctl.enqueue(frame('A'));
    ctl._paintHeld = true;
    ctl.enqueue(frame('B'));
    ctl._paintHeld = false;
    ctl.enqueue(frame('C'));
    assert.deepEqual(writes, ['A']);
    hist.resolve(b64Of('H'));
    await tick();
    assert.deepEqual(writes, ['A', UNDER + 'H' + 'A', 'B', 'C']);
});

test('a capture that resolves after the bound fired is never written', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    ctl.enqueue(frame('A'));
    Gate.release(ctl, 'bound');
    ctl.enqueue(frame('B'));
    hist.resolve(b64Of('LATE'));
    await tick();
    assert.deepEqual(writes, ['A', 'B'], 'live frames flowed; the late history stayed out');
});

test('the real bound timer releases the frames and drops the late capture', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise, { holdMs: 1 });
    ctl.enqueue(frame('A'));
    await new Promise((r) => setTimeout(r, 25));
    assert.deepEqual(writes, ['A']);
    hist.resolve(b64Of('LATE'));
    await tick();
    assert.deepEqual(writes, ['A']);
});

test('a capture for an older connection generation or a stale navigation is dropped', async () => {
    for (const mutate of [(c) => { c._connGen = 8; }, (c) => { c.navCurrent = false; }]) {
        const { Gate } = makeGate();
        const { ctl, writes } = fakeController(Gate);
        const hist = deferred();
        Gate.begin(ctl, hist.promise);
        ctl.enqueue(frame('A'));
        mutate(ctl);
        hist.resolve(b64Of('STALE'));
        await tick();
        assert.ok(!writes.includes('STALE'), 'a stale capture must not be written');
        assert.deepEqual(writes, ['A'], 'frames of a superseded connection are not written a second time');
        assert.equal(Gate.holding(ctl), false);
    }
});

test('a switch mid-load discards the held frames and the late capture', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    ctl.enqueue(frame('A'));
    Gate.discard(ctl, 'a new connection begins');
    hist.resolve(b64Of('OLD'));
    await tick();
    ctl.enqueue(frame('NEW'));
    assert.deepEqual(writes, ['A', 'NEW'], 'neither the old history nor the old frame again');
});

test('a null capture releases the hold: live frames flow, nothing throws', async () => {
    const { Gate } = makeGate();
    const { ctl, writes } = fakeController(Gate);
    Gate.begin(ctl, Promise.resolve(null));
    ctl.enqueue(frame('A'));
    await tick();
    assert.deepEqual(writes, ['A']);
    const second = fakeController(Gate);
    Gate.begin(second.ctl, Promise.reject(new Error('boom')));
    second.ctl.enqueue(frame('B'));
    await tick();
    assert.deepEqual(second.writes, ['B']);
});

test('past the write queue bound the hold ends, nothing is dropped and history is not painted over it', async () => {
    const { Gate, sandbox } = makeGate();
    assert.equal(Gate.HELD_MAX_BYTES, sandbox.TerminalWriteQueue.MAX_QUEUED_BYTES);
    const late = [];
    sandbox.TerminalHistoryFollowup = { start: (c, hold, b64) => late.push(b64) };
    const { ctl, writes } = fakeController(Gate);
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    const big = (ch) => frame(ch.repeat(3 * 1024 * 1024));
    ctl.enqueue(big('A'));
    ctl.enqueue(big('B'));
    assert.equal(Gate.holding(ctl), false);
    assert.deepEqual(writes.map((w) => w[0]), ['A', 'B'], 'both frames, once, in order');
    hist.resolve(b64Of('LATE'));
    await tick();
    assert.equal(writes.length, 2);
    assert.deepEqual(late, [b64Of('LATE')], 'loaded late, as after the bound');
});


function makeReal() {
    const { Gate, sandbox } = makeGate();
    sandbox.self = sandbox;
    sandbox.navigator = { userAgent: 'node', platform: 'x', language: 'en' };
    vm.runInContext(read('client/vendor/xterm/xterm.js'), sandbox, { filename: 'xterm.js' });
    const open = () => {
        const term = new sandbox.Terminal({ cols: 20, rows: 5, scrollback: 100, allowProposedApi: true });
        const sent = [];
        term.onData((d) => sent.push(d));
        const ctl = {
            _connGen: 1, term, _navCurrent: () => true,
            enqueue(bytes) { if (!Gate.offer(this, bytes)) term.write(bytes); },
        };
        return { term, ctl, sent, parsed: () => new Promise((r) => term.write('', r)) };
    };
    return { Gate, open };
}

function dump(term) {
    const buf = term.buffer.active;
    const lines = [];
    for (let i = 0; i < buf.length; i++) lines.push(buf.getLine(i).translateToString(true));
    return { lines, type: buf.type, x: buf.cursorX, y: buf.cursorY, base: buf.baseY, modes: { ...term.modes } };
}

const HISTORY = Array.from({ length: 30 }, (_, i) => 'old ' + i).join('\r\n') + '\r\n';

test('the buffer ends exactly as if history had been written first: scroll region, modes, alternate screen', async () => {
    const cases = [
        ['\x1b[2J\x1b[Hshell $ one\r\n', 'two\r\nthree\r\nfour\r\nfive\r\nsix\r\n'],
        ['\x1b[2;3r\x1b[?6h\x1b[?2004h\x1b[31m\x1b[Hregion', '\r\nmore\r\nmore\r\nmo'],
        ['\x1b[?1049h\x1b[?1000h\x1b[2J\x1b[Hfull screen', '\x1b[3;1Hstatus \x1b[4'],
    ];
    for (const frames of cases) {
        const { Gate, open } = makeReal();
        const want = open();
        want.term.write(RESET);
        want.term.write(HISTORY);
        frames.forEach((f) => want.term.write(frame(f)));
        await want.parsed();
        const got = open();
        const hist = deferred();
        Gate.begin(got.ctl, hist.promise);
        frames.forEach((f) => got.ctl.enqueue(frame(f)));
        await got.parsed();
        assert.ok(dump(got.term).lines.join('\n').trim(), 'on screen before the history');
        hist.resolve(b64Of(HISTORY));
        await tick();
        await got.parsed();
        assert.deepEqual(dump(got.term), dump(want.term));
    }
});

test('a pane resized while the history loads ends with every line once, and a resize by somebody else wins (#3666)', async () => {
    const LINES = Array.from({ length: 30 }, (_, i) => 'line ' + i);
    const history = LINES.join('\r\n');
    const screen = '\x1b[H\x1b[2J' + LINES.slice(-5).join('\r\n');
    for (const [cols, rows] of [[20, 4], [20, 2], [20, 8], [4, 5], [20, 5]]) {
        const { Gate, open } = makeReal();
        const want = open();
        want.term.write(RESET + history + screen);
        await want.parsed();
        want.term.resize(cols, rows);
        want.term.write('!');
        await want.parsed();
        const got = open();
        const hist = deferred();
        Gate.begin(got.ctl, hist.promise);
        got.ctl.enqueue(frame(screen));
        await got.parsed();
        got.term.resize(cols, rows);
        got.ctl.enqueue(frame('!'));
        await got.parsed();
        hist.resolve(b64Of(history));
        await tick();
        await got.parsed();
        assert.deepEqual(dump(got.term), dump(want.term), cols + 'x' + rows);
        assert.deepEqual([got.term.cols, got.term.rows], [cols, rows]);
        if (cols === 20 && rows < 5) assert.deepEqual(dump(got.term).lines, [...LINES.slice(0, -1), 'line 29!']);
    }
    const { Gate, open } = makeReal();
    const { term, ctl, parsed } = open();
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    ctl.enqueue(frame(screen));
    await parsed();
    term.resize(20, 3);
    hist.resolve(b64Of(history));
    const resize = term.resize.bind(term);
    let dragged = false;
    term.resize = (c, r) => { resize(c, r); if (!dragged) { dragged = true; resize(20, 7); } };
    await tick();
    await parsed();
    assert.equal(dragged, true);
    assert.equal(term.rows, 7);
});

test('a query in a replayed frame is answered once, and typing works afterwards', async () => {
    const { Gate, open } = makeReal();
    const { term, ctl, sent, parsed } = open();
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    ctl.enqueue(frame('\x1b[6n\x1b[c'));
    await parsed();
    assert.equal(sent.length, 2);
    hist.resolve(b64Of(HISTORY));
    await tick();
    await parsed();
    assert.equal(sent.length, 2, 'no second reply');
    term.input('k');
    assert.equal(sent[2], 'k');
});

test('a switch waits for the frames written here, so none lands on the next screen, twice in a row too', async () => {
    const { Gate, open } = makeReal();
    const { term, ctl } = open();
    Gate.begin(ctl, deferred().promise);
    ctl.enqueue(frame('old agent'));
    Gate.discard(ctl, 'a new connection begins');
    assert.equal(ctl._historyPartial, true, 'live lines without history: not a screen to keep');
    const first = Gate.drained(ctl);
    Gate.discard(ctl, 'a new connection begins');
    assert.equal(ctl._historyPartial, true, 'a second switch before the reset must not call the screen complete');
    const second = Gate.drained(ctl);
    assert.ok(first && second, 'both switches wait');
    await second;
    term.reset();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(dump(term).lines.join('').trim(), '');
    assert.equal(Gate.drained(ctl), null);
});

test('a reader who scrolled up or selected keeps both when the history lands', async () => {
    for (const same of [true, false]) {
        const { Gate } = makeGate();
        const { ctl } = fakeController(Gate);
        const done = [];
        const buf = { baseY: 10, viewportY: 6, length: 34 };
        let text = 'picked';
        Object.assign(ctl.term, {
            cols: 20, buffer: { active: buf },
            hasSelection: () => true, getSelection: () => text,
            getSelectionPosition: () => ({ start: { x: 2, y: 30 }, end: { x: 8, y: 30 } }),
            select: (x, y, n) => done.push(['select', x, y, n]),
            scrollToLine: (y) => done.push(['scroll', y]),
            clearSelection: () => done.push(['clear']),
        });
        const write = ctl.term.write;
        ctl.term.write = (b, cb) => {
            if (String(Buffer.from(b)).includes('HISTORY')) {
                Object.assign(buf, { baseY: 110, viewportY: 110, length: 134 });
                if (!same) text = 'other';
            }
            write(b, cb);
        };
        ctl._forceScrollToBottom = () => done.push(['bottom']);
        const hist = deferred();
        Gate.begin(ctl, hist.promise);
        ctl.enqueue(frame('A'));
        hist.resolve(b64Of('HISTORY'));
        await tick();
        const want = [['scroll', 106], ['select', 2, 130, 6]];
        assert.deepEqual(done, same ? want : [...want, ['clear']]);
    }
});

test('the input buffer is untouched: still 64 KiB and still keyed by connection generation', () => {
    const src = read('client/js/terminal-input-buffer.js');
    assert.match(src, /var MAX_BUFFERED_BYTES = 64 \* 1024;/);
    assert.match(src, /controller\._connGen = gen/);
});

test('terminal.js and index.html are wired: offer in enqueue, discard on a new connection, release on close', () => {
    const term = read('client/js/terminal.js');
    assert.match(term, /enqueue\(bytes\) \{\n\s+if \(window\.TerminalHistoryGate && window\.TerminalHistoryGate\.offer\(this, bytes\)\) return;/);
    assert.match(term, /TerminalHistoryGate\.discard\(this, 'a new connection begins'\)/);
    assert.match(term, /TerminalHistoryGate\.release\(this, 'the socket closed'\)/);
    assert.match(term, /TerminalHistoryGate\.begin\(this, session\.initial_scrollback_pending\)/);
    assert.match(term, /if \(!this\._writeInFlight\) return window\.TerminalHistoryGate\?\.drained\(this\) \|\| Promise\.resolve\(\);/);
    assert.match(term, /return Promise\.all\(\[new Promise\(\(resolve\) => \{ this\._writeDrained = resolve; \}\), window\.TerminalHistoryGate\?\.drained\(this\)\]\);/);
    assert.equal(term.match(/const paintPlan = !this\._historyPartial && window\.TerminalReconnectBuffer/g).length, 2);
    assert.equal(term.match(/this\.term\.reset\(\); this\._historyPartial = false;/g).length, 2);
    const html = read('client/index.html');
    const order = (n) => html.indexOf('/static/js/' + n);
    assert.ok(order('terminal-history-gate.js') > order('terminal-scrollback-paint.js'));
    assert.ok(order('terminal-history-gate.js') < order('terminal.js'));
});


function makeApi() {
    const calls = [];
    const sandbox = {
        console: { log() {}, warn() {}, debug() {}, info() {}, error() {} },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        URL,
        setTimeout,
        location: { protocol: 'http:', host: 'x.test' },
        document: { baseURI: 'http://x.test/' },
        fetch(u) {
            const d = deferred();
            calls.push({ url: String(u), answer: (body) => d.resolve({
                ok: true, status: 200, headers: { get: () => 'application/json' },
                json: async () => body, text: async () => JSON.stringify(body),
            }), missing: (status = 404) => d.resolve({
                ok: false, status, headers: { get: () => 'application/json' },
                json: async () => ({ detail: 'No active session' }),
            }) });
            return d.promise;
        },
    };
    sandbox.window = sandbox;
    sandbox.globalThis = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(read('client/js/api.js'), sandbox, { filename: 'api.js' });
    return { api: sandbox.window.API, calls, sandbox };
}

test('api.getSession parallelHistory: two requests, info resolves while the capture is pending', async () => {
    const { api, calls } = makeApi();
    const p = api.getSession('ses_1', { includeScrollback: true, parallelHistory: true, cols: 80, rows: 24 });
    await tick();
    assert.equal(calls.length, 2);
    assert.match(calls[0].url, /include_scrollback=1/, 'the capture request is fired first');
    assert.ok(!/include_scrollback/.test(calls[1].url), 'the info request carries no capture');
    calls[1].answer({ session: { id: 'ses_1' } });
    const info = await p;
    assert.equal(info.session.id, 'ses_1');
    assert.equal(Object.keys(info).includes('initial_scrollback_pending'), false, 'non-enumerable');
    assert.ok(!JSON.stringify(info).includes('pending'));
    let settled = false;
    info.initial_scrollback_pending.then(() => { settled = true; });
    await tick();
    assert.equal(settled, false, 'the capture is still pending');
    calls[0].answer({ session: { id: 'ses_1' }, initial_scrollback_b64: 'QUJD' });
    assert.equal(await info.initial_scrollback_pending, 'QUJD');
});

test('api.getSession without the flag is wire-identical: one request, no pending property', async () => {
    const { api, calls } = makeApi();
    const p = api.getSession('ses_1', { includeScrollback: true });
    await tick();
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /include_scrollback=1/);
    calls[0].answer({ session: { id: 'ses_1' }, initial_scrollback_b64: 'QUJD' });
    const info = await p;
    assert.equal(info.initial_scrollback_b64, 'QUJD');
    assert.equal('initial_scrollback_pending' in info, false);
});


const ROW = { session: { id: 'ses_1' }, tmux_session: 'carnivore_a', host_state: 'up', hop: 0 };
const OPEN = { includeScrollback: true, parallelHistory: true };

function makePushedApi(rows) {
    const made = makeApi();
    made.sandbox.ListingPush = { rows: (name) => (name === 'list' && rows ? rows.map((r) => ({ ...r })) : null) };
    made.sandbox.CloudeTerminal = { SCROLLBACK_ROWS: 5000 };
    return made;
}

test('a pushed row is the answer: one history request at the kept depth, and no details read', async () => {
    const { api, calls } = makePushedApi([ROW]);
    const info = await api.getSession('ses_1', OPEN);
    assert.equal(info.tmux_session, 'carnivore_a');
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /include_scrollback=1&scrollback_lines=5000$/);
    calls[0].answer({ initial_scrollback_b64: 'QUJD' });
    assert.equal(await info.initial_scrollback_pending, 'QUJD');
});

test('no usable row means the server is asked: push down, unknown id, linked computer away or relayed, fresh', async () => {
    const cases = [
        [null, OPEN], [[{ ...ROW, session: { id: 'ses_2' } }], OPEN], [[{ ...ROW, host_state: 'disconnected' }], OPEN],
        [[{ ...ROW, hop: 1 }], OPEN], [[ROW], { ...OPEN, fresh: true }],
    ];
    for (const [rows, opts] of cases) {
        const { api, calls } = makePushedApi(rows);
        const p = api.getSession('ses_1', opts);
        await tick();
        assert.equal(calls.length, 2, 'history read and details read');
        calls[1].missing();
        await assert.rejects(p, /No active session/, 'not found still reaches the caller, so no screen opens');
        calls[0].missing();
    }
});

test('a 404 history for a row already opened is marked gone, a server error is not', async () => {
    const { api, calls } = makePushedApi([ROW]);
    const gone = await api.getSession('ses_1', OPEN);
    calls[0].missing();
    assert.equal((await gone.initial_scrollback_pending).gone.status, 404);
    const failed = await api.getSession('ses_1', OPEN);
    calls[1].answer({});
    assert.equal(await failed.initial_scrollback_pending, null);
});

function openHeld(id = 'ses_1') {
    const { api, calls, sandbox } = makePushedApi([{ ...ROW, session: { id } }]);
    const timers = [];
    sandbox.setTimeout = (fire, ms) => timers.push({ fire, ms });
    const held = { calls, timers, done: false, p: api.getSession(id, OPEN) };
    held.p.then(() => { held.done = true; }, () => { held.done = true; });
    return held;
}

test('an agent of this computer opens at once; one on another computer waits for its answer, 150 ms at most', async () => {
    const own = openHeld();
    await tick();
    assert.equal(own.done, true, 'nothing on this computer waits for the old lines (#3668)');
    assert.equal(own.timers.length, 0);
    const quick = openHeld('remote:peer-1:ses_9');
    await tick();
    assert.equal(quick.done, false, 'that computer may not be able to serve the open');
    quick.calls[0].answer({ initial_scrollback_b64: 'QUJD' });
    assert.equal((await quick.p).tmux_session, 'carnivore_a');
    const slow = openHeld('remote:peer-1:ses_9');
    await tick();
    assert.deepEqual(slow.timers.map((t) => t.ms), [150]);
    slow.timers[0].fire();
    assert.equal((await slow.p).tmux_session, 'carnivore_a');
    assert.equal(slow.calls.length, 1, 'still no details read');
});

test('502, 503 and 504 inside the head start fail the open of an agent on another computer, and only of that', async () => {
    for (const status of [502, 503, 504]) {
        const held = openHeld('remote:peer-1:ses_9');
        held.calls[0].missing(status);
        await assert.rejects(held.p, (err) => err.status === status);
    }
    const own = openHeld();
    own.calls[0].missing(503);
    assert.equal((await own.p).tmux_session, 'carnivore_a', 'this computer is asked again by the socket');
    const late = openHeld('remote:peer-1:ses_9');
    await tick();
    late.timers[0].fire();
    const info = await late.p;
    late.calls[0].missing(503);
    assert.equal(await info.initial_scrollback_pending, null, 'after the head start the row stands');
});

test('a 404 inside the head start is thrown, so the screen never leaves the previous agent', async () => {
    const held = openHeld('remote:peer-1:ses_9');
    held.calls[0].missing();
    await assert.rejects(held.p, /No active session/);
});

function makeGoneCase() {
    const { Gate, sandbox } = makeGate();
    const said = [];
    sandbox.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init.detail; } };
    sandbox.dispatchEvent = (ev) => said.push(['event', ev.type, ev.detail.tmuxName]);
    sandbox.WriteFailureNotice = { notify: (key, params) => said.push(['notice', key, params.detail]) };
    sandbox.CloudeTr = (key) => key;
    vm.runInContext(read('client/js/terminal-page-owner.js'), sandbox, { filename: 'terminal-page-owner.js' });
    const { ctl } = fakeController(Gate);
    Object.assign(ctl, {
        sessionActive: true, isReconnecting: false, _role: { pageOwner: true }, ws: { close: () => said.push(['closed']) },
        _currentTmuxName: () => 'carnivore_a', stopReconnecting() {}, updateStatus: (text) => said.push(['status', text]),
    });
    return { Gate, ctl, said, sandbox };
}

test('a gone session says so and ends the terminal, even after the 2 s bound let the screen go', async () => {
    const { Gate, ctl, said } = makeGoneCase();
    const hist = deferred();
    Gate.begin(ctl, hist.promise);
    Gate.release(ctl, 'bound');
    hist.resolve({ gone: new Error('No active session') });
    await tick();
    assert.deepEqual(said, [['notice', 'session.row.switch_agent.failed', 'No active session'], ['closed'],
        ['status', 'terminal.status.session_ended'], ['event', 'cloude:primary-session-gone', 'carnivore_a']]);
    assert.equal(ctl.sessionActive, false);
    assert.equal(ctl._intentionalClose, true);
});

test('a late gone answer never touches another agent, says so unless the owner chose another one, and leaves a recovery alone', async () => {
    const moves = [(c) => { c._connGen = 8; }, (c) => { c.navCurrent = false; }];
    for (const gesture of [false, true]) {
        for (const mutate of moves) {
            const { Gate, ctl, said, sandbox } = makeGoneCase();
            vm.runInContext(read('client/js/navigation-generation.js'), sandbox, { filename: 'navigation-generation.js' });
            ctl._navToken = sandbox.NavigationGeneration.begin('session:a', { gesture: true });
            const hist = deferred();
            Gate.begin(ctl, hist.promise);
            mutate(ctl);
            sandbox.NavigationGeneration.begin('session:b', { gesture });
            hist.resolve({ gone: new Error('No active session') });
            await tick();
            assert.deepEqual(said.filter((s) => s[1] !== 'carnivore:navigation-begin'), gesture ? [] : [['notice', 'session.row.switch_agent.failed', 'No active session']]);
        }
    }
    const { Gate, ctl, said } = makeGoneCase();
    ctl.isReconnecting = true;
    Gate.begin(ctl, Promise.resolve({ gone: new Error('No active session') }));
    await tick();
    assert.deepEqual(said.map((s) => s[0]), ['notice']);
    assert.equal(ctl.sessionActive, true);
});


function makeStaleCase() {
    const { api, calls, sandbox } = makePushedApi([{ ...ROW, label: 'old', pinned_theme: null }]);
    const painted = [];
    const screen = { nav: 1, theme: null };
    Object.assign(sandbox, {
        NavigationGeneration: { current: () => screen.nav, isCurrent: (token) => token === screen.nav },
        TerminalController: {},
        sessionDisplayName: ({ label, name }) => label || name,
        setHeaderIdentity: ({ title }) => painted.push(['header', title]),
        setPageTitle: ({ label }) => painted.push(['title', label]),
        ThemeNavigation: { applyForSession: (info) => painted.push(['theme', info.pinned_theme]) },
        Themes: { resolveTerminalThemeId: (ctx) => (ctx ? ctx.pinnedTheme : screen.theme) },
    });
    vm.runInContext(read('client/js/app-screen-entry.js'), sandbox, { filename: 'app-screen-entry.js' });
    const open = async (meanwhile) => {
        const info = await api.getSession('ses_1', OPEN);
        sandbox.TerminalController._currentSession = info;
        meanwhile(info);
        calls[calls.length - 1].answer({ label: 'new', pinned_theme: 'snes', initial_scrollback_b64: 'QUJD' });
        assert.equal(await info.initial_scrollback_pending, 'QUJD');
        return info;
    };
    return { open, painted, screen, sandbox };
}

test('a rename or pin the push had not carried yet is painted when the history answer lands', async () => {
    const { open, painted } = makeStaleCase();
    const info = await open(() => {});
    assert.deepEqual(painted, [['header', 'new'], ['title', 'new'], ['theme', 'snes']]);
    assert.equal(info.label, 'new');
    assert.equal(info.pinned_theme, 'snes');
});

test('a late answer never overwrites a newer choice or paints a screen the owner left', async () => {
    const own = makeStaleCase();
    const info = await own.open((row) => { row.label = 'mine'; own.screen.theme = 'picked'; });
    assert.equal(info.label, 'mine', 'renamed while the read was out');
    assert.deepEqual(own.painted, [], 'picked a theme while the read was out');
    for (const leave of [(made) => { made.screen.nav = 2; }, (made) => { made.sandbox.TerminalController._currentSession = {}; }]) {
        const made = makeStaleCase();
        await made.open(() => leave(made));
        assert.deepEqual(made.painted, []);
    }
});
