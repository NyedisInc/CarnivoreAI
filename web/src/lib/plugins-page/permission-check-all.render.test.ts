/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

vi.mock('../../opscenter/api/auth.svelte', async () => (await import('./fixtures/approval-flow.fixture')).authModule());

import PermissionSheet from './PermissionSheet.svelte';
import PluginsScreen from './PluginsScreen.svelte';
import { toCplugItem, type CplugRow, type CplugSheet } from './cplugs-adapter';
import type { ManagerAdapter } from '../manager-frame/types';
import { approvals } from '../approvals/approvals.svelte';
import { jumpToApproval } from '../approvals/mount-approvals.svelte';
import { closeFlyout } from '../sidebar-widgets/flyout.svelte';
import { liveSheetProps } from './fixtures/live-sheet-props.svelte';
import { reset, row, server, sheetFor } from './fixtures/approval-flow.fixture';
import { flow, settle, teardown, waiting } from './fixtures/approval-flow-harness';
import { createI18n } from '../../../../client/js/i18n/runtime.js';
import type { Translate } from '../sessions/types';

const en = createI18n({ locale: 'en' }) as { t: Translate };
const t: Translate = (key, params) => en.t(key, params);

const ROWS = [
    { name: 'sessions.read', label: 'read sessions', risk: 'medium', reason: 'r1', granted: false },
    { name: 'sessions.message', label: 'message sessions', risk: 'high', reason: 'r2', granted: false },
    { name: 'notify', label: 'notify', risk: 'low', reason: 'r3', granted: false },
    { name: 'shell.run', label: 'run a shell', risk: 'never', reason: 'r4', granted: false },
] as const;
const SLOTS = [{ slot: 'taskmanager.guide', count: 1, risk: 'medium', reason: 'rules', granted: false, needs_tick: true }] as const;

let mounted: Record<string, unknown> | null = null;
beforeEach(() => reset());
afterEach(async () => {
    await teardown();
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
    approvals.items = [];
});

function sheet(extra: Record<string, unknown> = {}): HTMLElement {
    const target = document.createElement('div');
    document.body.append(target);
    const onGrant = vi.fn();
    mounted = mount(PermissionSheet, {
        target,
        props: { rows: ROWS.slice(0, 3), uiSlots: [], missing: ['sessions.read', 'sessions.message', 'notify'], waiting: true, warnings: [], onGrant, t, ...extra },
    });
    flushSync();
    return Object.assign(target, { onGrant });
}

const all = (root: ParentNode): HTMLInputElement => root.querySelector<HTMLInputElement>('[data-perm-check-all]')!;
const ticks = (root: ParentNode): HTMLInputElement[] => [...root.querySelectorAll<HTMLInputElement>('[data-perm-tick], [data-perm-slot-tick]')];

