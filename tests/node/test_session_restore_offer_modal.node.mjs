import { strict as assert } from 'node:assert';
import test from 'node:test';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { makeDom } from '../helpers/fake_overlay_dom.mjs';

const SRC = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'client', 'js', 'session-restore-offer.js'), 'utf8');

function load() {
    const { document, overlays, body } = makeDom(['#restore-offer-done']);
    const trap = { escape: null, released: 0 };
    const sandbox = {
        console: { log() {}, warn() {}, error() {} }, document, setTimeout: () => 0, Date, CSS: { escape: String },
        ModalStack: { trap: (_el, opts) => { trap.escape = opts.onEscape; return () => { trap.released += 1; }; } },
    };
    sandbox.window = sandbox;
    sandbox.globalThis = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(SRC, sandbox);
    return { offer: sandbox.SessionRestoreOffer, overlays, body, trap, sandbox };
}

test('render takes the modal trap, Escape declines, and closing releases the trap', () => {
    const { offer, overlays, body, trap } = load();
    const calls = [];
    const api = { call: (url, opts) => { calls.push([url, opts && opts.method]); return Promise.resolve({}); } };
    offer.render(api, { id: 'o1', reason: 'boot' }, [{ session_uuid: 'a', selectable: true }]);
    assert.equal(typeof trap.escape, 'function', 'ModalStack.trap was called with an onEscape');
    assert.equal(body.children.length, 1);
    trap.escape();
    assert.equal(calls.length, 1, 'Escape runs the decline call, like the not-now button');
    assert.match(calls[0][0], /decline$/);
    overlays[0].nodes['#restore-offer-no'].disabled = true;
    trap.escape();
    assert.equal(calls.length, 1, 'with the buttons disabled (a reopen running) Escape does nothing');
});

test('the panel opens by itself only when the server says the offer is worth opening (#3519)', async () => {
    const row = { session_uuid: 'a', selectable: false, folder: '/a', wrapper_options: [] };
    const ask = async (extra, id) => {
        const { offer, overlays } = load();
        await offer.check({ call: () => Promise.resolve({ offer: { id, reason: 'sessions_gone' }, sessions: [row], ...extra }) });
        return overlays.length;
    };
    assert.equal(await ask({ worth_opening: false }, 'o1'), 0, 'nothing reopenable and no sign of an agent: no panel');
    assert.equal(await ask({ worth_opening: true }, 'o2'), 1, 'a lost agent opens it');
    assert.equal(await ask({}, 'o3'), 1, 'an older server without the field opens as before');
});

test('a page asks for the offer once: the timed ask is dropped when the socket\'s hello already got its answer (#3688)', async () => {
    const asks = async (helloAnswers) => {
        const { offer, sandbox } = load();
        let timed = null;
        sandbox.setTimeout = (fn) => { timed = fn; return 0; };
        sandbox.ResourcePush = { pushOrPoll: (refresh) => { if (helloAnswers !== null) refresh(); } };
        let sent = 0;
        offer.start({ call: () => { sent += 1; return helloAnswers ? Promise.resolve({ offer: null, sessions: [] }) : Promise.reject(new Error('down')); } });
        await new Promise((resolve) => setTimeout(resolve, 0));
        timed();
        return sent;
    };
    assert.equal(await asks(true), 1, 'the hello was answered: nothing left to ask');
    assert.equal(await asks(false), 2, 'the hello\'s ask failed: the timed one still runs');
    assert.equal(await asks(null), 1, 'no hello yet: the timed ask is the only one');
});
