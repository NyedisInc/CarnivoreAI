/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const pushed = vi.hoisted(() => ({ topics: [] as string[][], refresh: [] as Array<() => void>, intervals: [] as number[], events: [] as string[], off: vi.fn() }));
vi.mock('../resource-push/boot', () => ({
    resourcePush: () => ({ pushOrPoll: (refresh: () => void, ms: number, topics: readonly string[]) => { pushed.topics.push([...topics]); pushed.refresh.push(refresh); pushed.intervals.push(ms); return pushed.off; } }),
}));
vi.mock('../../opscenter/api/events.svelte', () => ({ subscribe: (name: string) => { pushed.events.push(name); return pushed.off; } }));
vi.mock('../../opscenter/api/auth.svelte', async (original) => ({ ...(await original<object>()), authFetch: vi.fn() }));

import DataView from './DataView.svelte';
import DataSummary from './DataSummary.svelte';
import { NO_DATA_FILTERS, type DataAnswer, type DataFilters, type DataRow } from './data-model';
import { DataMonitor, DATA_TOPICS, registerSessionDataTopic } from './sessions-data-monitor.svelte';
import { t, setLocale } from '../i18n/index.svelte';
import { viewport } from '../../opscenter/engine/viewport.svelte';

setLocale('en');

function row(over: Partial<DataRow>): DataRow {
    return { session_uuid: 'u', title: 'a title', state: 'asleep', archived: false, created_at: '2026-11-01T08:00:00+00:00', last_active_at: '2026-12-01T12:00:00+00:00', idle_days: 2, bytes_on_disk: null, backup: null,
        offload_state: null, offloaded_at: null, hold_until: null, offloaded_bytes: null, conversations: [], creator: 'owner', ...over };
}

function answer(saveAvailable = true): DataAnswer {
    return {
        generated_at: 'x', save_available: saveAvailable, save_reason: saveAvailable ? null : 'save_off',
        summary: { sessions: 4, projects: 2, live: 1, asleep: 2, closed: 0, offloaded: 1, disk_bytes: saveAvailable ? 600 : null, offloaded_bytes: saveAvailable ? 9 : null, vault_bytes: saveAvailable ? 5_000_000_000 : null, backup_behind: saveAvailable ? 2 : null },
        projects: [
            { project_id: 1, name: 'alpha', sessions: [
                row({ session_uuid: 'a1', title: 'covered one', state: 'live', bytes_on_disk: 2_000_000, backup: saveAvailable ? 'covered' : null, idle_days: 0.1 }),
                row({ session_uuid: 'a2', title: 'behind one', bytes_on_disk: 4_000_000, backup: saveAvailable ? 'behind' : null, idle_days: 30 }),
                row({ session_uuid: 'a3', title: 'gone one', state: 'offloaded', offload_state: 'offloaded', offloaded_bytes: 9_000_000, backup: saveAvailable ? 'covered' : null, hold_until: '2026-12-07T12:00:00+00:00', idle_days: 80, creator: 'agent' })] },
            { project_id: 2, name: 'beta', sessions: [row({ session_uuid: 'b1', title: 'no backup', backup: saveAvailable ? 'none' : null, bytes_on_disk: 1_000_000, creator: null })] },
        ],
    };
}

let handle: ReturnType<typeof mount> | null = null;
afterEach(() => {
    if (handle) void unmount(handle);
    handle = null;
    document.body.innerHTML = '';
    Object.assign(pushed, { topics: [], refresh: [], intervals: [], events: [] });
    pushed.off.mockClear();
});

function show(a: DataAnswer | null, filters: DataFilters = { ...NO_DATA_FILTERS }, find = '', status: 'loading' | 'ready' | 'error' = 'ready'): void {
    handle = mount(DataView, { target: document.body, props: { answer: a, status, failed: false, filters, find, view: 'data', onView: () => undefined, t } });
    flushSync();
}
const ids = (): string[] => [...document.querySelectorAll<HTMLElement>('.oc-table-row:not(:has(.sd-band))')].map((r) => r.dataset.row as string);
const cell = (id: string, col: string): string => document.querySelector(`[data-row="${id}"] [data-col="${col}"]`)?.textContent?.replace(/\s+/g, ' ').trim() ?? '';

