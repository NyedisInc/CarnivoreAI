/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import type { CplugRow } from '../plugins-page/cplugs-adapter';
import { tabRegistry } from '../dynamic-tabs/registry';
import { setLocale } from '../i18n/index.svelte';
import { pluginsStore, type SlotContribution, type StoreCplugRow } from '../plugins/store.svelte';
import { setPages } from './page-views.svelte';
import { menuBadgeCount, menuBadgeTone } from './menu-badge';
import { badgeLabel } from '../drawer-tabs/badge-label';
import DrawerMenu from '../drawer-tabs/DrawerMenu.svelte';
import { rail, railOn, setupRail, settle, teardownRail } from '../sidebar-widgets/fixtures/rail-harness';
import { approvals } from '../approvals/approvals.svelte';
import type { ApprovalItem } from '../approvals/approvals-model';
import { QUESTIONS_FLYOUT } from '../sidebar-widgets/widget-ids';
import { tabFlyoutId } from '../sidebar-widgets/tab-flyouts';

setLocale('en');

const SLOT = 'menu.badge';
const storeRow = (over: Partial<StoreCplugRow> = {}): StoreCplugRow =>
    ({ id: 'flowx', name: 'Flow X', enabled: true, state: 'active', runtime_paused: false, granted_ui_slots: [SLOT], routes: [], declared_tools: [], ...over }) as StoreCplugRow;
const contribution = (count: unknown, pluginId = 'flowx'): SlotContribution => ({
    plugin_id: pluginId, install_key: `k-${pluginId}`, slot: SLOT, declared_slot: SLOT, item: { count },
});
function seed(rows: StoreCplugRow[], slots: SlotContribution[]): void {
    pluginsStore.rows = rows;
    pluginsStore.read = true;
    pluginsStore.slots = { [SLOT]: slots };
    pluginsStore.slotsRead = true;
}
const cplugRow = (): CplugRow => ({
    id: 'flowx', runtime: 'sidecar', enabled: true, state: 'active', name: 'Flow X', install_key: 'k-flowx', icon: 'activity',
    page: { menu: 'flow', main: 'flow' }, sidebar_tab: { id: 'side', title: 'Flow side' },
    views: [{ name: 'flow', surfaces: ['panel'] }],
} as unknown as CplugRow);

beforeEach(() => { pluginsStore.resetForTest(); });
afterEach(() => { pluginsStore.resetForTest(); });

describe('menuBadgeCount', () => {
    test('a published count is the plugin\'s count; 0, absent, negative, fractional and non-numbers draw nothing', () => {
        seed([storeRow()], [contribution(4)]);
        expect(menuBadgeCount('flowx')).toBe(4);
        for (const bad of [0, -2, 1.5, '3', null, undefined]) {
            seed([storeRow()], [contribution(bad)]);
            expect(menuBadgeCount('flowx'), String(bad)).toBeNull();
        }
        seed([storeRow()], []);
        expect(menuBadgeCount('flowx')).toBeNull();
    });

    test('another plugin\'s count never lands on this plugin, and an unconsented, off or paused plugin shows nothing', () => {
        seed([storeRow(), storeRow({ id: 'other' })], [contribution(9, 'other')]);
        expect(menuBadgeCount('flowx')).toBeNull();
        expect(menuBadgeCount('other')).toBe(9);
        seed([storeRow({ granted_ui_slots: [] })], [contribution(5)]);
        expect(menuBadgeCount('flowx')).toBeNull();
        seed([storeRow({ enabled: false })], [contribution(5)]);
        expect(menuBadgeCount('flowx')).toBeNull();
        seed([storeRow({ runtime_paused: true })], [contribution(5)]);
        expect(menuBadgeCount('flowx')).toBeNull();
    });
});

describe('a plugin that is not running', () => {
    test('a stopped or crashed plugin shows no count and no tone, whatever it published', () => {
        for (const state of ['stopped', 'crashed', 'needs_approval', 'disabled']) {
            seed([storeRow({ state } as Partial<StoreCplugRow>)], [contribution(5)]);
            expect(menuBadgeCount('flowx'), state).toBeNull();
            expect(menuBadgeTone('flowx'), state).toBe('default');
        }
    });
});

describe('badgeLabel', () => {
    test('shows the number up to 99 and "99+" past it', () => {
        expect(badgeLabel(1)).toBe('1');
        expect(badgeLabel(99)).toBe('99');
        expect(badgeLabel(100)).toBe('99+');
        expect(badgeLabel(120)).toBe('99+');
    });
});

describe('the menu rows', () => {
    beforeEach(async () => { await setupRail(); });
    afterEach(async () => { setPages([]); await teardownRail(); });

    test('the page row and the sidebar_tab row both carry the count; the badge follows a change, hides at 0 and reads 99+ for 120', async () => {
        seed([storeRow()], [contribution(3)]);
        setPages([cplugRow()]);
        expect(tabRegistry.get('cplug-flowx')!.badge?.()).toBe(3);
        expect(tabRegistry.get('cplug-flowx-side')!.badge?.()).toBe(3);

        const target = document.createElement('div');
        document.body.append(target);
        const handle = mount(DrawerMenu, { target });
        await settle();
        const pageRow = () => target.querySelector(`[data-rail-item="${tabFlyoutId('cplug-flowx')}"]`);
        const sideRow = () => target.querySelector(`[data-rail-item="${tabFlyoutId('cplug-flowx-side')}"]`);
        expect(pageRow()?.querySelector('.oc-nav-badge')?.textContent).toBe('3');
        expect(sideRow()?.querySelector('.oc-nav-badge')?.textContent).toBe('3');

        seed([storeRow()], [contribution(120)]);
        flushSync();
        expect(pageRow()?.querySelector('.oc-nav-badge')?.textContent).toBe('99+');

        seed([storeRow()], [contribution(0)]);
        flushSync();
        expect(pageRow()?.querySelector('.oc-nav-badge')).toBeNull();
        expect(sideRow()?.querySelector('.oc-nav-badge')).toBeNull();

        approvals.items = Array.from({ length: 120 }, (_, i) => ({ id: `a${i}`, source: 'dialog', session_id: `s${i}` }) as unknown as ApprovalItem);
        await settle();
        expect(target.querySelector(`[data-rail-item="${QUESTIONS_FLYOUT}"] .oc-nav-badge`)?.textContent).toBe('99+');
        approvals.items = [];
        await unmount(handle);
        target.remove();
    });
});

describe('the rail key tone', () => {
    beforeEach(async () => { await setupRail(); });
    afterEach(async () => { setPages([]); await teardownRail(); });

    test('the tone is the Task Manager question tone while the count is above 0 and back to normal at 0 or absent; the rail key still shows no number', async () => {
        await railOn();
        seed([storeRow()], [contribution(1)]);
        expect(menuBadgeTone('flowx')).toBe('question');
        setPages([cplugRow()]);
        await settle();
        const key = () => rail().querySelector(`[data-rail-widget="${tabFlyoutId('cplug-flowx')}"]`);
        expect(key()?.getAttribute('data-rail-attention')).toBe('question');
        expect(key()?.textContent ?? '').not.toMatch(/\d/);

        seed([storeRow()], [contribution(0)]);
        await settle();
        expect(menuBadgeTone('flowx')).toBe('default');
        expect(key()?.hasAttribute('data-rail-attention')).toBe(false);

        seed([storeRow()], []);
        await settle();
        expect(key()?.hasAttribute('data-rail-attention')).toBe(false);
    });
});
