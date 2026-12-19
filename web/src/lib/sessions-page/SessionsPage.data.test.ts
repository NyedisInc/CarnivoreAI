/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const fetched = vi.hoisted(() => [] as string[]);
vi.mock('../../opscenter/api/auth.svelte', async (original) => ({
    ...(await original<object>()),
    authFetch: vi.fn(async (path: string) => {
        fetched.push(path);
        return {
            generated_at: 'x', save_available: true, save_reason: null,
            summary: { sessions: 1, projects: 1, live: 1, asleep: 0, closed: 0, offloaded: 0, disk_bytes: 5, offloaded_bytes: 0, vault_bytes: 7000000, backup_behind: 0 },
            projects: [{ project_id: 1, name: 'alpha', sessions: [{ session_uuid: 'c1', title: 'claude one', state: 'live', archived: false, created_at: null, last_active_at: null, idle_days: 0.5, bytes_on_disk: 5, backup: 'covered',
                offload_state: null, offloaded_at: null, hold_until: null, offloaded_bytes: null, conversations: [], creator: 'owner' }] }],
        };
    }),
}));

import SessionsPage from './SessionsPage.svelte';
import type { HistoryApi, HistoryPage } from '../projects-shared/history-api';
import { group, session } from '../projects-shared/test-fixtures';
import { setLocale } from '../i18n/index.svelte';
import { installPopoverPolyfill } from '../popover-jsdom-polyfill';

installPopoverPolyfill();
setLocale('en');

const PAGE: HistoryPage = {
    state: 'ok', total: 1, offset: 0, limit: 100, next_offset: null, facets: { agents: [], states: {} },
    groups: [group({ name: 'alpha', key: '1', session_total: 1, counts: { running: 1 }, sessions: [session({ session_uuid: 'c1', title: 'claude one', label: 'claude one', state: 'running', agent_family: 'claude', live_session_id: 'ses_1' })] })],
};
const api = (): HistoryApi => ({ list: vi.fn(() => Promise.resolve(PAGE)) }) as unknown as HistoryApi;
const readers = { records: () => Promise.resolve([]), counts: () => Promise.resolve({}) };

let handle: ReturnType<typeof mount> | null = null;
afterEach(() => {
    if (handle) void unmount(handle);
    handle = null;
    document.body.innerHTML = '';
    fetched.length = 0;
    localStorage.clear();
});

describe('the data view on the Sessions page', () => {
    test('nothing reads the data until the data view is picked; then the table and the totals draw; the list brings back its own summary', async () => {
        handle = mount(SessionsPage, { target: document.body, props: { api: api(), readers, embedded: true, now: () => Date.UTC(2026, 11, 3) } });
        flushSync();
        await vi.waitFor(() => expect(document.querySelector('.sp-count')).not.toBeNull());
        expect(fetched.filter((p) => p === '/sessions/data')).toEqual([]);
        expect(document.querySelector('[data-sum="running"]')).not.toBeNull();

        document.querySelector<HTMLButtonElement>('[data-view="data"]')!.click();
        flushSync();
        await vi.waitFor(() => expect(document.querySelector('[data-row="c1"]')).not.toBeNull());
        expect(fetched.filter((p) => p === '/sessions/data')).toHaveLength(1);
        expect(document.querySelector('[data-row="c1"]')).not.toBeNull();
        expect(document.querySelector('[data-sum="vault"]')?.textContent).toBe('7.0 MB');
        expect(document.querySelector('[data-sum="running"]')).toBeNull();
        expect(document.querySelector('.sp-count')?.textContent).toBe('1 of 1');

        document.querySelector<HTMLButtonElement>('[data-view="list"]')!.click();
        flushSync();
        expect(document.querySelector('[data-sum="running"]')).not.toBeNull();
        expect(document.querySelector('[data-sum="vault"]')).toBeNull();
    });

    test('#3478: on a wide screen the data totals sit in the tool row on their own line, never in the title strip beside the find box', async () => {
        handle = mount(SessionsPage, { target: document.body, props: { api: api(), readers, embedded: true, now: () => Date.UTC(2026, 11, 3) } });
        flushSync();
        await vi.waitFor(() => expect(document.querySelector('.sp-count')).not.toBeNull());
        document.querySelector<HTMLButtonElement>('[data-view="data"]')!.click();
        flushSync();
        await vi.waitFor(() => expect(document.querySelector('[data-sum="vault"]')).not.toBeNull());
        expect(document.querySelector('.oc-titlebar .sp-sum')).toBeNull();
        expect(document.querySelector('.oc-page__bar .sp-sum')).not.toBeNull();
    });
});