describe('the table', () => {
    test('one band per project then its sessions, idle longest first, with each state, backup and offload word', () => {
        show(answer());
        expect([...document.querySelectorAll<HTMLElement>('.sd-band')].map((b) => b.dataset.project)).toEqual(['alpha', 'beta']);
        expect(ids()).toEqual(['a3', 'a2', 'a1', 'b1']);
        expect([cell('a1', 'state'), cell('a2', 'backup'), cell('b1', 'backup'), cell('a1', 'backup')]).toEqual(['live', 'behind', 'none', 'covered']);
        expect(cell('a3', 'offload')).toMatch(/^held until 12\/0[78]$/);
        expect(cell('a2', 'offload')).toBe('no');
        expect([cell('a3', 'by'), cell('a1', 'by')]).toEqual(['agent', 'owner']);
        expect(document.querySelector('.sd-band[data-project="alpha"]')?.textContent).toContain('3 sessions');
    });

    test('the controls are all shown and base ones: three labelled filter groups and a sort, nothing waits for a hover', () => {
        show(answer());
        const groups = [...document.querySelectorAll('.oc-segmented')].map((g) => g.getAttribute('aria-label'));
        expect(groups).toEqual(expect.arrayContaining(['state', 'offload', 'backup', 'view']));
        expect(document.querySelector('[data-g="sort"] select')).not.toBeNull();
        expect(document.querySelectorAll('.oc-table button, .oc-table input, .oc-table select')).toHaveLength(0);
    });

    test('a filter narrows the rows, the find box narrows them by title and project, and the count follows', () => {
        show(answer(), { ...NO_DATA_FILTERS, backup: 'attn' });
        expect(ids()).toEqual(['a2', 'b1']);
        expect(document.querySelector('.sp-count')?.textContent).toBe('2 of 4');
        void unmount(handle!);
        document.body.innerHTML = '';
        show(answer(), { ...NO_DATA_FILTERS }, 'BETA');
        expect(ids()).toEqual(['b1']);
    });
});

describe('null is not zero', () => {
    test('with the save plugin off every save column reads n/m, the notice says why, and the summary leaves behind and vault out', () => {
        show(answer(false));
        expect([cell('a2', 'backup'), cell('a1', 'offload'), cell('a1', 'idle')]).toEqual(['n/m', 'n/m', '2h']);
        expect(cell('a2', 'size')).toBe('4.0 MB');
        expect(document.querySelector('[data-strip="save-off"]')?.textContent).toBe('size, backup and offload are not measured: the save plugin is off');
        void unmount(handle!);
        document.body.innerHTML = '';
        handle = mount(DataSummary, { target: document.body, props: { summary: answer(false).summary, saveAvailable: false, t } });
        flushSync();
        expect(document.querySelector('[data-sum="behind"]')).toBeNull();
        expect(document.querySelector('[data-sum="vault"]')).toBeNull();
        expect(document.querySelector('[data-sum="live"]')?.textContent).toBe('1');
    });

    test('an unmeasured size reads n/m, not 0, and the summary shows the vault size when it is measured', () => {
        const a = answer();
        a.projects[1]!.sessions[0]!.bytes_on_disk = null;
        show(a);
        expect(cell('b1', 'size')).toBe('n/m');
        void unmount(handle!);
        document.body.innerHTML = '';
        handle = mount(DataSummary, { target: document.body, props: { summary: a.summary, saveAvailable: true, t } });
        flushSync();
        expect(document.querySelector('[data-sum="vault"]')?.textContent).toBe('5.0 GB');
        expect(document.querySelector('[data-sum="behind"]')?.textContent).toBe('2');
    });
});

describe('states of the view', () => {
    test('loading and failed draw their own state, never an empty table', () => {
        show(null, { ...NO_DATA_FILTERS }, '', 'loading');
        expect(document.querySelector('.oc-table')).toBeNull();
        void unmount(handle!);
        document.body.innerHTML = '';
        show(null, { ...NO_DATA_FILTERS }, '', 'error');
        expect(document.body.textContent).toContain('could not be read');
        expect(document.querySelector('.oc-table')).toBeNull();
    });
});

