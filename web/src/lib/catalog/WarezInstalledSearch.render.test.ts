/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, tick } from 'svelte';

vi.mock('../../opscenter/api/events.svelte', () => ({ subscribe: () => () => {} }));

import { createI18n } from '../../../../client/js/i18n/runtime.js';
import { ensurePanel, unmountPanel } from '../mount';
import type { CatalogHost } from './catalog';
import { viewport } from '../../opscenter/engine/viewport.svelte';
import { closeCatalogScreen, openCatalogScreen, wireCatalogDeepLink } from './screen-host';
import type { CatalogItem } from './types';
import { WAREZ_SCREEN_CONTAINER, closeWarezScreen } from './warez-host';
import WarezScreen from './WarezScreen.svelte';

const i18n = createI18n({ locale: 'en' }) as { t(key: string, params?: Record<string, unknown> | null): string };
const t = (key: string, params?: Record<string, unknown> | null): string => i18n.t(key, params);

const ITEMS: CatalogItem[] = [{ id: 'alex/deploy', name: 'deploy', publisher: 'alex', latest: '1.0', kind: 'skill', card: { title: 'Deploy Runner', brief: 'ships a build' } }];

function host(): CatalogHost {
    const refuse = (): Promise<never> => Promise.reject(new Error('the test never calls this'));
    const fake = {
        listItems: () => Promise.resolve({ index: { as_of: '2026-10-03T03:41:56+00:00' }, items: ITEMS, untrusted: [] }),
        refreshIndex: refuse,
        listInstalled: () => Promise.resolve({ items: [] }),
        item: refuse,
        runningSessions: () => [],
        listProjects: () => Promise.resolve([]),
        currentProjectPath: () => Promise.resolve(null),
        catalogSession: () => Promise.resolve({ signed_in: false, login: null, provider: null }),
    };
    return fake as unknown as CatalogHost;
}

async function settle(ms = 30): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve, ms));
    await tick();
    flushSync();
    await new Promise((resolve) => setTimeout(resolve, 0));
    flushSync();
}

let warez: HTMLElement;
let stopWiring: () => void = () => {};

async function go(hash: string): Promise<void> {
    window.location.hash = hash;
    window.dispatchEvent(new Event('hashchange'));
    await settle(60);
}

const boxes = (): HTMLInputElement[] => [...warez.querySelectorAll<HTMLInputElement>('input[type="search"]')];

beforeEach(async () => {
    (window as unknown as { CloudeWeb: Record<string, unknown> }).CloudeWeb = { closeWarezScreen, closeCatalogScreen };
    localStorage.clear();
    window.location.hash = '';
    warez = document.createElement('div');
    warez.id = WAREZ_SCREEN_CONTAINER;
    document.body.append(warez);
    ensurePanel(WAREZ_SCREEN_CONTAINER, WarezScreen as never, { host: host(), t } as never);
    stopWiring = wireCatalogDeepLink();
    openCatalogScreen();
    await settle();
});

afterEach(() => {
    stopWiring();
    stopWiring = () => {};
    closeWarezScreen();
    closeCatalogScreen();
    unmountPanel(WAREZ_SCREEN_CONTAINER);
    document.body.innerHTML = '';
    window.location.hash = '';
    viewport.narrow = false;
});

describe('warez installed tabs show one search box', () => {
    test.each([
        ['themes', 'theme'],
        ['plugins', 'plugin'],
        ['skills', 'skill'],
        ['widgets', 'widget'],
    ])('installed > %s: only the page\'s own search, none in the title strip', async (address, kind) => {
        await go(`#warez/installed/${address}`);
        expect(warez.querySelector(`[data-installed-screen="${kind}"]`)).not.toBeNull();
        expect(boxes()).toHaveLength(1);
        expect(boxes().at(0)?.closest('[data-frame-region="tools"][data-hosted]')).not.toBeNull();
        expect(warez.querySelector('[data-frame-region="header"] input[type="search"]')).toBeNull();
    });

    test('installed > mods has no search of its own, so the warez header search stays', async () => {
        await go('#warez/installed/mods');
        expect(warez.querySelector('[data-installed-screen="mod"]')).not.toBeNull();
        expect(boxes()).toHaveLength(1);
        expect(boxes().at(0)?.closest('[data-frame-region="header"]')).not.toBeNull();
    });

    test('a store tab keeps the warez header search', async () => {
        await go('#warez/store/skills');
        expect(warez.querySelector('[data-installed-screen]')).toBeNull();
        expect(boxes()).toHaveLength(1);
        expect(boxes().at(0)?.closest('[data-frame-region="header"]')).not.toBeNull();
    });
});

describe('warez on a phone', () => {
    test('a node page\'s back key sits in the title strip, above the handed tool row, and steps back to the menu', async () => {
        viewport.narrow = true;
        await go('#warez/installed/themes');
        const back = warez.querySelector<HTMLElement>('[data-frame-region="header"] [data-page-back]');
        const tools = warez.querySelector('[data-frame-region="tools"][data-hosted]');
        expect(back).not.toBeNull();
        expect(tools).not.toBeNull();
        for (const one of warez.querySelectorAll('[data-page-back], [data-back]')) {
            expect(one.compareDocumentPosition(tools!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        }
        back!.click();
        await settle();
        expect(warez.querySelector('.screen__menu')).not.toBeNull();
    });
});

describe('the "/" key', () => {
    test.each(['themes', 'plugins', 'skills', 'widgets'])('focuses the hosted page\'s own search on installed %s', async (kind) => {
        await go(`#warez/installed/${kind}`);
        if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
        await settle();
        expect(boxes()).toHaveLength(1);
        expect(document.activeElement).toBe(boxes().at(0));
        expect(document.activeElement?.closest('[data-frame-region="tools"][data-hosted]')).not.toBeNull();
    });
});

describe('walking the installed tabs', () => {
    const region = (name: string): Element | null => warez.querySelector(`[data-frame-region="${name}"]`);

    test('each hop shows only the current page\'s rows, and the store tab gets none of them back', async () => {
        await go('#warez/installed/skills');
        expect(region('tabs')?.querySelector('[role="tab"][data-tab="installed"]')).not.toBeNull();
        for (const [address, kind] of [['themes', 'theme'], ['plugins', 'plugin'], ['widgets', 'widget']]) {
            await go(`#warez/installed/${address}`);
            expect(warez.querySelector(`[data-installed-screen="${kind}"]`)).not.toBeNull();
            expect(warez.querySelectorAll('[data-frame-region="tools"][data-hosted]')).toHaveLength(1);
            expect(region('tabs')?.querySelector('[role="tab"][data-tab="installed"]') ?? null).toBeNull();
        }
        warez.querySelector<HTMLElement>('[data-card-open]')?.click();
        await settle();
        expect(region('detail')?.querySelector('[data-widget-pane]')).not.toBeNull();
        await go('#warez/store/skills');
        expect(warez.querySelector('[data-installed-screen]')).toBeNull();
        expect(warez.querySelector('[data-frame-region="tools"][data-hosted]')).toBeNull();
        expect(region('detail')).toBeNull();
        expect(region('tabs')?.querySelector('[role="tab"][data-tab="installed"]') ?? null).toBeNull();
    });
});
