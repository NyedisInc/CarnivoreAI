/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

vi.mock('../../opscenter/api/auth.svelte', async () => (await import('./fixtures/approval-flow.fixture')).authModule());

import { approvals } from '../approvals/approvals.svelte';
import { jumpToApproval } from '../approvals/mount-approvals.svelte';
import { SidebarWidgetRegistry } from '../sidebar-widgets/registry';
import { registerCoreSidebarWidgets } from '../sidebar-widgets/core-widgets';
import { activeFlyout, closeFlyout, openFlyout } from '../sidebar-widgets/flyout.svelte';
import { QUESTIONS_FLYOUT } from '../sidebar-widgets/widget-ids';
import { loadedAnswer, reset, row, server } from './fixtures/approval-flow.fixture';
import { approve, flow, settle, sideload, teardown, tickAndGrant, waiting } from './fixtures/approval-flow-harness';

beforeEach(() => {
    reset();
    server.rows.handoffs = row('handoffs');
    approvals.items = [];
    window.location.hash = '#sessions';
    closeFlyout();
});

afterEach(async () => {
    await teardown();
    approvals.items = [];
});

async function questionKey(): Promise<void> {
    const registry = new SidebarWidgetRegistry();
    registerCoreSidebarWidgets(registry);
    expect(openFlyout(QUESTIONS_FLYOUT, registry), 'the key opens the list').toBe(true);
    expect(activeFlyout()).toBe(QUESTIONS_FLYOUT);
    jumpToApproval(approvals.items[0]!);
    await settle();
}

describe('a sideloaded plugin, from the "?" to running', () => {
    test('approving the sideload shows a visible success, then the grant step opens right there', async () => {
        server.afterApprove = [waiting('handoffs')];
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        const dialog = flow();
        expect(dialog, 'approve opens the flow dialog').not.toBeNull();
        expect(dialog!.querySelector('[data-plugin-flow-approved]')?.textContent).toBe('sideload approved');
        expect(dialog!.dataset.pluginFlowStep, 'the grant step of the plugin it loaded').toBe('sheet');
        expect(dialog!.querySelector('[data-plugin-flow-next]')?.textContent).toBe('one more step: it stays off until you grant what it asks.');
        expect(dialog!.querySelectorAll('[data-perm-row]')).toHaveLength(4);
        expect(window.location.hash, 'nothing navigated').toBe('#sessions');
    });

    test('the "?" lists the plugin alone waiting; its review button opens the grant step in place, not the Plugins page', async () => {
        approvals.items = [waiting('handoffs')];
        await questionKey();
        expect(window.location.hash, 'no navigation').toBe('#sessions');
        expect(flow()?.dataset.pluginFlowStep).toBe('sheet');
        expect(flow()!.querySelector('[data-cplug-grant]')).not.toBeNull();
    });

    test('granting sends the ordinary grant with the sheet he read, then the plugin view shows, running', async () => {
        approvals.items = [waiting('handoffs')];
        await questionKey();
        await tickAndGrant();
        const put = server.calls.find((c) => c.method === 'PUT');
        expect(put?.path).toBe('/cplugs/handoffs');
        expect((put!.body as { consent: unknown }).consent).toEqual({
            digest: 'tree-digest-handoffs', body_sha: 'b', grants_sha: 'g', ticks: ['sessions.read', 'sessions.message', 'sessions.create'],
        });
        expect(flow()?.dataset.pluginFlowStep).toBe('done');
        expect(flow()!.querySelector('[data-plugin-flow-done="active"]')?.textContent?.trim()).toBe('handoffs is running');
        expect(window.location.hash).toBe('#sessions');
    });

    test('nothing is granted without the press: opening the step sends no write', async () => {
        approvals.items = [waiting('handoffs')];
        await questionKey();
        expect(server.calls.filter((c) => c.method !== 'GET')).toEqual([]);
        expect(flow()!.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.disabled, 'grant stays off until every tick').toBe(true);
    });

    test('an approved sideload of a theme says it loaded and owes nothing here', async () => {
        server.approveAnswer = loadedAnswer('dusk', 'theme');
        approvals.items = [sideload({ path: '/Users/dev/dusk' })];
        await approve(approvals.items[0]!);
        expect(flow()?.dataset.pluginFlowStep).toBe('loaded');
        expect(flow()!.querySelector('[data-plugin-flow-approved]')).not.toBeNull();
        expect(flow()!.querySelector('[data-plugin-flow-loaded]')?.textContent).toBe('dusk loaded. nothing else to approve here.');
        expect(server.calls.filter((c) => c.path.startsWith('/cplugs/')), 'a theme has no plugin row to read').toEqual([]);
    });
});
