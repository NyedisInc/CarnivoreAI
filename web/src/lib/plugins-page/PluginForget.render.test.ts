/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import PluginForget from './PluginForget.svelte';
import { forgetPlugin } from './plugin-pane';
import type { CplugItem } from './cplugs-adapter';
import { createI18n } from '../../../../client/js/i18n/runtime.js';
import type { Translate } from '../sessions/types';

const en = createI18n({ locale: 'en' }) as { t: Translate };
const t: Translate = (key, params) => en.t(key, params);
const plugin = { id: 'cplug:tabfixture', cplugId: 'tabfixture', name: 'tabfixture', forgettable: true } as unknown as CplugItem;

let mounted: Record<string, unknown> | null = null;
afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
});

function draw(forget: (name: string) => Promise<unknown>, onForgotten: () => void): HTMLElement {
    mounted = mount(PluginForget, { target: document.body, props: { plugin, forget, onForgotten, t } });
    flushSync();
    return document.body;
}

async function press(root: HTMLElement, selector: string): Promise<void> {
    (root.querySelector(selector) as HTMLButtonElement).click();
    for (let i = 0; i < 6; i += 1) await tick();
    flushSync();
}

describe('forget', () => {
    test('one press asks, the second sends the install name and re-reads the list', async () => {
        const forget = vi.fn(async () => ({ forgot: 'tabfixture' }));
        const done = vi.fn();
        const root = draw(forget, done);
        expect(root.querySelector('[data-forget-confirm]')).toBeNull();
        await press(root, '[data-forget-ask]');
        expect(forget).not.toHaveBeenCalled();
        await press(root, '[data-forget-go]');
        expect(forget).toHaveBeenCalledWith('tabfixture');
        expect(done).toHaveBeenCalledTimes(1);
    });

    test('cancel sends nothing, and a refusal is said without re-reading the list', async () => {
        const forget = vi.fn(async () => { throw new Error('tabfixture still has a folder'); });
        const done = vi.fn();
        const root = draw(forget, done);
        await press(root, '[data-forget-ask]');
        await press(root, '[data-forget-cancel]');
        expect(root.querySelector('[data-forget-confirm]')).toBeNull();
        await press(root, '[data-forget-ask]');
        await press(root, '[data-forget-go]');
        expect(root.querySelector('[data-forget-error]')?.textContent).toContain('still has a folder');
        expect(done).not.toHaveBeenCalled();
    });

    test('forgetPlugin posts the name to the one owner route', async () => {
        const fetcher = vi.fn(async () => ({ forgot: 'x', data_folder_removed: false }));
        await forgetPlugin('x', fetcher as never);
        expect(fetcher).toHaveBeenCalledWith('/cplug-owner/forget', { method: 'POST', body: JSON.stringify({ name: 'x' }) });
    });
});
