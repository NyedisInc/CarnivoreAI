/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

vi.mock('./places-writes', () => ({ addToPlace: vi.fn(), removeFromPlace: vi.fn(), moveInPlace: vi.fn(), resetBars: vi.fn(async () => {}) }));

import WidgetsScreen from './WidgetsScreen.svelte';
import WidgetsHostFixture from './fixtures/WidgetsHostFixture.svelte';
import { CORE_MANIFESTS } from '../../opscenter/widgets/core-manifests';
import { createWidgetsAdapter } from './widgets-adapter';
import { memoryFetcher } from '../item-settings/memory-fetcher';
import { createItemSettingsController } from '../item-settings/item-settings-controller.svelte';
import { t } from '../i18n/index.svelte';
import { resetView } from './places-view.svelte';
import { stubResizeObserver } from './settings/mock-test-support';

stubResizeObserver();
const proto = HTMLElement.prototype as unknown as Record<string, unknown>;
proto['showPopover'] ??= function () {};
proto['hidePopover'] ??= function () {};

let mounted: Record<string, unknown> | null = null;

afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
    resetView();
});

async function settle(): Promise<void> {
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
    await tick();
    flushSync();
}

/* the widgets page */
async function show(where: 'warez' | 'alone'): Promise<HTMLElement> {
    const fetcher = memoryFetcher(Object.fromEntries(Object.values(CORE_MANIFESTS).map((m) => [m.id, m.settings ?? null])));
    const props = {
        t,
        adapter: createWidgetsAdapter(t, CORE_MANIFESTS, fetcher, async () => {}, () => {}),
        settingsFor: (id: string) => createItemSettingsController('widget', id, t, fetcher, async () => {}),
    };
    const target = document.createElement('div');
    document.body.append(target);
    mounted = where === 'warez' ? mount(WidgetsHostFixture, { target, props }) : mount(WidgetsScreen, { target, props: { ...props, embedded: true, previews: false } });
    await settle();
    return target;
}

const hostRoot = (target: HTMLElement): HTMLElement => target.querySelector<HTMLElement>('[data-host-root]')!;

describe('warez installed widgets is one body', () => {
    test('one root, one body, one side (the host\'s own), nothing framed inside the hosted wrapper', async () => {
        const target = await show('warez');
        expect(target.querySelectorAll('.oc-page')).toHaveLength(1);
        expect(target.querySelectorAll('[data-frame-region="body"]')).toHaveLength(1);
        const sides = target.querySelectorAll('[data-frame-region="side"]');
        expect(sides).toHaveLength(1);
        expect(sides.item(0).querySelector('[data-host-side]')).not.toBeNull();
        expect(target.querySelector('.wp-rail')).toBeNull();
        const hosted = target.querySelector<HTMLElement>('.oc-page__hosted.wp-screen');
        expect(hosted).not.toBeNull();
        expect(hosted!.querySelector('[data-frame-region]')).toBeNull();
    });

    test('the lens groups are a facet in the host tool row, and a pick filters the cards', async () => {
        const target = await show('warez');
        const tools = hostRoot(target).querySelector<HTMLElement>('[data-frame-region="tools"][data-hosted]');
        expect(tools).not.toBeNull();
        const group = tools!.querySelector<HTMLSelectElement>('select[data-facet="group"]');
        expect(group).not.toBeNull();
        const picked = [...group!.options].find((option) => option.value !== 'all');
        expect(picked, 'a widget group to pick').toBeTruthy();
        const before = target.querySelectorAll('li.wp-card').length;
        group!.value = picked!.value;
        group!.dispatchEvent(new Event('change', { bubbles: true }));
        await settle();
        const after = target.querySelectorAll('li.wp-card').length;
        expect(after).toBeGreaterThan(0);
        expect(after).toBeLessThan(before);
    });

    test('the STATE lens is a facet in the host tool row, and a pick keeps only the widgets in that state', async () => {
        const target = await show('warez');
        const st = hostRoot(target).querySelector<HTMLSelectElement>('[data-frame-region="tools"][data-hosted] select[data-facet="st"]');
        expect(st).not.toBeNull();
        expect([...st!.options].map((option) => option.value)).toEqual(['all', 'placed', 'off', 'options']);
        const before = target.querySelectorAll('li.wp-card').length;
        st!.value = 'options';
        st!.dispatchEvent(new Event('change', { bubbles: true }));
        await settle();
        const after = target.querySelectorAll('li.wp-card').length;
        expect(after).toBeGreaterThan(0);
        expect(after).toBeLessThan(before);
        st!.value = 'off';
        st!.dispatchEvent(new Event('change', { bubbles: true }));
        await settle();
        expect([...target.querySelectorAll('li.wp-card')].every((card) => card.hasAttribute('data-off'))).toBe(true);
    });

    test('the find and the facets are the shared pieces, styled wherever the host draws them', async () => {
        const target = await show('warez');
        const tools = hostRoot(target).querySelector<HTMLElement>('[data-frame-region="tools"][data-hosted]')!;
        expect(tools.querySelector('.oc-search-clearable input[type="search"]')).not.toBeNull();
        expect(tools.querySelectorAll('.oc-facet:not(.oc-facet--framed)')).toHaveLength(0);
        expect(tools.querySelectorAll('.oc-facet--framed').length).toBeGreaterThan(1);
        expect(tools.closest('.wp-screen')).toBeNull();
    });

    test('an opened widget shows in the host\'s one detail region, and its close key closes it', async () => {
        const target = await show('warez');
        target.querySelector<HTMLElement>('[data-card-open]')!.click();
        await settle();
        const details = target.querySelectorAll<HTMLElement>('[data-frame-region="detail"]');
        expect(details).toHaveLength(1);
        expect(details.item(0).parentElement?.parentElement).toBe(hostRoot(target));
        expect(details.item(0).querySelector('[data-widget-pane]')).not.toBeNull();
        details.item(0).querySelector<HTMLButtonElement>('.oc-page__detail-head button')!.click();
        await settle();
        expect(target.querySelector('[data-frame-region="detail"]')).toBeNull();
    });

    test('exactly one search box, the widgets page\'s own, in the host tool row', async () => {
        const target = await show('warez');
        const boxes = target.querySelectorAll<HTMLInputElement>('input[type="search"]');
        expect(boxes).toHaveLength(1);
        expect(boxes.item(0).closest('[data-frame-region="tools"][data-hosted]')).not.toBeNull();
    });
});

test('the standalone widgets page keeps its lens rail in its own side region', async () => {
    const target = await show('alone');
    const side = target.querySelector<HTMLElement>('[data-frame-region="side"]');
    expect(side).not.toBeNull();
    expect(side!.querySelector('.wp-rail')).not.toBeNull();
    expect(target.querySelector('select[data-facet="group"]')).toBeNull();
});
