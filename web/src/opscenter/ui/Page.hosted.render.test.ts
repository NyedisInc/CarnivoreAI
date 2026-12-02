/** @vitest-environment jsdom */
import { flushSync, mount, tick, unmount } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import HostFrameFixture from './fixtures/HostFrameFixture.svelte';
import InsetHostFixture from './InsetHostFixture.svelte';
import { menuPageState } from '../../lib/menu-page/menu-page-shell.svelte';
import { viewport } from '../engine/viewport.svelte';

type Layout = 'column' | 'nav-side' | 'nav-pair';
type FixtureProps = { layout: Layout } & Record<string, unknown>;
type FixtureApp = { dropSecond: () => void };

let app: FixtureApp | null = null;

afterEach(() => {
    if (app) unmount(app);
    app = null;
    document.body.replaceChildren();
    menuPageState.surface = false;
    viewport.narrow = false;
});

async function show(props: FixtureProps): Promise<HTMLElement> {
    if (props.layout === 'nav-pair') menuPageState.surface = true;
    const target = document.createElement('div');
    document.body.append(target);
    app = mount(HostFrameFixture, { target, props }) as unknown as FixtureApp;
    for (let i = 0; i < 4; i++) await tick();
    flushSync();
    return target;
}

function hostRoot(target: HTMLElement): HTMLElement {
    const root = target.querySelector('[data-frame-region="body"]')?.closest<HTMLElement>('.oc-page');
    if (!root) throw new Error('no page root draws a body');
    return root;
}

function region(target: HTMLElement, name: string): Element | null {
    const root = hostRoot(target);
    return [...root.querySelectorAll(`[data-frame-region="${name}"]`)].find((el) => el.closest('.oc-page') === root) ?? null;
}

const press = (el: Element): void => void el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

const LAYOUTS: Layout[] = ['column', 'nav-side', 'nav-pair'];

describe.each(LAYOUTS)('a page hosted by a %s host', (layout) => {
    test('one body, one frame: the inner rows sit in the host regions and the content in the hosted wrapper', async () => {
        const target = await show({ layout });
        expect(target.querySelectorAll('[data-frame-region="body"]')).toHaveLength(1);
        expect(target.querySelectorAll('.oc-page .oc-page')).toHaveLength(0);
        expect(region(target, 'tabs')?.querySelector('[data-inner-tabs="first"]')).not.toBeNull();
        expect(region(target, 'tools')?.querySelector('[data-inner-bar="first"]')).not.toBeNull();
        expect(region(target, 'tools')?.querySelector('[data-inner-act="first"]')).not.toBeNull();
        expect(region(target, 'tools')?.textContent).toContain('3 items');
        expect(region(target, 'notes')?.querySelector('[data-inner-notes="first"]')).not.toBeNull();
        const wrapper = target.querySelector('[data-inner-body="first"]')?.closest('.oc-page__hosted');
        expect(wrapper?.classList.contains('inner-cls')).toBe(true);
        expect(wrapper?.getAttribute('data-inner')).toBe('first');
        expect(wrapper?.closest('[data-frame-region="body"]')).not.toBeNull();
        expect(wrapper?.hasAttribute('data-frame-region')).toBe(false);
    });

    test('Escape in a claimed row reaches the inner page; the host\'s own row does not forward', async () => {
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
        const onKey = vi.fn();
        const target = await show({ layout, onKey, ownNotes: true });
        press(region(target, 'tools')!.querySelector('[data-inner-bar="first"]')!);
        expect(onKey).toHaveBeenCalledTimes(1);
        press(region(target, 'notes')!.querySelector('[data-host-notes]')!);
        expect(onKey).toHaveBeenCalledTimes(1);
        expect(region(target, 'notes')?.querySelector('[data-inner-notes]')).toBeNull();
        if (import.meta.env.DEV) expect(warn).toHaveBeenCalledWith('page-notes-hidden-by-own-notes', layout === 'nav-pair' ? 'pane' : 'host');
        warn.mockRestore();
    });
});

describe('claims stack per slot', () => {
    test('the newer page\'s rows show; dropping it uncovers the older page\'s rows', async () => {
        const target = await show({ layout: 'column', second: true });
        expect(region(target, 'tools')?.querySelector('[data-inner-bar="second"]')).not.toBeNull();
        expect(region(target, 'tools')?.querySelector('[data-inner-bar="first"]')).toBeNull();
        app!.dropSecond();
        for (let i = 0; i < 3; i++) await tick();
        flushSync();
        expect(region(target, 'tools')?.querySelector('[data-inner-bar="first"]')).not.toBeNull();
        expect(region(target, 'tabs')?.querySelector('[data-inner-tabs="first"]')).not.toBeNull();
        expect(target.querySelectorAll('[data-frame-region="body"]')).toHaveLength(1);
    });
});

describe('a hosted manager frame', () => {
    test('its search rides the host tool row and Escape there still clears it; the manager classes stay on the wrapper', async () => {
        const onQuery = vi.fn();
        const target = await show({ layout: 'nav-side', kind: 'manager', query: 'x', onQuery });
        expect(target.querySelectorAll('[data-frame-region="body"]')).toHaveLength(1);
        const input = region(target, 'tools')?.querySelector('input');
        expect(input).toBeTruthy();
        press(input!);
        expect(onQuery).toHaveBeenCalledWith('');
        const wrapper = target.querySelector('.oc-page__hosted');
        expect(wrapper?.classList.contains('mgr')).toBe(true);
        expect(wrapper?.classList.contains('pledger')).toBe(true);
    });

    test('its claimed tool row keeps the manager shape, one centered line (review 1 M1; red before: the host drew wrap and end)', async () => {
        const target = await show({ layout: 'nav-side', kind: 'manager' });
        const tools = region(target, 'tools');
        expect(tools?.getAttribute('data-tool-row')).toBe('line');
        expect(tools?.getAttribute('data-tool-align')).toBe('center');
    });

    test('a frame prop with no place in the host is named in a developer warning (omniGap, the kit omnibar)', async () => {
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
        await show({ layout: 'nav-side' });
        if (import.meta.env.DEV) expect(warn).toHaveBeenCalledWith('page-prop-dropped-when-hosted', 'omniGap', 'first');
        warn.mockRestore();
    });

    test('a hosted manager asks no omnibar gap, so it logs no warning (review 2 minor 3; red before: every hosted manager warned)', async () => {
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
        await show({ layout: 'nav-side', kind: 'manager' });
        expect(warn).not.toHaveBeenCalledWith('page-prop-dropped-when-hosted', 'omniGap', 'first');
        warn.mockRestore();
    });
});

describe('context in a claimed row', () => {
    test('a component in a claimed row reads the host page\'s context, not the inset wrapper\'s', async () => {
        const seen: { inset?: boolean } = {};
        const target = await show({ layout: 'column', seen });
        expect(region(target, 'tools')?.querySelector('[data-probe]')).not.toBeNull();
        expect(seen.inset).toBe(false);
    });
});

describe('no host frame above', () => {
    test('an inset page with no host page above keeps today\'s inset frame', async () => {
        const target = document.createElement('div');
        document.body.append(target);
        const fallback = mount(InsetHostFixture, { target });
        flushSync();
        const root = target.querySelector('.oc-page');
        expect(root?.classList.contains('oc-page--inset')).toBe(true);
        expect(root?.querySelector('.oc-titlebar')).toBeNull();
        expect(root?.querySelector('[data-frame-region="tools"] .oc-page__inset-end [data-act]')).not.toBeNull();
        expect(root?.querySelector('[data-frame-region="body"]')).not.toBeNull();
        unmount(fallback);
    });
});
