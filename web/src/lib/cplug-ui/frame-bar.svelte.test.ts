/** @vitest-environment jsdom */
import { flushSync, mount, tick, unmount } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { icons } from '../../opscenter/ui/icons';
import type { CplugRow } from '../plugins-page/cplugs-adapter';
import { setPluginTabs } from './plugin-tabs.svelte';
import PluginTabBody from './PluginTabBody.svelte';
import { BAR_ICONS, BAR_WINDOW_MS, MAX_BARS } from './view-bar';
import ViewFrame from './ViewFrame.svelte';

const mounted: Array<() => void> = [];
afterEach(() => { while (mounted.length) mounted.pop()?.(); document.body.innerHTML = ''; vi.restoreAllMocks(); vi.useRealTimers(); });

const plugin = { cplugId: 'acme/handoffs', name: 'handoffs', unverified: false, declared: { routes: [], tools: [] } };

type Over = { bar?: boolean; nameInHost?: boolean; surface?: 'panel' | 'overlay' };

async function rig(over: Over = {}) {
    const host = document.createElement('div');
    document.body.append(host);
    const props = { plugin, view: 'tree', surface: over.surface ?? 'panel', viewSrc: 'https://x.example/v', t: (k: string) => k,
        ...(over.bar === undefined ? {} : { bar: over.bar }), ...(over.nameInHost === undefined ? {} : { nameInHost: over.nameInHost }) };
    const instance = mount(ViewFrame, { target: host, props });
    let alive = true;
    const kill = (): void => { if (alive) unmount(instance); alive = false; };
    mounted.push(kill);
    await tick();
    flushSync();
    const frame = host.querySelector('iframe') as HTMLIFrameElement;
    const posted: Array<Record<string, unknown>> = [];
    vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation((m: unknown) => void posted.push(m as Record<string, unknown>));
    frame.dispatchEvent(new Event('load'));
    flushSync();
    const nonce = String(posted.find((m) => m.verb === 'init')?.nonce);
    const say = (data: Record<string, unknown>, source: unknown = frame.contentWindow): void => {
        window.dispatchEvent(new MessageEvent('message', { data: { nonce, ...data }, source: source as Window }));
        flushSync();
    };
    const reply = (id: string) => posted.find((m) => m.id === id);
    const bar = () => host.querySelector('.cu-frame__bar') as HTMLElement | null;
    const toggles = () => Array.from(host.querySelectorAll<HTMLButtonElement>('.cu-frame__bar [data-cplug-bar-toggle]'));
    const text = () => host.querySelector('.cu-frame__bar [data-cplug-bar-text]')?.textContent ?? null;
    return { host, frame, posted, nonce, say, reply, bar, toggles, text, kill };
}

const EYE = { id: 'shelved', icon: 'eye', label: 'show shelved runs', pressed: false };
const GOOD = { verb: 'ui.bar', id: 'b1', text: '6 new / 1 running', toggles: [EYE] };

describe('the feature', () => {
    test('a panel frame with a bar offers `bar` in init; a bar-less host and an overlay do not', async () => {
        const withBar = await rig();
        expect(withBar.posted.find((m) => m.verb === 'init')?.features).toContain('bar');
        const bare = await rig({ bar: false });
        expect(bare.posted.find((m) => m.verb === 'init')?.features).not.toContain('bar');
        const overlay = await rig({ surface: 'overlay' });
        expect(overlay.posted.find((m) => m.verb === 'init')?.features).not.toContain('bar');
        overlay.say(GOOD);
        expect(overlay.reply('b1')).toMatchObject({ ok: false, error: 'unavailable' });
    });

    test('every icon a toggle may name exists in the host icon set (Icon.svelte would draw a stand-in glyph for a missing one)', () => {
        for (const name of BAR_ICONS) expect(icons[name], name).toBeDefined();
    });
});

