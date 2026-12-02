/** @vitest-environment jsdom */
import { flushSync, mount, tick, unmount } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import ViewFrame from './ViewFrame.svelte';

const mounted: Array<() => void> = [];
afterEach(() => { while (mounted.length) mounted.pop()?.(); document.body.innerHTML = ''; vi.restoreAllMocks(); });

const plugin = { cplugId: 'h', name: 'h', unverified: true, declared: { routes: [], tools: ['do'] } };

async function rig(over: { surface?: 'panel' | 'overlay'; viewRole?: 'menu' | 'panel' } = {}) {
    const host = document.createElement('div');
    document.body.append(host);
    const instance = mount(ViewFrame, { target: host, props: { plugin, view: 'v', surface: over.surface ?? 'panel', viewRole: over.viewRole, viewSrc: 'https://x.example/v', t: (k: string) => k } });
    mounted.push(() => unmount(instance));
    await tick();
    flushSync();
    const frame = host.querySelector('iframe') as HTMLIFrameElement;
    const posted: Array<Record<string, unknown>> = [];
    vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation((m: unknown) => void posted.push(m as Record<string, unknown>));
    frame.dispatchEvent(new Event('load'));
    flushSync();
    const nonce = String(posted.find((m) => m.verb === 'init')?.nonce);
    const say = (data: Record<string, unknown>): void => void window.dispatchEvent(new MessageEvent('message', { data: { nonce, ...data }, source: frame.contentWindow }));
    return { host, frame, posted, nonce, say };
}

describe('Esc from inside the frame', () => {
    test('a focused frame\'s ui.escape bubbles a plain Escape keydown from the frame element', async () => {
        const r = await rig({ viewRole: 'menu' });
        r.frame.focus();
        const seen: KeyboardEvent[] = [];
        r.host.addEventListener('keydown', (e) => void seen.push(e));
        r.say({ verb: 'ui.escape' });
        expect(seen).toHaveLength(1);
        expect(seen[0]).toMatchObject({ key: 'Escape', shiftKey: false, ctrlKey: false, altKey: false, metaKey: false });
        expect(seen[0]?.target).toBe(r.frame);
    });

    test('a frame that does not hold focus cannot close anything', async () => {
        const r = await rig();
        (document.activeElement as HTMLElement | null)?.blur();
        const seen = vi.fn();
        r.host.addEventListener('keydown', seen);
        r.say({ verb: 'ui.escape' });
        expect(seen).not.toHaveBeenCalled();
    });
});

describe('the wheel over an unarmed panel', () => {
    test('is handed to the frame as a scroll event at a point inside it, and does not arm the frame', async () => {
        const r = await rig();
        const shield = r.host.querySelector('[data-cplug-gate]') as HTMLElement;
        r.posted.length = 0;
        shield.dispatchEvent(new WheelEvent('wheel', { deltaX: 0, deltaY: 120, clientX: 30, clientY: 40, bubbles: true }));
        const scroll = r.posted.find((m) => m.verb === 'scroll');
        expect(scroll).toMatchObject({ dx: 0, dy: 120, nonce: r.nonce });
        expect(Number.isFinite(scroll?.x as number)).toBe(true);
        expect(r.host.querySelector('[data-cplug-gate]')).not.toBeNull();
    });

    test('only finite, bounded deltas are sent', async () => {
        const r = await rig();
        const shield = r.host.querySelector('[data-cplug-gate]') as HTMLElement;
        r.posted.length = 0;
        shield.dispatchEvent(new WheelEvent('wheel', { deltaY: 1e9, bubbles: true }));
        const dy = r.posted.find((m) => m.verb === 'scroll')?.dy as number;
        expect(Math.abs(dy)).toBeLessThanOrEqual(2000);
    });
});
