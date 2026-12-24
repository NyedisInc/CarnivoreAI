/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { mount, tick, unmount } from 'svelte';

const client = vi.hoisted(() => ({ started: [] as string[], ended: 0 }));

vi.mock('../../../opscenter/cells/terminal-live/client', () => ({
    startLiveTerminal: (host: HTMLElement, slot: string) => {
        client.started.push(slot);
        host.appendChild(document.createElement('textarea'));
        return { client: {}, dispose: () => void (client.ended += 1) };
    },
}));

import GuidedAdd from './GuidedAdd.svelte';
import { resetGuideMemory } from './guide-flow.svelte';
import { GUIDE_POLL_MS } from './guide-model';
import { NAMED, server, state } from './test-support/guide-host';

let panel: Record<string, unknown> | null = null;

/** Let promises and effects run, under fake timers. */
async function settle(): Promise<void> {
    for (let i = 0; i < 8; i += 1) {
        await Promise.resolve();
        await tick();
    }
}

const running = (session_id: string) => state({ ...NAMED, next: 'wait_sign_in', reason: 'sign_in_running', session_id });

async function poll(): Promise<void> {
    await vi.advanceTimersByTimeAsync(GUIDE_POLL_MS);
    await settle();
}

beforeEach(() => {
    vi.useFakeTimers();
    (window as unknown as { Auth: unknown }).Auth = { isAuthenticated: () => true };
    resetGuideMemory();
    client.started.length = 0;
    client.ended = 0;
});

afterEach(() => {
    if (panel) unmount(panel as never);
    panel = null;
    document.body.innerHTML = '';
    vi.useRealTimers();
});

test('a status check leaves the terminal and its keyboard alone; another session gets its own terminal', async () => {
    const spy = server(running('ses_1'));
    const target = document.body.appendChild(document.createElement('div'));
    panel = mount(GuidedAdd, {
        target,
        props: { host: spy.host, taken: [], open: true, t: (key: string) => key, onChanged: () => undefined },
    }) as never;
    await settle();
    const input = document.querySelector<HTMLTextAreaElement>('[data-guide-terminal] textarea');
    input?.focus();
    const asked = spy.calls.length;

    for (let i = 0; i < 3; i += 1) {
        spy.now = running('ses_1');
        await poll();
    }

    expect(spy.calls.length).toBeGreaterThan(asked);
    expect(client.started).toEqual(['guide:ses_1']);
    expect(input).not.toBeNull();
    expect(document.activeElement).toBe(input);

    spy.now = running('ses_2');
    await poll();
    expect(client.started).toEqual(['guide:ses_1', 'guide:ses_2']);
    expect(client.ended).toBe(1);
});
