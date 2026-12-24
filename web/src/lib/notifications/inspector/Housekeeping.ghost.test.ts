/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import Housekeeping from './Housekeeping.svelte';
import { setLocale, t } from '../../i18n/index.svelte';
import { ghostMode } from '../ghost-mode.svelte';

setLocale('en');

const mounted: Array<Record<string, unknown>> = [];
const writeMany = vi.fn();
let stored: Record<string, unknown> = {};

beforeEach(() => {
    stored = {};
    writeMany.mockReset().mockResolvedValue({ status: 'committed' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 200 })));
    (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge = { read: (f: string) => stored[f], writeMany, follow: () => () => {} };
});

afterEach(async () => {
    for (const m of mounted.splice(0)) await unmount(m);
    delete (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge;
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
});

function render(): void {
    mounted.push(mount(Housekeeping, { target: document.body, props: { advanced: false, onAdvanced: () => {}, t } }));
    flushSync();
}

const options = (): HTMLElement[] => Array.from(document.body.querySelectorAll<HTMLElement>('[data-ghost-mode]'));

describe('the ghost mode control', () => {
    test('renders three options, off, quiet helpers only and all, with the default all picked', () => {
        render();
        expect(options().map((o) => o.getAttribute('data-ghost-mode'))).toEqual(['off', 'helpers', 'all']);
        expect(options().map((o) => o.textContent?.trim())).toEqual(['off', 'quiet helpers only', 'all']);
        expect(options().map((o) => o.getAttribute('aria-checked'))).toEqual(['false', 'false', 'true']);
    });

    test('shows the stored choice', () => {
        stored = { mute_agent_spawned_sessions: false, quiet_agent_helpers_only: true };
        render();
        expect(ghostMode.mode).toBe('helpers');
        expect(options().map((o) => o.getAttribute('aria-checked'))).toEqual(['false', 'true', 'false']);
    });

    test('choosing quiet helpers only writes both fields in one write', async () => {
        render();
        options()[1]!.click();
        await Promise.resolve();
        expect(writeMany).toHaveBeenCalledTimes(1);
        expect(writeMany.mock.calls[0]![0].map((e: { field: string; value: unknown }) => [e.field, e.value])).toEqual([
            ['mute_agent_spawned_sessions', false],
            ['quiet_agent_helpers_only', true],
        ]);
    });

    test('the hint says sessions already silent stay silent', () => {
        render();
        expect(document.body.textContent).toContain('sessions already silent stay silent after you switch');
    });
});
