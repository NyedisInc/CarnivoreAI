/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { setLocale } from '../i18n/index.svelte';
import { installPopoverPolyfill } from '../popover-jsdom-polyfill';

const authFetch = vi.fn();
vi.mock('../../opscenter/api/auth.svelte', () => ({
    authFetch: (...args: unknown[]) => authFetch(...args),
    ApiError: class extends Error {},
}));
vi.mock('../notifications/sound-player', () => ({
    playSound: vi.fn(),
    playable: () => true,
}));

import TerminalSoundButton from './TerminalSoundButton.svelte';

installPopoverPolyfill();
setLocale('en');

let mounted: Record<string, unknown> | null = null;
afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
    authFetch.mockReset();
});

async function settle(): Promise<void> {
    for (let i = 0; i < 6; i += 1) {
        await tick();
        await Promise.resolve();
    }
    flushSync();
}

describe('TerminalSoundButton error feedback', () => {
    test('failed GET renders an inline error and retry button instead of a blank popover', async () => {
        authFetch.mockRejectedValueOnce(new Error('server offline'));
        const anchor = document.createElement('button');
        document.body.append(anchor);
        mounted = mount(TerminalSoundButton, { target: document.body, props: { sessionName: 'ses-1' } });
        (mounted as { toggleAt: (el: HTMLElement) => void }).toggleAt(anchor);
        await settle();

        const alert = document.querySelector('[data-tsnd-error]');
        expect(alert?.textContent).toContain('server offline');
        expect(document.querySelector('.tsnd__retry button')).not.toBeNull();
    });

    test('failed PUT reverts the select value and displays an inline error', async () => {
        authFetch
            .mockResolvedValueOnce({
                sounds: ['ping', 'chime'],
                types: { 'agent.done': { override: 'ping', global: 'chime' } },
            })
            .mockRejectedValueOnce(new Error('disk full'));
        const anchor = document.createElement('button');
        document.body.append(anchor);
        mounted = mount(TerminalSoundButton, { target: document.body, props: { sessionName: 'ses-1' } });
        (mounted as { toggleAt: (el: HTMLElement) => void }).toggleAt(anchor);
        await settle();

        const select = document.querySelector<HTMLSelectElement>('[data-tsnd-type="agent.done"] select');
        expect(select).not.toBeNull();
        expect(select!.value).toBe('ping');

        select!.value = 'chime';
        select!.dispatchEvent(new Event('change', { bubbles: true }));
        await settle();

        expect(select!.value).toBe('ping');
        const alert = document.querySelector('[data-tsnd-error]');
        expect(alert?.textContent).toContain('disk full');
    });
});
