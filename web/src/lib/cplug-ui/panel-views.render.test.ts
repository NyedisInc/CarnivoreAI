/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import type { CplugRow } from '../plugins-page/cplugs-adapter';

vi.mock('./api', async (original) => {
    const actual = await original<typeof import('./api')>();
    return {
        ...actual,
        fetchViewTicket: vi.fn(async () => ({ path: '/cplugs/hello/view/game/t/index.html' })),
        fetchSurface: vi.fn(async () => ({
            surface: 'widget',
            stale: false,
            document: { schema: 1, root: { type: 'text', value: 'Hello declarative widget' } },
        })),
        callViewRoute: vi.fn(),
        callViewTool: vi.fn(),
        runAction: vi.fn(async () => {}),
    };
});

import PanelCell from '../../opscenter/cells/plugin-view/Cell.svelte';
import DeclarativeWidgetCell from './DeclarativeWidgetCell.svelte';
import { fitsOf, landingFit, livePanelManifests, panelEntries, panels, setPanels, type PanelRow } from './panel-views.svelte';
import { overlayEntries } from './overlay-views.svelte';
import { toCplugItem } from '../plugins-page/cplugs-adapter';
import { CORE_MANIFESTS, allPluginManifests, manifestById } from '../../opscenter/widgets/core-manifests';
import { pluginDeclarationFor } from '../../opscenter/widgets/fit-declarations';
import { fitsFor } from '../../opscenter/widgets/fits';
import { entryFor } from '../../opscenter/cells/registry';
import { pluginKindMeta, panels as panelProvider } from '../../opscenter/engine/plugin-kinds';
import { registerPluginKind } from '../../opscenter/engine/plugin-kinds';
import { drawerGroups, groupRows } from '../../opscenter/layout-editor/drawer-groups';
import { widgetInfo } from '../../opscenter/widgets/info/widget-info';
import { t } from '../i18n/index.svelte';
import type { CellMeta, SlotId } from '../../opscenter/engine/types';

const row = (over: Partial<CplugRow>): CplugRow => ({
    id: 'hello', runtime: 'sidecar', enabled: true, state: 'active', name: '<img src=x onerror=alert(1)>', install_key: 'k1', unverified: true,
    views: [{ name: 'game', surfaces: ['panel', 'overlay'] }], ...over,
} as unknown as CplugRow);

let cell: ReturnType<typeof mount> | null = null;
afterEach(() => { if (cell) unmount(cell); cell = null; document.body.innerHTML = ''; setPanels([]); });

describe('panel view sizes (#2184)', () => {
    test('a view registers the fits it declares, the default when it declares none, and lands at large else its smallest size', () => {
        setPanels([row({ views: [{ name: 'game', surfaces: ['panel'] }, { name: 'tiny', surfaces: ['panel'], fits: { sizes: ['wide', 'small', 'tall'], min: { w: 1, h: 1 }, anySize: true } }] })]);
        const dflt = fitsFor('hello.game' as never, pluginKindMeta('hello.game') as CellMeta);
        expect([dflt.sizes, dflt.anySize, dflt.min]).toEqual([['medium', 'large', 'full'], true, { w: 3, h: 3 }]);
        const tiny = fitsFor('hello.tiny' as never, pluginKindMeta('hello.tiny') as CellMeta);
        expect([tiny.sizes, tiny.anySize, tiny.min]).toEqual([['tall'], true, { w: 1, h: 1 }]);
        expect(panelProvider().fit('hello.game')).toEqual({ w: 6, h: 5 });
        expect(panelProvider().fit('hello.tiny')).toEqual({ w: 2, h: 4 });
        expect(landingFit(fitsOf({ sizes: ['medium', 'large'] }))).toEqual({ w: 6, h: 5 });
    });

    test('small and wide are dropped from a panel view (64 px under the 31 px strip holds no frame); a view left with no size still loads at the default (#2802, S6)', () => {
        expect(fitsOf({ sizes: ['wide', 'small', 'medium'] }).sizes).toEqual(['medium']);
        const onlySmall = fitsOf({ sizes: ['small'], min: { w: 1, h: 1 }, anySize: true });
        expect([onlySmall.sizes, onlySmall.min]).toEqual([['medium', 'large', 'full'], { w: 3, h: 3 }]);
        setPanels([row({ views: [{ name: 'dot', surfaces: ['panel'], fits: { sizes: ['small', 'wide'], anySize: false } }] })]);
        expect(panels.list.map((e) => e.kind)).toEqual(['hello.dot']);
        expect(fitsFor('hello.dot' as never, pluginKindMeta('hello.dot') as CellMeta).sizes).toEqual(['medium', 'large', 'full']);
        expect(panelProvider().fit('hello.dot')).toEqual({ w: 6, h: 5 });
    });

    test('a fits that is not clean falls back and a floor is clamped, never trusted raw', () => {
        expect(fitsOf({ sizes: ['huge'] }).sizes).toEqual(['medium', 'large', 'full']);
        expect(fitsOf({ sizes: [] }).anySize).toBe(true);
        expect(fitsOf({ sizes: ['medium'], min: { w: 9, h: 1.5 } }).min).toEqual({ w: 4, h: 4 });
    });
});