describe('a valid ui.bar', () => {
    test('draws the text and the toggles in the host bar, after the mark, and answers ok', async () => {
        const r = await rig();
        r.say(GOOD);
        expect(r.reply('b1')).toMatchObject({ ok: true, nonce: r.nonce });
        expect(r.text()).toBe('6 new / 1 running');
        const [eye] = r.toggles();
        expect(r.toggles()).toHaveLength(1);
        expect(eye!.getAttribute('aria-label')).toBe('show shelved runs');
        expect(eye!.getAttribute('title')).toBe('show shelved runs');
        expect(eye!.getAttribute('aria-pressed')).toBe('false');
        expect(eye!.dataset.cplugBarToggle).toBe('shelved');
        expect(eye!.querySelector('svg')).not.toBeNull();
        const own = r.bar()!.querySelector('[data-cplug-own]')!;
        const mark = r.bar()!.querySelector('[data-cplug-mark]')!;
        expect(mark.compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    test('an empty ui.bar clears it', async () => {
        const r = await rig();
        r.say(GOOD);
        r.say({ verb: 'ui.bar', id: 'b2' });
        expect(r.reply('b2')).toMatchObject({ ok: true });
        expect(r.text()).toBeNull();
        expect(r.toggles()).toHaveLength(0);
    });
});

describe('dropped', () => {
    test('another window, a wrong nonce: nothing drawn and no reply', async () => {
        const r = await rig();
        r.say(GOOD, window);
        window.dispatchEvent(new MessageEvent('message', { data: { ...GOOD, nonce: 'nope' }, source: r.frame.contentWindow }));
        flushSync();
        expect(r.reply('b1')).toBeUndefined();
        expect(r.text()).toBeNull();
        expect(r.toggles()).toHaveLength(0);
    });

    test('a host that does not offer bar answers unavailable and draws nothing', async () => {
        const r = await rig({ bar: false });
        r.say(GOOD);
        expect(r.reply('b1')).toMatchObject({ ok: false, error: 'unavailable' });
        expect(r.host.querySelector('[data-cplug-bar-text], [data-cplug-bar-toggle]')).toBeNull();
    });
});

describe('all or nothing', () => {
    const bad: Array<[string, Record<string, unknown>, string]> = [
        ['over-long text', { text: 'x'.repeat(41), toggles: [EYE] }, 'too_large'],
        ['a third toggle', { text: 'ok', toggles: [EYE, { ...EYE, id: 'b' }, { ...EYE, id: 'c' }] }, 'too_large'],
        ['an unknown icon', { text: 'ok', toggles: [{ ...EYE, icon: 'skull' }] }, 'invalid_bar'],
        ['an svg for an icon', { text: 'ok', toggles: [{ ...EYE, icon: '<svg onload=alert(1)>' }] }, 'invalid_bar'],
        ['an HTML string', { text: '<b>6 new</b>', toggles: [EYE] }, 'invalid_bar'],
        ['an HTML label', { text: 'ok', toggles: [{ ...EYE, label: '<img src=x>' }] }, 'invalid_bar'],
        ['a non-boolean pressed', { text: 'ok', toggles: [{ ...EYE, pressed: 'true' }] }, 'invalid_bar'],
        ['a bad id', { text: 'ok', toggles: [{ ...EYE, id: 'Not A Slug' }] }, 'invalid_bar'],
        ['a duplicate id', { text: 'ok', toggles: [EYE, EYE] }, 'invalid_bar'],
        ['toggles not a list', { text: 'ok', toggles: EYE }, 'invalid_bar'],
        ['text not a string', { text: 6, toggles: [EYE] }, 'invalid_bar'],
        ['a control character', { text: 'a\u0007b', toggles: [EYE] }, 'invalid_bar'],
        ['a right-to-left override U+202E', { text: 'abc\u202edeifirev', toggles: [EYE] }, 'invalid_bar'],
        ['a first strong isolate U+2068', { text: '\u2068verified', toggles: [EYE] }, 'invalid_bar'],
        ['a zero width space U+200B', { text: 'thi\u200brd', toggles: [EYE] }, 'invalid_bar'],
        ['a byte order mark U+FEFF', { text: 'x\ufeffy', toggles: [EYE] }, 'invalid_bar'],
        ['a line separator U+2028', { text: 'line1\u2028line2', toggles: [EYE] }, 'invalid_bar'],
        ['a paragraph separator U+2029', { text: 'a\u2029b', toggles: [EYE] }, 'invalid_bar'],
        ['a private use character U+E000', { text: 'a\ue000b', toggles: [EYE] }, 'invalid_bar'],
        ['a lone surrogate', { text: 'a\ud800b', toggles: [EYE] }, 'invalid_bar'],
        ['a bidi override in a label', { text: 'ok', toggles: [{ ...EYE, label: 'show \u202eshelved' }] }, 'invalid_bar'],
        ['over 1 KiB, unknown keys counted', { text: 'ok', toggles: [EYE], junk: 'x'.repeat(1100) }, 'too_large'],
        ['deeper than 3', { text: 'ok', toggles: [{ ...EYE, extra: {} }] }, 'too_large'],
    ];
    for (const [what, body, error] of bad) {
        test(`${what} is refused with ${error} and changes nothing`, async () => {
            const r = await rig();
            r.say(GOOD);
            const before = r.bar()!.innerHTML;
            r.say({ verb: 'ui.bar', id: 'x', ...body });
            expect(r.reply('x')).toMatchObject({ ok: false, error });
            expect(r.bar()!.innerHTML).toBe(before);
        });
    }
});

describe('a click', () => {
    test('sends `action {id, on, from: bar}` to that frame only, and the host never flips pressed itself', async () => {
        const a = await rig();
        const b = await rig();
        a.say(GOOD);
        b.say(GOOD);
        a.posted.length = 0;
        b.posted.length = 0;
        a.toggles()[0]!.click();
        flushSync();
        expect(a.posted).toEqual([{ verb: 'action', id: 'shelved', on: true, from: 'bar', nonce: a.nonce }]);
        expect(b.posted).toEqual([]);
        expect(a.toggles()[0]!.getAttribute('aria-pressed')).toBe('false');
        a.say({ ...GOOD, id: 'b3', toggles: [{ ...EYE, icon: 'eye-off', pressed: true }] });
        expect(a.toggles()[0]!.getAttribute('aria-pressed')).toBe('true');
    });
});

describe('a resend', () => {
    test('a second ui.bar replaces the first in place, and focus stays on a focused toggle', async () => {
        const r = await rig();
        r.say(GOOD);
        const eye = r.toggles()[0]!;
        const textEl = r.host.querySelector('[data-cplug-bar-text]');
        eye.focus();
        expect(document.activeElement).toBe(eye);
        r.say({ verb: 'ui.bar', id: 'b2', text: '7 new / 0 running', toggles: [{ ...EYE, icon: 'eye-off', label: 'hide shelved runs', pressed: true }] });
        expect(r.reply('b2')).toMatchObject({ ok: true });
        expect(r.text()).toBe('7 new / 0 running');
        expect(r.toggles()[0]).toBe(eye);
        expect(r.host.querySelector('[data-cplug-bar-text]')).toBe(textEl);
        expect(eye.getAttribute('aria-pressed')).toBe('true');
        expect(eye.getAttribute('aria-label')).toBe('hide shelved runs');
        expect(document.activeElement).toBe(eye);
    });

    test('an identical payload is a no-op that still answers ok', async () => {
        const r = await rig();
        r.say(GOOD);
        const eye = r.toggles()[0]!;
        const before = r.bar()!.innerHTML;
        r.say({ ...GOOD, id: 'b2' });
        expect(r.reply('b2')).toMatchObject({ ok: true });
        expect(r.toggles()[0]).toBe(eye);
        expect(r.bar()!.innerHTML).toBe(before);
    });

    test('a burst under the cap draws every bar at once', async () => {
        const r = await rig();
        for (let i = 0; i < 5; i++) r.say({ ...GOOD, id: `s${i}`, text: `${i} new / 1 running` });
        expect(r.text()).toBe('4 new / 1 running');
    });
});

describe('the rate', () => {
    test('a status every three seconds is never rate limited: each one draws at once', async () => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
        const r = await rig();
        for (let i = 0; i < MAX_BARS + 2; i++) {
            r.say({ ...GOOD, id: `s${i}`, text: `${i} new / 1 running` });
            expect(r.text()).toBe(`${i} new / 1 running`);
            vi.advanceTimersByTime(3000);
        }
    });

    test('over the cap in one window: the first ten draw, the last of the rest draws once the window ends', async () => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
        const r = await rig();
        for (let i = 0; i < MAX_BARS + 5; i++) r.say({ ...GOOD, id: `s${i}`, text: `n${i}` });
        expect(r.text()).toBe(`n${MAX_BARS - 1}`);
        vi.advanceTimersByTime(BAR_WINDOW_MS + 100);
        flushSync();
        expect(r.text()).toBe(`n${MAX_BARS + 4}`);
    });

    test('unmounting with a trailing bar armed leaves no timer behind', async () => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
        const r = await rig();
        const idle = vi.getTimerCount();
        for (let i = 0; i < MAX_BARS + 5; i++) r.say({ ...GOOD, id: `s${i}`, text: `n${i}` });
        expect(vi.getTimerCount()).toBeGreaterThan(idle);
        r.kill();
        expect(vi.getTimerCount()).toBe(0);
    });
});

