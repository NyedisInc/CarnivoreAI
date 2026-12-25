// Exits 0 and prints "ALL PASS" on success; exits 1 otherwise.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function readClientJs(name) {
    return fs.readFileSync(path.join(__dirname, '..', 'client', 'js', name), 'utf8');
}

let failures = 0;
let passes = 0;
const queue = [];

function test(name, fn) {
    queue.push([name, fn]);
}

async function runQueue() {
    for (const [name, fn] of queue) {
        try {
            await fn();
            passes++;
            console.log(`ok - ${name}`);
        } catch (err) {
            failures++;
            console.error(`NOT OK - ${name}`);
            console.error(err && err.stack ? err.stack : err);
        }
    }
}

test('both terminal-arrival paths hand focus to the terminal', () => {
    const src = readClientJs('app.js');
    assert.match(src, /focusTerminal\(names, later = setTimeout\)\s*\{/,
        'App.focusTerminal() must exist');
    assert.match(src, /querySelector\('\.xterm-helper-textarea'\)/,
        'and must target the terminal input xterm actually creates');
    assert.match(methodBody('focusTerminal'), /TerminalSizeVote\.faceCovered\(\)\) return;/,
        'and must give a terminal that a phone face covers no focus (review 2026-12-10, finding 2)');
    const body = methodBody('focusTerminal');
    assert.match(body, /carnivore:page-terminal-arrival/, 'the arrival is always announced');
    assert.ok(body.indexOf('carnivore:page-terminal-arrival') < body.indexOf("querySelector('.xterm-helper-textarea')"),
        'the announcement comes before any terminal focus, so a session on the chat never gets the terminal first');
    assert.match(body, /answered\) return;/, 'a cell that answered owns the decision; the page focuses nothing then');
    assert.doesNotMatch(body, /pageTerminalInert/, 'the page no longer decides from the pane it is leaving');

    function methodBody(name) {
        const asyncAt = src.indexOf(`\n    async ${name}(`);
        const start = asyncAt >= 0 ? asyncAt : src.indexOf(`\n    ${name}(`);
        assert.ok(start >= 0, `${name} must exist in app.js`);
        const end = src.indexOf('\n    }\n', start);
        assert.ok(end > start, `${name} must have a class-level terminator`);
        return src.slice(start, end);
    }

    for (const name of ['showTerminal', 'returnToExistingTerminal']) {
        assert.match(methodBody(name), /AppScreenEntry\.enterTerminal\(/,
            `${name}() must enter through the shared entry body`);
    }
    assert.match(readClientJs('app-screen-entry.js'), /app\.focusTerminal\(/,
        'the shared terminal entry must hand focus to the terminal');
});

test('a deferred focus is dropped once a newer navigation began, so its first keys never reach the session just left (#3645)', () => {
    const src = readClientJs('app.js');
    const start = src.indexOf('\n    focusTerminal(names, later = setTimeout) {');
    const method = src.slice(start, src.indexOf('\n    }\n', start) + 6);
    for (const replaced of [false, true]) {
        let nav = 1;
        const timers = [];
        const announced = [];
        const win = { NavigationGeneration: { current: () => nav, keep: (token) => token === nav }, dispatchEvent: (event) => announced.push(event) };
        const app = new Function('window', 'document', 'setTimeout', 'CustomEvent', `return { ${method} };`)(
            win, { querySelector: () => null }, (fn) => timers.push(fn), class { constructor(type, init) { Object.assign(this, { type }, init); } });
        app.focusTerminal(['carnivore_a']);
        if (replaced) nav = 2;
        timers.forEach((fn) => fn());
        assert.equal(announced.length, replaced ? 0 : 1);
    }
});

test('on a switch between agents the keyboard arrives when the terminal binds, once, and after the timer when nothing binds (#3668)', () => {
    const src = readClientJs('app-screen-entry.js');
    const start = src.indexOf('    function whenBound(');
    const code = src.slice(start, src.indexOf('\n    }\n', start) + 6);
    for (const binds of [true, false]) {
        const heard = new Set();
        let timer = null;
        let ran = 0;
        const win = { addEventListener: (name, fn) => { assert.equal(name, 'cloude:primary-session-bound'); heard.add(fn); }, removeEventListener: (_, fn) => heard.delete(fn) };
        new Function('window', 'setTimeout', 'clearTimeout', `${code}; return whenBound;`)(win, (fn, ms) => { timer = { fn, ms }; return 1; }, () => { timer = null; })(() => { ran += 1; }, 100);
        assert.equal(timer.ms, 100);
        assert.equal(ran, 0, 'not in the turn of the click');
        if (binds) [...heard].forEach((fn) => fn()); else timer.fn();
        assert.equal(ran, 1);
        assert.equal(heard.size, 0, 'the next bind is not this switch');
        if (binds) assert.equal(timer, null, 'the timer does not run it again');
    }
});

await runQueue();
console.log(`\n${passes} passed, ${failures} failed`);
if (failures) process.exit(1);
console.log('ALL PASS');
