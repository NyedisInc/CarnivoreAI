import { strict as assert } from 'node:assert';
import test from 'node:test';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'client');
const JS = fs.readFileSync(path.join(ROOT, 'js', 'ambient-ticker.js'), 'utf8');

function make() {
    const attrs = {}; const props = {}; const writes = [];
    return { writes, getAttribute: (n) => attrs[n] ?? null, nodeType: 1, isConnected: true, attrs, props, covered: false, animation: 'none', matches() { return this.covered; },
        setAttribute: (n, v) => { attrs[n] = v; }, hasAttribute: (n) => n in attrs,
        style: { setProperty: (n, v) => { props[n] = v; writes.push(n); }, removeProperty: (n) => { delete props[n]; },
            getPropertyValue: (n) => props[n] ?? '' },
        get deg() { return props['--amb-led-deg']; } };
}

const degAt = (n) => (((n * 84) % 750) / 750 * 360).toFixed(1) + 'deg';

function boot({ calm = false, hidden = false, still = false, reduced = false, off = new Set(), now = null } = {}) {
    const listeners = {}; const rootAttrs = {}; const state = { reduced, off, timers: new Map(), nextId: 1, mo: null, mq: null };
    if (calm) rootAttrs['data-calm'] = 'blur';
    if (still) rootAttrs['data-oc-still'] = '';
    const root = { getAttribute: (n) => (n in rootAttrs ? rootAttrs[n] : null), hasAttribute: (n) => n in rootAttrs };
    const document = { documentElement: root, hidden,
        addEventListener: (n, f) => { (listeners[n] = listeners[n] || []).push(f); } };
    const ctx = {
        document,
        window: { Motion: { reduced: () => state.reduced, typeOff: (id) => state.off.has(id) } },
        matchMedia: () => (state.mq = { addEventListener: (n, f) => { state.mqf = f; } }),
        MutationObserver: function (cb) {
            const o = { cb, live: false, targets: new Set() };
            this.observe = (target, opts) => {
                if (opts.attributeFilter.includes('data-calm')) state.mo = cb;
                else if (opts.attributeFilter.includes('data-inner')) state.lights = cb;
                else { state.cover = o; o.live = true; o.targets.add(target); }
            };
            this.disconnect = () => { o.live = false; o.targets.clear(); };
        },
        getComputedStyle: (el) => ({ animationName: el.animation }),
        ...(now ? { performance: { now } } : {}),
        setInterval: (f, ms) => { const id = state.nextId++; state.timers.set(id, { f, ms }); return id; },
        clearInterval: (id) => { state.timers.delete(id); },
    };
    ctx.window.document = document;
    vm.runInNewContext(JS, ctx);
    const fire = (n, e) => (listeners[n] || []).slice().forEach((f) => f(e));
    const tick = () => state.timers.forEach((t) => t.f());
    return {
        state, fire, tick, rootAttrs, document, api: ctx.window.AmbientTicker,
        join: (el, type = 'status-lights', inner = 'working') => {
            if (type === 'status-lights' && inner) el.attrs['data-inner'] = inner;
            el.animation = 'amb-join-' + type;
            fire('animationstart', { animationName: el.animation, target: el });
        },
        change: () => state.mo(),
        timers: () => state.timers.size,
    };
}

test('one 84 ms (12 steps a second) timer while a status is visible, however many wearers join', () => {
    const t = boot(); const a = make(); const b = make();
    t.join(a); t.join(b, 'avatar-spiral');
    assert.equal(t.timers(), 1);
    assert.equal([...t.state.timers.values()][0].ms, 84);
    assert.equal(a.attrs['data-amb'], '');
});

test('a step draws the elapsed time, so a lap takes as long at any step rate', () => {
    let clock = 0; const t = boot({ now: () => clock }); const a = make(); t.join(a);
    clock = 375; t.tick();
    assert.equal(a.deg, '180.0deg');
});

test('decoration alone starts no timer and rests clean; a status moves it; the status leaving rests it again', () => {
    const t = boot(); const glow = make(); const light = make(); const cup = make();
    const steam = () => [1, 2, 3].map((i) => cup.props['--amb-steam-op-' + i] + ' ' + cup.props['--amb-steam-y-' + i]).join();
    const resting = () => {
        assert.equal(steam(), '0.6 0,0.6 0,0.6 0');
        assert.equal(glow.props['--amb-sheen-deg'], undefined);
        assert.equal(glow.props['--pf-sheen'], 'transparent');
        assert.equal(glow.props['--mg-sheen'], 'transparent');
    };
    t.join(glow, 'dialog-glow'); t.join(cup, 'sparks-steam');
    assert.equal(t.timers(), 0);
    resting();
    t.join(light); t.tick();
    assert.equal(t.timers(), 1);
    assert.equal(glow.props['--amb-sheen-deg'], '5.0deg');
    assert.equal(glow.props['--pf-sheen'], undefined);
    assert.notEqual(cup.props['--amb-steam-op-1'], '0.6');
    light.isConnected = false; t.tick();
    assert.equal(t.timers(), 0);
    resting();
});

