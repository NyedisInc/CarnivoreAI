import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import fs from 'node:fs';

function harness() {
    const counts = { settle: 0, layout: 0, fonts: 0, fits: 0 };
    const box = { x: 0, y: 0, width: 800, height: 600 };
    const style = { visibility: 'visible', display: 'block', font: '14px mono', padding: '0px', borderWidth: '0px' };
    const container = { isConnected: true, clientWidth: 800, clientHeight: 600, getBoundingClientRect: () => box };
    const document = { visibilityState: 'visible', fonts: { status: 'loaded', ready: Promise.resolve() }, getElementById: () => container };
    let verdict = { fitted: true, reason: 'ok' }, frames = 2, navigation = 1;
    const window = {
        document, devicePixelRatio: 2, getComputedStyle: () => style,
        NavigationGeneration: { current: () => navigation },
        TerminalMetrics: {
            guardedFit: () => { counts.fits++; return verdict; },
            waitForFonts: async () => { counts.fonts++; return true; },
        },
        TerminalLayoutWait: {
            settleFrames: async () => { counts.settle++; return frames; },
            waitForLayout: async () => { counts.layout++; return { sized: true, timedOut: false }; },
        },
    };
    const context = vm.createContext({ window, setTimeout, console: { log() {}, warn() {} }, atob });
    for (const file of ['terminal-readiness.js', 'terminal-scrollback-paint.js']) {
        vm.runInContext(fs.readFileSync(new URL('../client/js/' + file, import.meta.url), 'utf8'), context);
    }
    const controller = {
        _connGen: 1, _navToken: 1, _sessionId: () => 'session-a',
        term: { options: { fontFamily: 'monospace', fontSize: 14 }, cols: 80, rows: 24, write() {} },
    };
    return { window, controller, container, counts, box, style, document,
        verdict: value => { verdict = value; }, frames: value => { frames = value; },
        navigate: () => { navigation++; },
        paint: () => window.TerminalScrollbackPaint.paint(controller, btoa('hello'), 'rejoin'),
        wait: () => window.TerminalReadiness.waitForContainer(container, controller),
    };
}

test('a held layout connects without retrying an explicitly withdrawn fit', async () => {
    const h = harness();
    h.verdict({ fitted: false, reason: 'withdrawn' });
    const result = await h.window.TerminalReadiness.measure(h.controller, {
        boundMs: 48, retryMs: 0, now: () => h.counts.fits * 16,
    });
    assert.equal(result.fitted, false);
    assert.equal(result.reason, 'withdrawn');
    assert.equal(result.attempts, 1);
    assert.equal(h.counts.fits, 1);
    assert.deepEqual([h.controller.term.cols, h.controller.term.rows], [80, 24]);

    h.verdict({ fitted: true, reason: 'ok' });
    assert.equal((await h.window.TerminalReadiness.measure(h.controller)).fitted, true);
});

test('a transient CSS refusal still retries and uses the measured grid', async () => {
    const h = harness();
    h.window.TerminalMetrics.guardedFit = () => ++h.counts.fits === 1
        ? { fitted: false, reason: 'xterm-css-not-applied' }
        : { fitted: true, reason: 'ok' };
    const result = await h.window.TerminalReadiness.measure(h.controller, {
        boundMs: 48, retryMs: 0, now: () => h.counts.fits * 16,
    });
    assert.equal(result.fitted, true);
    assert.equal(result.attempts, 2);
});

test('verified prepaint skips the duplicate font/frame wait exactly once and still measures for connect', async () => {
    const h = harness();
    assert.equal(await h.paint(), 'painted');
    assert.equal(h.counts.settle, 1);
    const result = await h.wait();
    assert.equal(result.sized, true);
    assert.equal(h.counts.layout, 0);
    assert.equal(h.counts.fonts, 0);
    assert.equal((await h.window.TerminalReadiness.measure(h.controller)).reason, 'ok');
    assert.equal(h.counts.fits, 2, 'prepaint fit never replaces the connect measurement');
    await h.wait();
    assert.equal(h.counts.layout, 1, 'a consumed checkpoint cannot be reused');
});