describe('panel views as widgets', () => {
    test('a panel view is a widget that mounts ViewFrame; off yields nothing and unmounts the frame', async () => {
        expect(panelEntries([row({ enabled: false }), row({ views: [{ name: 'game', surfaces: ['overlay'] }] }), row({ state: 'stopped' })])).toEqual([]);
        setPanels([row({})]);
        expect(Object.keys(livePanelManifests())).toEqual(['hello.game']);
        cell = mount(PanelCell, { target: document.body, props: { instance: 'hello.game:panel-k1' } as never });
        await tick(); await tick();
        const frame = document.querySelector<HTMLIFrameElement>('iframe[data-cplug-view="game"]');
        expect(frame?.getAttribute('sandbox')).toBe('allow-scripts');
        expect(document.querySelector('[data-cplug-name]')).toBeNull();
        expect(document.querySelector('[data-cplug-mark]')?.textContent).toBe('unverified');
        expect(document.querySelector('[data-cplug-box] img')).toBeNull();
        setPanels([row({ enabled: false })]);
        flushSync();
        expect(Object.keys(livePanelManifests())).toEqual([]);
        expect(document.querySelector('iframe')).toBeNull();
        expect(document.querySelector('[data-panel-cell] [role="status"]')).not.toBeNull();
    });

    test('a slot placed for one install shows the off note for another install of the same name and view (L1)', async () => {
        setPanels([row({ install_key: 'other-install' })]);
        cell = mount(PanelCell, { target: document.body, props: { instance: 'hello.game:panel-k1' } as never });
        await tick(); await tick();
        expect(document.querySelector('iframe')).toBeNull();
        expect(document.querySelector('[data-panel-cell] [role="status"]')).not.toBeNull();
    });

    test('a kind a compiled widget owns, a core id and a folded duplicate name are skipped (L3, L4)', () => {
        registerPluginKind('huddle.chat' as never, { id: 'huddle.chat:x' as SlotId } as CellMeta);
        const views = [{ name: 'my_view', surfaces: ['panel'] }, { name: 'my-view', surfaces: ['panel'] }];
        const kinds = panelEntries([
            row({ id: 'huddle', views: [{ name: 'chat', surfaces: ['panel'] }] }),
            row({ id: 'core', views: [{ name: 'game', surfaces: ['panel'] }] }),
            row({ id: 'dup', views }),
        ]).map((entry) => entry.kind);
        expect(kinds).toEqual(['dup.my-view']);
    });

    test('a placed panel row reads placed in the drawer even though it is a family (L2)', () => {
        setPanels([row({})]);
        const input = (onSurface: SlotId[]) => ({ onSurface, disabled: () => false, t: (key: string) => key }) as never;
        const find = (onSurface: SlotId[]) => groupRows(input(onSurface)).find((r) => r.widgetId === 'hello.game');
        expect(find([])?.state).toBe('addable');
        expect(find(['hello.game:panel-k1' as SlotId])?.state).toBe('placed');
    });
});

describe('panel views in the widget drawer (#2379 follow-up)', () => {
    const info = () => widgetInfo(livePanelManifests()['hello.game']!);

    test('the about text is the plugin\'s own description, else the plain plugin-view line, never a raw key', () => {
        setPanels([row({ description: 'pop the pills' })]);
        expect(t(info().about.key)).toBe('pop the pills');
        expect(info().data.key).toBe('widgets.info.data.plugin_view');
        expect(t(info().data.key)).not.toBe(info().data.key);
        setPanels([row({})]);
        expect(info().about.key).toBe('widgets.info.about.plugin_view');
        expect(t(info().about.key)).not.toBe('widgets.info.about.plugin_view');
        expect(widgetInfo(CORE_MANIFESTS['core.notes']!).about.key).toBe('widgets.info.about.notes');
    });

    test('a panel kind is listed under the plugins heading as a plugin view, a built-in keeps its group', () => {
        setPanels([row({})]);
        const groups = drawerGroups({ onSurface: [], disabled: () => false, query: '', t: (key: string) => key }).groups;
        const where = (id: string) => groups.find((g) => g.rows.some((r) => r.widgetId === id));
        expect(where('hello.game')?.category).toBe('plugins');
        expect(groups.find((g) => g.category === 'plugins')?.rows[0]?.type).toBe('plugin');
        expect(where('core.notes')?.category).toBe(CORE_MANIFESTS['core.notes']!.category);
    });
});

