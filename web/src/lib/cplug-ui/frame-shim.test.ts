/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const SHIM = readFileSync(resolve(process.cwd(), '../src/plugins/host/carnivore_frame.js'), 'utf8');
const NONCE = 's'.repeat(32);

let parentPost: ReturnType<typeof vi.fn>;
const listeners: Array<[EventTarget, string, EventListener]> = [];

function load(): void {
    parentPost = vi.fn();
    Object.defineProperty(window, 'parent', { value: { postMessage: parentPost }, configurable: true });
    for (const target of [window, document] as EventTarget[]) {
        const add = target.addEventListener.bind(target);
        vi.spyOn(target, 'addEventListener').mockImplementation(((type: string, fn: EventListener, o?: unknown) => { listeners.push([target, type, fn]); add(type, fn, o as boolean); }) as never);
    }
    // eslint-disable-next-line no-new-func -- the shim is the host's own file, read from this repo
    new Function(SHIM)();
}
const init = (nonce = NONCE): void => void window.dispatchEvent(new MessageEvent('message', { data: { verb: 'init', nonce }, source: window.parent as unknown as Window }));
const key = (k: string, over: KeyboardEventInit = {}, target: Element | Document = document): void => void target.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...over }));

beforeEach(() => { document.body.innerHTML = ''; });
afterEach(() => { for (const [t, type, fn] of listeners.splice(0)) t.removeEventListener(type, fn); vi.restoreAllMocks(); });

describe('Escape', () => {
    test('a plain Escape goes up as ui.escape with the nonce, and nothing else does', () => {
        load();
        init();
        key('Escape');
        expect(parentPost).toHaveBeenCalledTimes(1);
        expect(parentPost).toHaveBeenCalledWith({ nonce: NONCE, verb: 'ui.escape' }, '*');
        for (const k of ['a', 'Enter', 'Tab', 'Backspace']) key(k);
        expect(parentPost).toHaveBeenCalledTimes(1);
    });

    test('a modified, repeated, handled or typed-in-a-field Escape stays inside', () => {
        load();
        init();
        key('Escape', { ctrlKey: true });
        key('Escape', { shiftKey: true });
        key('Escape', { repeat: true });
        const field = document.createElement('input');
        document.body.append(field);
        key('Escape', {}, field);
        document.addEventListener('keydown', (e) => e.preventDefault(), { once: true });
        key('Escape');
        expect(parentPost).not.toHaveBeenCalled();
    });

    test('sends nothing before the host handed over the nonce, and takes a second init for nothing', () => {
        load();
        key('Escape');
        expect(parentPost).not.toHaveBeenCalled();
        init();
        init('z'.repeat(32));
        key('Escape');
        expect(parentPost).toHaveBeenCalledWith({ nonce: NONCE, verb: 'ui.escape' }, '*');
    });
});

describe('scroll', () => {
    function box(): HTMLElement {
        const el = document.createElement('div');
        el.style.overflowY = 'auto';
        Object.defineProperty(el, 'scrollHeight', { value: 500, configurable: true });
        Object.defineProperty(el, 'clientHeight', { value: 100, configurable: true });
        el.scrollBy = vi.fn() as never;
        document.body.append(el);
        document.elementFromPoint = (() => el) as never;
        return el;
    }
    const scroll = (data: Record<string, unknown>, source: unknown = window.parent): void =>
        void window.dispatchEvent(new MessageEvent('message', { data: { verb: 'scroll', ...data }, source: source as Window }));

    test('moves the scrollable element under the point', () => {
        load();
        init();
        const el = box();
        scroll({ nonce: NONCE, x: 10, y: 10, dx: 0, dy: 120 });
        expect(el.scrollBy).toHaveBeenCalledWith(0, 120);
    });

    test('ignores another window, a wrong nonce and junk numbers', () => {
        load();
        init();
        const el = box();
        scroll({ nonce: NONCE, x: 10, y: 10, dx: 0, dy: 120 }, {});
        scroll({ nonce: 'x'.repeat(32), x: 10, y: 10, dx: 0, dy: 120 });
        scroll({ nonce: NONCE, x: 10, y: 10, dx: 'a', dy: Infinity });
        expect(el.scrollBy).not.toHaveBeenCalled();
    });
});

describe('click (#3419)', () => {
    test('a click {x, y} with the nonce presses the element under the point; a wrong nonce or another window does nothing', () => {
        load();
        init();
        const btn = document.createElement('button');
        document.body.append(btn);
        vi.spyOn(document, 'elementFromPoint').mockReturnValue(btn);
        const seen: string[] = [];
        for (const t of ['pointerdown', 'mousedown', 'mouseup', 'click']) btn.addEventListener(t, () => void seen.push(t));
        const send = (data: Record<string, unknown>, source: unknown = window.parent): void => void window.dispatchEvent(new MessageEvent('message', { data, source: source as Window }));
        send({ verb: 'click', nonce: 'wrong', x: 5, y: 5 });
        send({ verb: 'click', nonce: NONCE, x: 5, y: 5 }, window);
        expect(seen).toEqual([]);
        send({ verb: 'click', nonce: NONCE, x: 5, y: 5 });
        expect(seen).toContain('click');
        expect(seen.indexOf('mousedown')).toBeLessThan(seen.indexOf('click'));
    });
});
