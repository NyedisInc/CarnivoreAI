/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import Tabs, { type TabDef } from './Tabs.svelte';

class FakeObserver {
    static all: FakeObserver[] = [];
    readonly watched = new Set<Element>();
    constructor(private readonly callback: ResizeObserverCallback) { FakeObserver.all.push(this); }
    observe(el: Element): void { this.watched.add(el); }
    unobserve(el: Element): void { this.watched.delete(el); }
    disconnect(): void { this.watched.clear(); }
    static resize(el: Element): void {
        for (const o of FakeObserver.all) if (o.watched.has(el)) o.callback([{ target: el } as ResizeObserverEntry], o as unknown as ResizeObserver);
    }
}

let mounted: Record<string, unknown> | null = null;

afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    FakeObserver.all = [];
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
});

function box(el: HTMLElement, client: number, scroll: () => number): void {
    Object.defineProperty(el, 'clientWidth', { configurable: true, get: () => client });
    Object.defineProperty(el, 'scrollWidth', { configurable: true, get: scroll });
}

describe('Tabs fade', () => {
    test('a tab that grows past the strip after mount turns the end fade on, though the strip itself never resized', () => {
        vi.stubGlobal('ResizeObserver', FakeObserver);
        const tabs: TabDef[] = [{ id: 'a', label: 'discussion' }, { id: 'b', label: 'links' }];
        mounted = mount(Tabs, { target: document.body, props: { tabs, active: 'a', onSelect: () => {}, label: 'task', idBase: 'fade' } });
        const strip = document.querySelector<HTMLElement>('.oc-ptabs') as HTMLElement;
        const list = strip.querySelector<HTMLElement>('[role="tablist"]') as HTMLElement;
        let content = 832;
        box(list, 832, () => content);
        flushSync();
        FakeObserver.resize(list);
        flushSync();
        expect(strip.classList.contains('oc-ptabs--fade-end')).toBe(false);

        content = 879;
        FakeObserver.resize(list.querySelectorAll('[role="tab"]')[1] as Element);
        flushSync();
        expect(strip.classList.contains('oc-ptabs--fade-end')).toBe(true);
    });
});