describe('the reader follows pushes and never a timer at idle', () => {
    test('start reads once, listens on the projects and offload topics and sessions.changed; stop lets go; a failed re-read keeps the rows', async () => {
        registerSessionDataTopic('cplug.save.offload');
        const reads = vi.fn().mockResolvedValueOnce(answer()).mockRejectedValueOnce(new Error('boom')).mockResolvedValue(answer());
        const monitor = new DataMonitor(reads);
        monitor.start();
        await vi.waitFor(() => expect(monitor.status).toBe('ready'));
        expect(reads).toHaveBeenCalledTimes(1);
        expect(pushed.topics).toEqual([[...DATA_TOPICS]]);
        expect(DATA_TOPICS).toContain('cplug.save.offload');
        expect(pushed.events).toEqual(['sessions.changed']);
        pushed.refresh[0]!();
        await vi.waitFor(() => expect(monitor.failed).toBe(true));
        expect(monitor.answer).not.toBeNull();
        expect(monitor.status).toBe('ready');
        monitor.stop();
        expect(pushed.off).toHaveBeenCalledTimes(2);
    });

    test('the newest read wins over a slower older one', async () => {
        let first: (a: DataAnswer) => void = () => undefined;
        const slow = new Promise<DataAnswer>((resolve) => { first = resolve; });
        const monitor = new DataMonitor(vi.fn().mockReturnValueOnce(slow).mockResolvedValue({ ...answer(), generated_at: 'newer' }));
        const older = monitor.refresh();
        await monitor.refresh();
        first({ ...answer(), generated_at: 'older' });
        await older;
        expect(monitor.answer?.generated_at).toBe('newer');
    });
});

describe('bands and the phone card', () => {
    test('a project band is one solid cell with no column cells, on the wide table too', () => {
        show(answer());
        const band = document.querySelector('.oc-table-row-band')!;
        expect(band.querySelectorAll('.oc-table-cell')).toHaveLength(1);
        expect(band.textContent).toContain('3 sessions');
    });

    test('on a phone every session is a stacked card with all nine fields, eight of them labelled, and the head row is gone', () => {
        viewport.phone = true;
        try {
            show(answer());
            expect(document.querySelector('.oc-table-head')).toBeNull();
            const card = document.querySelector('[data-row="a3"]')!;
            expect(card.classList.contains('oc-table-row-stacked')).toBe(true);
            expect([...card.querySelectorAll('[data-col]')].map((c) => c.getAttribute('data-col'))).toEqual(['session', 'state', 'created', 'active', 'idle', 'size', 'backup', 'offload', 'by']);
            expect([...card.querySelectorAll('.oc-table-label')].map((l) => l.textContent?.trim())).toEqual(['state', 'created', 'last active', 'idle', 'size', 'backup', 'offload', 'by']);
            expect(card.querySelector('[data-col="offload"]')?.textContent).toMatch(/held until 12\/0[78]/);
            expect(document.querySelector('.oc-table-row-band')?.classList.contains('oc-table-row-stacked')).toBe(false);
        } finally {
            viewport.phone = false;
        }
    });
});

describe('the data view fits a phone (#3478)', () => {
    const css = (rel: string): string => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8');
    const rule = (sheet: string, selector: string): string => new RegExp(`(?:^|[}\\s])${selector.replace(/[.[\]]/g, '\\$&')}\\s*\\{([^}]*)\\}`).exec(sheet)?.[1] ?? '';

    test('the project band wraps instead of running past the edge', () => {
        const band = rule(css('./sessions-data.css'), '.sd-band');
        expect(band).toMatch(/flex-wrap:\s*wrap/);
        expect(band).not.toMatch(/white-space:\s*nowrap/);
    });

    test('the filter bar wraps its groups and the segmented groups wrap their buttons, so no facet is cut off', () => {
        expect(rule(css('../base/toolbar.css'), '.oc-toolbar--wrap .oc-toolbar__facets')).toMatch(/flex-wrap:\s*wrap/);
        expect(css('./sessions-page.css')).toMatch(/\.sp-g,[^{]*\{[^}]*flex-wrap:\s*wrap/);
        expect(rule(css('./sessions-data.css'), '.sd-body')).toMatch(/min-width:\s*0/);
    });

    test('the data view asks for the wrapping bar', () => {
        expect(css('./DataView.svelte')).toMatch(/<Toolbar band wrap /);
    });
});