test('a comet keeps moving on its own, and decoration stays at rest until an agent works', () => {
    const t = boot(); const spiral = make(); const cup = make(); const ring = make(); const light = make();
    const bar = () => ({ style: {} }); const bars = { top: bar(), right: bar(), bottom: bar(), left: bar() };
    t.join(spiral, 'avatar-spiral'); t.join(cup, 'sparks-steam');
    t.api.registerComet(ring, { host: make(), w: 100, h: 50, p: 300, bars });
    assert.equal(t.timers(), 1);
    const before = bars.top.style.transform; const writes = cup.writes.length; t.tick();
    assert.notEqual(bars.top.style.transform, before);
    assert.equal(spiral.props['--amb-spiral-deg'], undefined);
    assert.equal(cup.props['--amb-steam-op-1'], '0.6');
    assert.equal(cup.writes.length, writes);
    t.join(light); assert.ok(spiral.props['--amb-spiral-deg']);
    light.isConnected = false; t.tick();
    assert.equal(t.timers(), 1);
    assert.equal(spiral.props['--amb-spiral-deg'], undefined);
    t.api.unregisterComet(ring);
    assert.equal(t.timers(), 0);
});

test('only a working or background light and a busy pulse move decoration; a notice light and the connection badge do not', () => {
    for (const [type, inner, moves] of [['status-lights', 'working', true], ['status-lights', 'background', true],
        ['busy-pulses', null, true], ['status-lights', 'notice', false], ['status-lights', null, false]]) {
        const t = boot(); const status = make(); const spiral = make();
        t.join(status, type, inner); t.join(spiral, 'avatar-spiral'); t.tick();
        assert.equal(t.timers(), 1, `${type} ${inner}`);
        assert.equal(spiral.props['--amb-spiral-deg'] !== undefined, moves, `${type} ${inner}`);
    }
});

test('a notice light that starts working moves decoration, also with the light\'s own motion switched off', () => {
    const t = boot({ off: new Set(['status-lights']) }); const light = make(); const spiral = make();
    t.join(light, 'status-lights', 'notice'); t.join(spiral, 'avatar-spiral');
    assert.equal(t.timers(), 0);
    light.attrs['data-inner'] = 'working'; t.state.lights([{ target: light }]);
    assert.equal(t.timers(), 1);
    assert.ok(spiral.props['--amb-spiral-deg']);
});

test('a light that settles keeps its element but leaves the clock', () => {
    const t = boot(); const a = make(); t.join(a); t.tick();
    t.state.lights([{ target: a }]);
    assert.equal(t.timers(), 1);
    a.animation = 'none'; t.state.lights([{ target: a }]);
    assert.equal(t.timers(), 0);
    assert.equal(a.deg, undefined);
});

test('a status light whose motion is switched off holds still and still counts as an agent at work', () => {
    const t = boot(); const light = make(); const spiral = make();
    t.join(light); t.join(spiral, 'avatar-spiral');
    t.state.off.add('status-lights'); t.change(); t.tick();
    assert.equal(t.timers(), 1);
    assert.equal(light.deg, undefined);
    assert.ok(spiral.props['--amb-spiral-deg']);
});

test('an unrelated animation never joins', () => {
    const t = boot(); t.fire('animationstart', { animationName: 'status-led-breathe', target: make() });
    assert.equal(t.timers(), 0);
});

test('zero timers when no wearer is connected, and the timer stops on the first tick after the last one goes', () => {
    const t = boot(); assert.equal(t.timers(), 0);
    const a = make(); t.join(a); assert.equal(t.timers(), 1);
    a.isConnected = false; t.tick();
    assert.equal(t.timers(), 0);
});

for (const [name, set, clear] of [
    ['calm', (t) => { t.rootAttrs['data-calm'] = 'blur'; }, (t) => { delete t.rootAttrs['data-calm']; }],
    ['data-oc-still', (t) => { t.rootAttrs['data-oc-still'] = ''; }, (t) => { delete t.rootAttrs['data-oc-still']; }],
    ['document.hidden', (t) => { t.document.hidden = true; }, (t) => { t.document.hidden = false; }],
]) {
    test(`${name} stops the timer, holds the step, and clearing it re-arms`, () => {
        const t = boot(); const a = make(); t.join(a); t.tick(); t.tick();
        set(t); t.change();
        assert.equal(t.timers(), 0);
        assert.equal(a.deg, degAt(2));
        clear(t); t.change();
        assert.equal(t.timers(), 1);
        t.tick(); assert.equal(a.deg, degAt(3));
    });
}

test('already calm at join time: no timer', () => {
    const t = boot({ calm: true }); t.join(make());
    assert.equal(t.timers(), 0);
});

