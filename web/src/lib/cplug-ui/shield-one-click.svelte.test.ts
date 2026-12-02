/** @vitest-environment jsdom */
import { flushSync, mount, tick, unmount } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import ViewFrame from './ViewFrame.svelte';

const mounted: Array<() => void> = [];
afterEach(() => { while (mounted.length) mounted.pop()?.(); document.body.innerHTML = ''; vi.restoreAllMocks(); vi.useRealTimers(); });

const plugin = { cplugId: 'h', name: 'h', unverified: true, declared: { routes: [], tools: [] } };

async function rig() {
    const host = document.createElement('div');
    document.body.append(host);
    const instance = mount(ViewFrame, { target: host, props: { plugin, view: 'v', surface: 'panel', viewSrc: 'https://x.example/v', t: (k: string) => k } });
    mounted.push(() => unmount(instance));
    await tick();
    flushSync();
    const frame = host.querySelector('iframe') as HTMLIFrameElement;
    const posted: Array<Record<string, unknown>> = [];
    vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation((m: unknown) => void posted.push(m as Record<string, unknown>));
    frame.dispatchEvent(new Event('load'));
    flushSync();
    return { host, frame, posted };
}

const press = (el: Element, over: PointerEventInit = {}): void => void el.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, clientX: 20, clientY: 30, ...over }));
const gate = (host: HTMLElement): Element | null => host.querySelector('[data-cplug-gate]');

describe('the arming click', () => {
    test('is not undone by the window focus it causes, and reaches the frame as a click', async () => {
        const r = await rig();
        press(gate(r.host)!);
        flushSync();
        window.dispatchEvent(new Event('focus'));
        flushSync();
        expect(gate(r.host)).toBeNull();
        const click = r.posted.find((m) => m.verb === 'click');
        expect(click).toBeDefined();
        expect(Number.isFinite(click?.x as number) && Number.isFinite(click?.y as number)).toBe(true);
    });

    test('a later focus return (the owner came back to the window) still re-shields', async () => {
        const r = await rig();
        press(gate(r.host)!);
        flushSync();
        window.dispatchEvent(new Event('focus'));
        window.dispatchEvent(new Event('focus')); // the owner's
        flushSync();
        expect(gate(r.host)).not.toBeNull();
    });

    test('a ctrl press or a right press arms nothing and forwards nothing', async () => {
        const r = await rig();
        press(gate(r.host)!, { ctrlKey: true });
        press(gate(r.host)!, { button: 2 });
        flushSync();
        expect(gate(r.host)).not.toBeNull();
        expect(r.posted.some((m) => m.verb === 'click')).toBe(false);
    });
});
