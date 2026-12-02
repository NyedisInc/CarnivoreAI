/** @vitest-environment jsdom */
import { flushSync, mount, tick, unmount, type ComponentProps } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import type { ThemeManifest } from '../../../opscenter/api';

const machines = vi.hoisted(() => ({ holder: { data: { machines: [{ is_self: true, paired: false }] } as { machines: { is_self: boolean; paired: boolean }[] } } }));
const stub = vi.hoisted(() => ({ getPackSkills: vi.fn() }));
const { MANIFESTS } = vi.hoisted(() => ({
    MANIFESTS: [{ id: 'rogue', name: 'Rogue', description: 'user made', author: 'someone', version: '1.0', source: 'user', cssVars: {}, xterm: {} }] as ThemeManifest[],
}));

vi.mock('../../../opscenter/api/events.svelte', () => ({ subscribe: () => () => {} }));
vi.mock('../../../opscenter/api', () => ({ themes: { status: 'ok', data: MANIFESTS, error: null, fetchedAt: 0, refresh: async () => {}, stop() {} } }));
vi.mock('../../../opscenter/api/auth.svelte', async (importActual) => {
    const { fakeServer } = await import('../../skills-page/skills-fixtures');
    return { ...(await importActual<Record<string, unknown>>()), authFetch: fakeServer().fetcher };
});
vi.mock('../../pack-machines/pack-machines-store.svelte', async (importActual) => ({ ...(await importActual<Record<string, unknown>>()), packMachines: machines.holder }));
vi.mock('../../skills-hub/pack/pack-skills-api', async (importActual) => ({ ...(await importActual<Record<string, unknown>>()), ...stub }));
vi.mock('../../plugins-page/cplugs-adapter', async (importOriginal) => ({
    ...(await importOriginal<typeof import('../../plugins-page/cplugs-adapter')>()),
    createCplugsAdapter: () => ({ list: async () => [], toggle: async () => {}, update: async () => {} }),
}));
vi.mock('../../plugins-page/catalog-plugins.svelte', async (importOriginal) => ({
    ...(await importOriginal<typeof import('../../plugins-page/catalog-plugins.svelte')>()),
    createCatalogPlugins: () => ({ items: () => [], projects: [], loadError: null, load: async () => {} }),
}));
vi.mock('../../plugins-page/plugin-health.svelte', () => ({ createPluginHealth: () => ({ report: null, loading: false, error: null, load: async () => {} }) }));
vi.mock('../../mods/mods-api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('../../mods/mods-api')>()),
    listMods: async () => ({ mods: [], groups: [], claude: { version: null, ok: true }, accounts: { status: 'ok' } }),
}));

import OneBodyHost from './fixtures/OneBodyHost.svelte';
import type { MenuSources } from './model';
import type { MenuNode } from './route';

type InstalledNode = Extract<MenuNode, { scope: 'installed' }>;

const SOURCES: MenuSources = {
    storeTotal: 0, storeNewest: 0, storeUpdates: 0, storeByKind: { skill: 0, theme: 0, mod: 0, plugin: 0, widget: 0, loadout: 0 }, storeItems: [],
    installed: { skill: [], theme: [{ key: 'rogue', title: 'Rogue', word: '' }], mod: [], plugin: [], widget: [], loadout: [] }, flagged: [], needs: [],
};
const PACK_OF_TWO = [{ is_self: true, paired: false }, { is_self: false, paired: true }];
const PACK_VIEW = { role: 'receiver', read_only: true, alpha: { id: 'a', label: 'nostromo' }, applied_gen: 1, rows: [] };

let app: Record<string, unknown> | null = null;

async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
        await new Promise((resolve) => setTimeout(resolve, 0));
        await tick();
    }
    flushSync();
}

async function show(props: ComponentProps<typeof OneBodyHost>): Promise<HTMLElement> {
    const target = document.createElement('div');
    document.body.appendChild(target);
    app = mount(OneBodyHost, { target, props });
    await settle();
    return target;
}

const warez = (node: InstalledNode): Promise<HTMLElement> => show({ host: 'warez', node, sources: SOURCES });