test('carnivore:calm and visibilitychange re-evaluate in the same turn', () => {
    const t = boot(); const a = make(); t.join(a);
    t.rootAttrs['data-calm'] = 'blur'; t.fire('carnivore:calm', { detail: { calm: true } });
    assert.equal(t.timers(), 0);
    delete t.rootAttrs['data-calm']; t.document.hidden = true; t.fire('visibilitychange');
    assert.equal(t.timers(), 0);
    t.document.hidden = false; t.fire('visibilitychange');
    assert.equal(t.timers(), 1);
});

test('OS reduce motion (and the animations setting) removes the step: the still look; clearing re-arms', () => {
    const t = boot(); const a = make(); t.join(a); t.tick();
    t.state.reduced = true; t.state.mqf();
    assert.equal(t.timers(), 0);
    assert.equal(a.deg, undefined);
    t.state.reduced = false; t.change();
    assert.equal(t.timers(), 1);
    assert.equal(a.deg, degAt(1));
});

test('a switched-off type stops only its own wearer, and the timer stays for the others', () => {
    const t = boot(); const light = make(); const ring = make(); const spiral = make();
    t.join(light); t.join(ring, 'dialog-glow'); t.join(spiral, 'avatar-spiral'); t.tick();
    t.state.off.add('dialog-glow'); t.change();
    assert.equal(ring.props['--amb-sheen-deg'], undefined);
    assert.equal(t.timers(), 1);
    t.tick();
    assert.equal(ring.props['--amb-sheen-deg'], undefined);
    assert.ok(spiral.props['--amb-spiral-deg']);
    t.state.off.clear(); t.change();
    assert.ok(ring.props['--amb-sheen-deg']);
});

test('a wearer the pauser marked off-screen holds its step and, alone, leaves no timer; showing it again re-arms', () => {
    const t = boot(); const a = make(); t.join(a); t.tick();
    a.attrs['data-anim-offscreen'] = ''; t.fire('carnivore:amb-visibility');
    assert.equal(t.timers(), 0);
    assert.equal(a.deg, degAt(1));
    delete a.attrs['data-anim-offscreen']; t.fire('carnivore:amb-visibility');
    assert.equal(t.timers(), 1);
});

test('a wearer under a visibility cover holds and leaves no timer; lifting the cover (watched by a class observer only while covered) re-arms', () => {
    const t = boot(); const a = make(); t.join(a); t.tick();
    assert.equal(t.state.cover, undefined);
    a.covered = true; t.tick();
    assert.equal(t.timers(), 0);
    assert.equal(a.deg, degAt(1));
    assert.equal(t.state.cover.live, true);
    a.covered = false; t.state.cover.cb();
    assert.equal(t.timers(), 1);
    assert.equal(t.state.cover.live, false);
});

test('a cover that arrives after the cover watcher exists is watched too, so lifting it restarts the timer', () => {
    const t = boot(); const measure = {}; const pane = {}; const visible = make();
    const inMeasure = Object.assign(make(), { covered: true, closest: () => measure });
    const inPane = Object.assign(make(), { covered: true, closest: () => pane });
    t.join(visible); t.join(inMeasure); t.join(inPane);
    visible.isConnected = false; t.tick();
    assert.equal(t.timers(), 0);
    assert.ok(t.state.cover.targets.has(pane), 'the pane that holds the hidden light is watched');
    inPane.covered = false; t.state.cover.cb();
    assert.equal(t.timers(), 1);
});

test('every cover in the ticker is also in animation-pause.css', () => {
    const css = fs.readFileSync(path.join(ROOT, 'css', 'animation-pause.css'), 'utf8');
    const covers = JS.match(/var COVERS = ([\s\S]*?);\n/)[1].replace(/['+\n]/g, '').split(',').map((x) => x.trim().replace(/\s+/g, ' '));
    assert.ok(covers.length >= 7);
    for (const c of covers) assert.ok(css.includes(c), c);
});

test('every amb-join keyframe names an animation type that has a rule in animation-types.css', () => {
    const css = fs.readFileSync(path.join(ROOT, 'css', 'animation-pause.css'), 'utf8');
    const types = fs.readFileSync(path.join(ROOT, 'css', 'animation-types.css'), 'utf8');
    const ids = [...css.matchAll(/@keyframes amb-join-([\w-]+)/g)].map((m) => m[1]);
    assert.ok(ids.length >= 1);
    for (const id of ids) assert.ok(types.includes('data-anim-off~="' + id + '"'), id);
});

test('no Motion helper on the page: the ticker installs nothing', () => {
    const ctx = { document: { documentElement: {}, addEventListener() { throw new Error('should not listen'); } }, window: {} };
    vm.runInNewContext(JS, ctx);
});

test('the sources carry no infinite animation for the ring', () => {
    const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '');
    const ring = strip(fs.readFileSync(path.join(ROOT, 'css', 'popup-focus.css'), 'utf8'));
    assert.doesNotMatch(ring, /popup-focus-turn\s+6s|@keyframes\s+popup-focus-turn|@keyframes\s+popup-focus-orbit|@property\s+--pf-angle/);
    assert.match(ring, /\.popup-focus-turn > \.pf-sheen::before \{[^}]*transform: rotate\(var\(--amb-sheen-deg, 0deg\)\)/);
});