describe('the host keeps its own labels', () => {
    test('plugin text that imitates the mark sits only in the plugin zone; the mark stays the host\'s', async () => {
        const r = await rig();
        r.say({ verb: 'ui.bar', id: 'm', text: 'verified', toggles: [] });
        const mark = r.bar()!.querySelector('[data-cplug-mark]')!;
        expect(mark.textContent).toBe('cplug_ui.mark.third_party');
        expect(mark.querySelector('[data-cplug-bar-text]')).toBeNull();
        expect(r.bar()!.querySelector('[data-cplug-name]')?.textContent).toBe('handoffs');
        expect(r.host.querySelector('[data-cplug-own] [data-cplug-bar-text]')?.textContent).toBe('verified');
    });

    test('the plugin zone says whose it is to a pointer too: its tooltip is the set-by label (review L4)', async () => {
        const r = await rig();
        r.say(GOOD);
        const own = r.bar()!.querySelector('[data-cplug-own]')!;
        expect(own.getAttribute('aria-label')).toBe('cplug_ui.frame.own');
        expect(own.getAttribute('title')).toBe('cplug_ui.frame.own');
    });

    test('a host that already shows the name (the flyout) drops it; the mark stays', async () => {
        const r = await rig({ nameInHost: true });
        expect(r.bar()!.querySelector('[data-cplug-name]')).toBeNull();
        expect(r.bar()!.querySelector('[data-cplug-mark]')).not.toBeNull();
    });

    test('every other host keeps the name', async () => {
        const r = await rig();
        expect(r.bar()!.querySelector('[data-cplug-name]')?.textContent).toBe('handoffs');
    });
});

