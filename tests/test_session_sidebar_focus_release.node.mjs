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
    assert.match(src, /focusTerminal\(names\)\s*\{/,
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

await runQueue();
console.log(`\n${passes} passed, ${failures} failed`);
if (failures) process.exit(1);
console.log('ALL PASS');