describe('live unregistration and Tier 0 declarative [ui.widget] (M3.2)', () => {
    test('disabling or removing a panel prunes all 7 registries and updates isPanel', () => {
        setPanels([row({})]);
        expect(panelProvider().isPanel('hello.game')).toBe(true);
        expect(panelProvider().info('hello.game')).toBeDefined();
        expect(pluginKindMeta('hello.game')).toBeDefined();
        expect(pluginDeclarationFor('hello.game')).toBeDefined();
        expect(manifestById('hello.game')).toBeDefined();
        expect(allPluginManifests()['hello.game']).toBeDefined();
        expect(entryFor('hello.game:panel-k1' as SlotId)?.component).toBe(PanelCell);

        setPanels([row({ enabled: false })]);
        expect(panelProvider().isPanel('hello.game')).toBe(false);
        expect(panelProvider().info('hello.game')).toBeUndefined();
        expect(livePanelManifests()['hello.game']).toBeUndefined();
        expect(pluginKindMeta('hello.game')).toBeUndefined();
        expect(pluginDeclarationFor('hello.game')).toBeUndefined();
        expect(manifestById('hello.game')).toBeUndefined();
        expect(allPluginManifests()['hello.game']).toBeUndefined();
        expect(entryFor('hello.game:panel-k1' as SlotId)).toBeUndefined();
    });

    test('declarative [ui.widget] registers as a live widget, renders via CplugSurface surface="widget", and unregisters cleanly when disabled', async () => {
        const declRow: PanelRow = {
            id: 'zero',
            runtime: 'sidecar',
            enabled: true,
            state: 'active',
            name: 'Zero Widget',
            install_key: 'kzero',
            unverified: true,
            declarative_widget: {
                id: 'clock',
                title: 'Zero Clock',
                sizes: ['medium', 'large'],
            },
        } as unknown as PanelRow;

        expect(panelEntries([{ ...declRow, enabled: false }])).toEqual([]);
        setPanels([declRow]);
        expect(Object.keys(livePanelManifests())).toEqual(['zero.clock']);
        expect(allPluginManifests()['zero.clock']).toBeDefined();
        expect(panelProvider().isPanel('zero.clock')).toBe(true);
        expect(entryFor('zero.clock:panel-kzero' as SlotId)?.component).toBe(DeclarativeWidgetCell);

        cell = mount(DeclarativeWidgetCell, { target: document.body, props: { instance: 'zero.clock:panel-kzero' } as never });
        await tick(); await tick();
        await vi.waitFor(() => expect(document.body.textContent).toContain('Hello declarative widget'));

        setPanels([{ ...declRow, enabled: false }]);
        flushSync();
        expect(Object.keys(livePanelManifests())).toEqual([]);
        expect(allPluginManifests()['zero.clock']).toBeUndefined();
        expect(panelProvider().isPanel('zero.clock')).toBe(false);
        expect(entryFor('zero.clock:panel-kzero' as SlotId)).toBeUndefined();
        expect(document.body.textContent).not.toContain('Hello declarative widget');
        expect(document.querySelector('[data-widget-note="none"]')).not.toBeNull();
    });

    test('compiled built-in plugins with declared views are admitted by panelEntries, overlayEntries, and toCplugItem (21b)', () => {
        const compiledWithView = row({
            id: 'builtdash',
            runtime: 'compiled',
            tier: 'builtin',
            name: undefined,
            name_key: 'cplug.taskmanager.name',
            description_key: 'cplug.taskmanager.description',
            install_key: null,
            unverified: false,
            views: [{ name: 'dash', surfaces: ['panel', 'overlay'] }],
        });
        const compiledWithoutView = row({
            id: 'plainbuilt',
            runtime: 'compiled',
            tier: 'builtin',
            views: null,
        });

        const item = toCplugItem(compiledWithView, t);
        expect(item.views).toEqual([{ name: 'dash', surfaces: ['panel', 'overlay'] }]);
        expect(toCplugItem(compiledWithoutView, t).views).toBeUndefined();

        const panelsOut = panelEntries([compiledWithView, compiledWithoutView]);
        expect(panelsOut.map((e) => e.kind)).toEqual(['builtdash.dash']);
        expect(panelsOut[0]?.view).toBe('dash');

        const overlaysOut = overlayEntries([compiledWithView, compiledWithoutView]);
        expect(overlaysOut.map((e) => `${e.plugin.cplugId}.${e.view}`)).toEqual(['builtdash.dash']);
    });
});