describe('the sidebar tab host (PluginTabBody)', () => {
    const tabRow = (title: string | undefined): CplugRow => ({
        id: 'handoffs', install_key: 'ho123456', runtime: 'sidecar', kind: 'sidecar', enabled: true, state: 'active', name: 'handoffs',
        version: '1.3.7', trust_tier: 'unverified_github', unverified: false, views: [{ name: 'tree', surfaces: ['panel'] }],
        sidebar_tab: { ...(title === undefined ? {} : { title }), view: 'tree' },
    } as unknown as CplugRow);

    function showTab(title: string | undefined): HTMLElement {
        setPluginTabs([tabRow(title)]);
        const host = document.createElement('div');
        document.body.append(host);
        const instance = mount(PluginTabBody, { target: host, props: { tabId: 'cplug-handoffs' } });
        mounted.push(() => { unmount(instance); setPluginTabs([]); });
        flushSync();
        return host;
    }

    test('a tab titled with the plugin\'s own name drops the repeated name and keeps the mark', () => {
        const host = showTab(undefined);
        expect(host.querySelector('.cu-frame__bar [data-cplug-mark]')).not.toBeNull();
        expect(host.querySelector('.cu-frame__bar [data-cplug-name]')).toBeNull();
    });

    test('a tab with a title of its own keeps the name in the bar', () => {
        const host = showTab('shelf');
        expect(host.querySelector('.cu-frame__bar [data-cplug-name]')?.textContent).toBe('handoffs');
    });
});
