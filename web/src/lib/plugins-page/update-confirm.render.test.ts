/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import PluginsScreen from './PluginsScreen.svelte';
import { toCplugItem, type CplugRow, type CplugSheet } from './cplugs-adapter';
import type { ManagerAdapter } from '../manager-frame/types';
import { createI18n } from '../../../../client/js/i18n/runtime.js';
import type { Translate } from '../sessions/types';

const en = createI18n({ locale: 'en' }) as { t: Translate };
const t: Translate = (key, params) => en.t(key, params);

const CLOCK: CplugRow = {
    id: 'clock', name: 'Clock', version: '2.0.0', tier: 'catalog', author: 'acme', surfaces: {}, enabled: true, state: 'needs_approval',
    consent_required: true, permissions: { app: ['notify', 'network_hosts:api.example.com'] }, grants: { app: [] },
    needs: ['notify', 'network_hosts:api.example.com'], risks: { notify: 'low', 'network_hosts:api.example.com': 'medium' },
};
const SHEET: CplugSheet = {
    digest: 'new-digest', body_sha: 'b', grants_sha: 'g',
    permissions: [{ name: 'notify', risk: 'low', granted: false }, { name: 'network_hosts:api.example.com', risk: 'medium', granted: false }],
    update_kind: 'code_only', direction: 'update', from_version: '1.0.0', to_version: '2.0.0', dropped: { permissions: [], ui_slots: [], hosts: [], secrets: [] },
};

let mounted: Record<string, unknown> | null = null;

afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
    localStorage.clear();
});

async function settle(): Promise<void> {
    for (let i = 0; i < 4; i += 1) {
        await tick();
        await Promise.resolve();
    }
    flushSync();
}

async function openClock(sheet: CplugSheet, grant: (...args: unknown[]) => Promise<unknown>): Promise<HTMLElement> {
    const adapter: ManagerAdapter = { list: async () => [toCplugItem(CLOCK, t)], setEnabled: async () => toCplugItem(CLOCK, t) };
    const target = document.createElement('div');
    document.body.append(target);
    mounted = mount(PluginsScreen, { target, props: { embedded: true, adapter, t, loadActivity: async () => [], loadSheet: async () => sheet, grant } });
    await settle();
    target.querySelector<HTMLButtonElement>('[data-item-id="cplug:clock"] .catalog-card__open')!.click();
    await settle();
    return target;
}

describe('a plugin waiting after an update', () => {
    test('code only: the short card names both versions, says same permissions and new code, lists what it holds, and confirm grants with no ticks', async () => {
        const grant = vi.fn(async () => ({}));
        const root = await openClock(SHEET, grant);
        const card = root.querySelector<HTMLElement>('[data-cplug-update-confirm]')!;
        expect(card).not.toBeNull();
        expect(root.querySelector('[data-plugin-reason]'), 'the card replaces the reason strip').toBeNull();
        expect(card.querySelector('[data-cplug-update-title]')!.textContent).toBe(`${toCplugItem(CLOCK, t).name} updated from v1.0.0 to v2.0.0`);
        expect(card.textContent).toContain('same permissions, new code');
        expect(card.querySelector('[data-cplug-update-holds]')!.textContent).toMatch(/^holds: .+api\.example\.com/);
        expect(card.querySelector('[data-cplug-update-dropped]')).toBeNull();
        card.querySelector<HTMLButtonElement>('[data-cplug-update-run]')!.click();
        await settle();
        expect(grant).toHaveBeenCalledExactlyOnceWith('clock', [], { enable: false, seen: SHEET, slotTicks: [] });
    });

    test('not now closes the card, sends nothing, and the plugin still reads waiting with its review button', async () => {
        const grant = vi.fn(async () => ({}));
        const root = await openClock(SHEET, grant);
        root.querySelector<HTMLButtonElement>('[data-cplug-update-later]')!.click();
        await settle();
        expect(root.querySelector('[data-cplug-update-confirm]')).toBeNull();
        expect(root.querySelector('[data-plugin-reason="grant"]')).not.toBeNull();
        expect(grant).not.toHaveBeenCalled();
    });

    test('a shrink names what the new version dropped', async () => {
        const root = await openClock({ ...SHEET, dropped: { permissions: ['sessions.read'], ui_slots: [], hosts: [], secrets: ['token'] } }, vi.fn());
        const dropped = root.querySelector('[data-cplug-update-dropped]')!;
        expect(dropped.textContent).toMatch(/^no longer asks for: .+, token$/);
    });

    test('a downgrade or a same-version change says changed, never updated', async () => {
        const root = await openClock({ ...SHEET, direction: 'downgrade', from_version: '2.0.0', to_version: '1.0.0' }, vi.fn());
        expect(root.querySelector('[data-cplug-update-title]')!.textContent).toBe(`${toCplugItem(CLOCK, t).name} changed from v2.0.0 to v1.0.0`);
    });

    test('a full update (something grew) gets no card: the reason strip sends the owner to the full sheet', async () => {
        const root = await openClock({ ...SHEET, update_kind: 'full' }, vi.fn());
        expect(root.querySelector('[data-cplug-update-confirm]')).toBeNull();
        expect(root.querySelector('[data-plugin-reason="grant"]')).not.toBeNull();
    });
});