for (const [label, change] of [
    ['resize', h => { h.box.width++; }],
    ['font options', h => { h.controller.term.options.fontSize++; }],
    ['computed font', h => { h.style.font = '15px other'; }],
    ['fonts loading', h => { h.document.fonts.status = 'loading'; }],
    ['font load completed since prepaint', h => { h.document.fonts.ready = Promise.resolve(); }],
    ['DPR', h => { h.window.devicePixelRatio = 1; }],
    ['hidden tab', h => { h.document.visibilityState = 'hidden'; }],
    ['hidden container', h => { h.style.visibility = 'hidden'; }],
    ['detached container', h => { h.container.isConnected = false; }],
    ['zero box', h => { h.box.width = 0; }],
    ['grid', h => { h.controller.term.cols++; }],
    ['connection generation', h => { h.controller._connGen++; }],
    ['session', h => { h.controller._sessionId = () => 'session-b'; }],
    ['navigation generation', h => h.navigate()],
    ['terminal replacement', h => { h.controller.term = { ...h.controller.term }; }],
]) {
    test(label + ' invalidates the checkpoint and retains normal waits', async () => {
        const h = harness(); await h.paint(); change(h); await h.wait();
        assert.equal(h.counts.layout, 1); assert.equal(h.counts.fonts, 1);
    });
}

for (const reason of ['unvalidated', 'unguarded', 'xterm-css-not-applied']) {
    test(reason + ' prepaint cannot establish a checkpoint', async () => {
        const h = harness(); h.verdict({ fitted: reason !== 'xterm-css-not-applied', reason });
        await h.paint(); await h.wait(); assert.equal(h.counts.layout, 1);
    });
}

test('timed out prepaint frames and cold entry keep the existing fallback', async () => {
    const h = harness(); h.frames(1); await h.paint(); await h.wait();
    assert.equal(h.counts.layout, 1);
    const cold = harness(); await cold.wait(); assert.equal(cold.counts.layout, 1);
});

test('a checkpoint cannot cross controllers or a new empty prepaint', async () => {
    const h = harness(); await h.paint();
    await h.window.TerminalReadiness.waitForContainer(h.container, { ...h.controller });
    assert.equal(h.counts.layout, 1);
    await h.window.TerminalScrollbackPaint.paint(h.controller, '', 'rejoin');
    await h.wait(); assert.equal(h.counts.layout, 2);
});

async function settled() {
    const h = harness();
    h.window.TerminalLayoutWait.waitForLayout = async () => { h.counts.layout++; return { sized: true, settled: true, timedOut: false }; };
    h.terminals = 1;
    h.document.querySelectorAll = () => ({ length: h.terminals });
    h.controller._containerEl = () => h.container;
    await h.wait();
    await h.window.TerminalReadiness.measure(h.controller);
    h.counts.layout = 0;
    h.controller._connGen++; h.controller._sessionId = () => 'session-b'; h.navigate();
    return h;
}

test('a switch in a pane that has not moved since it settled waits for no box, again and again (#3668)', async () => {
    const h = await settled();
    for (let i = 0; i < 3; i++) {
        assert.equal((await h.wait()).sized, true);
        assert.equal((await h.window.TerminalReadiness.measure(h.controller)).fitted, true, 'the fit itself is never skipped');
    }
    assert.equal(h.counts.layout, 0);
    assert.equal(await h.paint(), 'painted');
    assert.equal(h.counts.settle, 0, 'the old lines wait for no frame either');
    h.box.height -= 20;
    await h.paint();
    assert.equal(h.counts.settle, 1);
});

for (const [label, change] of [
    ['the pane was resized', h => { h.box.height -= 20; }],
    ['the grid is not the one it settled on', h => { h.controller.term.rows--; }],
    ['the font changed', h => { h.controller.term.options.fontSize++; }],
    ['a second terminal stands beside it (a layout)', h => { h.terminals = 2; }],
    ['the tab is hidden', h => { h.document.visibilityState = 'hidden'; }],
    ['the terminal screen was left and entered again', h => h.window.TerminalReadiness.forgetLayout(h.controller)],
    ['the terminal is another one', h => { h.controller.term = { ...h.controller.term }; }],
]) {
    test('the full box wait runs when ' + label, async () => {
        const h = await settled(); change(h); await h.wait();
        assert.equal(h.counts.layout, 1);
    });
}

test('a wait that never saw a painted, settled box leaves nothing to reuse', async () => {
    const h = await settled();
    h.box.width++;
    h.window.TerminalLayoutWait.waitForLayout = async () => { h.counts.layout++; return { sized: true, settled: false, timedOut: true }; };
    await h.wait(); await h.window.TerminalReadiness.measure(h.controller); await h.wait();
    assert.equal(h.counts.layout, 2);
});