describe('the check all box on the bare sheet', () => {
    test('is labeled "check all", sits once above the rows, and starts empty (never pre-ticked)', () => {
        const root = sheet();
        expect(root.querySelectorAll('[data-perm-check-all]')).toHaveLength(1);
        expect(all(root).closest('label')?.textContent?.trim()).toBe('check all');
        expect(all(root).checked).toBe(false);
        expect(all(root).indeterminate).toBe(false);
        expect(ticks(root).every((box) => !box.checked)).toBe(true);
        expect(all(root).compareDocumentPosition(root.querySelector('[data-perm-row]')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    test('keeps the visible label short and says the count in its accessible name, slots included', async () => {
        const root = sheet({ uiSlots: SLOTS });
        expect(all(root).closest('label')?.textContent?.trim()).toBe('check all');
        expect(all(root).getAttribute('aria-label')).toBe('check all (0 of 3 ticked)');
        root.querySelector<HTMLInputElement>('[data-perm-slot-tick="taskmanager.guide"]')!.click();
        await settle();
        expect(all(root).getAttribute('aria-label')).toBe('check all (1 of 3 ticked)');
    });

    test('ticks every box in one press, then the grant sends exactly that set; pressed again it clears them all', async () => {
        const root = sheet();
        all(root).click();
        await settle();
        expect(ticks(root).filter((box) => box.dataset.permTick === 'notify')).toEqual([]);
        expect(ticks(root).every((box) => box.checked)).toBe(true);
        expect(all(root).checked).toBe(true);
        root.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        expect(root.onGrant).toHaveBeenCalledExactlyOnceWith(['sessions.read', 'sessions.message']);
        all(root).click();
        await settle();
        expect(ticks(root).every((box) => !box.checked)).toBe(true);
        expect(all(root).checked).toBe(false);
        expect(root.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.disabled).toBe(true);
    });

    test('check all alone sends nothing: only the grant press does', async () => {
        const root = sheet();
        all(root).click();
        await settle();
        expect(root.onGrant).not.toHaveBeenCalled();
    });

    test('ticking one box by hand shows the mixed state; ticking the rest makes it checked', async () => {
        const root = sheet();
        root.querySelector<HTMLInputElement>('[data-perm-tick="sessions.read"]')!.click();
        await settle();
        expect(all(root).indeterminate).toBe(true);
        expect(all(root).checked).toBe(false);
        root.querySelector<HTMLInputElement>('[data-perm-tick="sessions.message"]')!.click();
        await settle();
        expect(all(root).indeterminate).toBe(false);
        expect(all(root).checked).toBe(true);
    });

    test('from the mixed state one press ticks the rest', async () => {
        const root = sheet();
        root.querySelector<HTMLInputElement>('[data-perm-tick="sessions.read"]')!.click();
        await settle();
        all(root).click();
        await settle();
        expect(ticks(root).every((box) => box.checked)).toBe(true);
    });

    test('a locked (never) row is never touched: it has no box, and the grant stays blocked', async () => {
        const root = sheet({ rows: ROWS, missing: ROWS.map((r) => r.name) });
        all(root).click();
        await settle();
        expect(root.querySelector('[data-perm-row="shell.run"] input')).toBeNull();
        expect(root.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.disabled).toBe(true);
    });

    test('an already granted row is not ticked or counted', async () => {
        const rows = [{ ...ROWS[0], granted: true }, ROWS[1]];
        const root = sheet({ rows, missing: ['sessions.message'] });
        all(root).click();
        await settle();
        expect(ticks(root).map((box) => box.dataset.permTick)).toEqual(['sessions.message']);
        expect(ticks(root)[0]!.checked).toBe(true);
    });

    test('one box covers the ui slots too, and the grant sends both sets', async () => {
        const root = sheet({ uiSlots: SLOTS });
        expect(root.querySelectorAll('[data-perm-check-all]')).toHaveLength(1);
        all(root).click();
        await settle();
        expect(root.querySelector<HTMLInputElement>('[data-perm-slot-tick="taskmanager.guide"]')!.checked).toBe(true);
        root.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        expect(root.onGrant).toHaveBeenCalledExactlyOnceWith(['sessions.read', 'sessions.message'], ['taskmanager.guide']);
    });

    test('is disabled while a grant is in flight, and absent when there is nothing to tick', async () => {
        const busy = sheet({ busy: true });
        expect(all(busy).disabled).toBe(true);
        unmount(mounted!);
        document.body.innerHTML = '';
        const none = sheet({ rows: [ROWS[2]], missing: ['notify'] });
        expect(none.querySelector('[data-perm-check-all]')).toBeNull();
    });
});

describe('the row set changing under a mounted sheet', () => {
    test('a new unticked row turns a checked box mixed, and a stale tick for a removed row is ignored', async () => {
        const live = liveSheetProps({ rows: ROWS.slice(0, 2), uiSlots: [], missing: ['sessions.read', 'sessions.message'], waiting: true });
        const target = document.createElement('div');
        document.body.append(target);
        const onGrant = vi.fn();
        mounted = mount(PermissionSheet, {
            target,
            props: {
                get rows() { return live.rows; },
                get uiSlots() { return live.uiSlots; },
                get missing() { return live.missing; },
                get waiting() { return live.waiting; },
                warnings: [],
                onGrant,
                t,
            },
        });
        flushSync();
        all(target).click();
        await settle();
        expect(all(target).checked).toBe(true);
        live.rows = [...ROWS.slice(0, 2), { ...ROWS[1], name: 'sessions.create', label: 'create sessions' }];
        live.missing = ['sessions.read', 'sessions.message', 'sessions.create'];
        await settle();
        expect(all(target).checked).toBe(false);
        expect(all(target).indeterminate).toBe(true);
        expect(target.querySelector<HTMLInputElement>('[data-perm-tick="sessions.create"]')!.checked).toBe(false);
        expect(all(target).getAttribute('aria-label')).toBe('check all (2 of 3 ticked)');
        live.rows = live.rows.filter((r) => r.name !== 'sessions.read');
        live.missing = ['sessions.message', 'sessions.create'];
        await settle();
        expect(all(target).indeterminate).toBe(true);
        expect(all(target).getAttribute('aria-label')).toBe('check all (1 of 2 ticked)');
        target.querySelector<HTMLInputElement>('[data-perm-tick="sessions.create"]')!.click();
        await settle();
        expect(all(target).checked).toBe(true);
        target.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        expect(onGrant).toHaveBeenCalledExactlyOnceWith(['sessions.message', 'sessions.create']);
    });
});

describe('the approve popup', () => {
    test('check all ticks every grantable box and the confirm sends exactly that set; opening and ticking send no write', async () => {
        approvals.items = [waiting('handoffs')];
        server.rows.handoffs = row('handoffs');
        jumpToApproval(approvals.items[0]!);
        await settle();
        const dialog = flow()!;
        expect(dialog.querySelectorAll('[data-perm-check-all]')).toHaveLength(1);
        dialog.querySelector<HTMLInputElement>('[data-perm-check-all]')!.click();
        await settle();
        expect([...dialog.querySelectorAll<HTMLInputElement>('[data-perm-tick]')].every((box) => box.checked)).toBe(true);
        expect(server.calls.filter((c) => c.method !== 'GET'), 'nothing sent before the confirm').toEqual([]);
        const shown = sheetFor('handoffs') as { digest: string; body_sha: string; grants_sha: string };
        dialog.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        await settle();
        const put = server.calls.find((c) => c.method === 'PUT');
        const consent = (put!.body as { consent: { ticks: string[]; digest: string; body_sha: string; grants_sha: string } }).consent;
        expect(consent.ticks).toEqual(['sessions.read', 'sessions.message', 'sessions.create']);
        expect({ digest: consent.digest, body_sha: consent.body_sha, grants_sha: consent.grants_sha }).toEqual({
            digest: shown.digest,
            body_sha: shown.body_sha,
            grants_sha: shown.grants_sha,
        });
        expect(consent.digest).toBe('tree-digest-handoffs');
    });
});

describe('the plugin pane', () => {
    const SIDELOAD: CplugRow = {
        id: 'flowview', version: '1.0.0', tier: 'sideload',
        author: 'x', surfaces: {}, enabled: false, state: 'disabled', storage_bytes: 0, consent_required: true,
        permissions: { app: ['flow.read', 'flow.write', 'flow.low'] }, grants: { app: [] }, needs: ['flow.read', 'flow.write', 'flow.low'],
        risks: { 'flow.read': 'medium', 'flow.write': 'high', 'flow.low': 'low' },
    };
    const SHEET: CplugSheet = {
        digest: 'seen', body_sha: 'b', grants_sha: 'g',
        permissions: [
            { name: 'flow.read', risk: 'medium', granted: false },
            { name: 'flow.write', risk: 'high', granted: false },
            { name: 'flow.low', risk: 'low', granted: false },
        ],
    };

    test('check all ticks both boxes and the grant sends exactly them; nothing is granted before the press', async () => {
        const grant = vi.fn(async () => ({}));
        const adapter: ManagerAdapter = {
            list: async () => [toCplugItem(SIDELOAD, t)],
            setEnabled: async () => toCplugItem(SIDELOAD, t),
        };
        const target = document.createElement('div');
        document.body.append(target);
        mounted = mount(PluginsScreen, { target, props: { embedded: true, adapter, t, loadActivity: async () => [], grant, loadSheet: async () => SHEET } });
        await settle();
        target.querySelector<HTMLButtonElement>('[data-item-id="cplug:flowview"] .catalog-card__open')!.click();
        await settle();
        [...target.querySelectorAll<HTMLButtonElement>('[role="tab"], [data-tab]')].find((el) => el.dataset.tab === 'permissions')!.click();
        await settle();
        all(target).click();
        await tick();
        await settle();
        expect(grant).not.toHaveBeenCalled();
        expect(ticks(target).every((box) => box.checked)).toBe(true);
        target.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        await settle();
        expect(grant).toHaveBeenCalledExactlyOnceWith('flowview', ['flow.read', 'flow.write'], { enable: true, seen: SHEET });
    });
});