function oneBody(root: HTMLElement): HTMLElement | null {
    expect(root.querySelectorAll('.oc-page')).toHaveLength(1);
    expect(root.querySelectorAll('[data-frame-region="body"]')).toHaveLength(1);
    const hosted = root.querySelector('.oc-page__hosted');
    expect(hosted).not.toBeNull();
    expect(hosted!.querySelector('[data-frame-region], .oc-page__tabs, .oc-page__bar, .oc-titlebar, [role="tablist"]')).toBeNull();
    return root.querySelector<HTMLElement>('[data-frame-region="tools"]');
}

const hostTabs = (root: HTMLElement): HTMLElement | null => root.querySelector<HTMLElement>('[data-host-root] [data-frame-region="tabs"]');

afterEach(() => {
    if (app) unmount(app);
    app = null;
    machines.holder.data = { machines: [{ is_self: true, paired: false }] };
    document.body.innerHTML = '';
});

describe('warez > installed: every page is hosted, one body', () => {
    test('themes: its search rides the warez tool row', async () => {
        const tools = oneBody(await warez({ scope: 'installed', page: 'kind', kind: 'theme' }));
        expect(tools?.querySelector('input[type="search"]')).not.toBeNull();
    });

    test('plugins: its kit toolbar rides the warez tool row and wears the shared wrap variant', async () => {
        const tools = oneBody(await warez({ scope: 'installed', page: 'kind', kind: 'plugin' }));
        expect(tools?.querySelector('.oc-toolbar.oc-toolbar--wrap')).not.toBeNull();
    });

    test('mods: one body', async () => {
        oneBody(await warez({ scope: 'installed', page: 'kind', kind: 'mod' }));
    });

    test('skills, installed tab: the tab row is the warez tab row; the toolbar is the shared one-bar variant', async () => {
        const root = await warez({ scope: 'installed', page: 'kind', kind: 'skill' });
        const tools = oneBody(root);
        expect(root.querySelector('.wik__tabs')).toBeNull();
        expect([...(hostTabs(root)?.querySelectorAll('[role="tab"]') ?? [])].map((tab) => tab.getAttribute('data-tab'))).toEqual(['installed', 'stats']);
        const bar = tools?.querySelector('.oc-toolbar');
        expect(bar?.classList.contains('oc-toolbar--merged')).toBe(true);
        expect(bar?.classList.contains('oc-toolbar--wrap')).toBe(true);
        expect(bar?.querySelector('.oc-toolbar__extras > .oc-page__chips.oc-toolbar__chips')).not.toBeNull();
    });

    test('skills, stats tab: still one body, the stats tab selected in the warez tab row', async () => {
        const root = await warez({ scope: 'installed', page: 'kind', kind: 'skill', tab: 'stats' });
        oneBody(root);
        expect(hostTabs(root)?.querySelector('[role="tab"][aria-selected="true"]')?.getAttribute('data-tab')).toBe('stats');
    });

    test('skills, pack tab: the Pack skills table is hosted under the warez tab row', async () => {
        machines.holder.data = { machines: PACK_OF_TWO };
        stub.getPackSkills.mockResolvedValue(PACK_VIEW);
        const root = await warez({ scope: 'installed', page: 'kind', kind: 'skill', tab: 'pack' });
        const tools = oneBody(root);
        expect(hostTabs(root)?.querySelector('[role="tab"][aria-selected="true"]')?.getAttribute('data-tab')).toBe('pack');
        expect(tools?.querySelector('[data-pks-sync-now]')).not.toBeNull();
    });

    test('an opened skill: no tab row; its star and danger skull ride the warez tool row', async () => {
        const root = await warez({ scope: 'installed', page: 'item', kind: 'skill', key: 'progress' });
        const tools = oneBody(root);
        expect(hostTabs(root)).toBeNull();
        const skull = tools?.querySelector<HTMLElement>('[data-act="remove-open"]');
        expect(skull?.getAttribute('data-tone')).toBe('danger');
        expect(skull?.getAttribute('data-size')).toBe('icon');
        expect(tools?.querySelector('[data-act="favorite"]')).not.toBeNull();
    });
});

describe('the Pack page: the skills tab is hosted, one body', () => {
    test('its tool row rides the pack frame tool row', async () => {
        stub.getPackSkills.mockResolvedValue(PACK_VIEW);
        const tools = oneBody(await show({ host: 'pack', packTab: 'skills' }));
        expect(tools?.querySelector('[data-pks-sync-now]')).not.toBeNull();
    });
});
