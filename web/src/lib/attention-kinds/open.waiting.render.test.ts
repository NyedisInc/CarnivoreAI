/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

vi.mock('../../opscenter/api/auth.svelte', async () => (await import('../plugins-page/fixtures/approval-flow.fixture')).authModule());

import AlertPanel from '../app-alerts/AlertPanel.svelte';
import QuestionsCell from '../../opscenter/cells/questions/Cell.svelte';
import { META } from '../../opscenter/engine/meta';
import { approvals } from '../approvals/approvals.svelte';
import { reset, row, server } from '../plugins-page/fixtures/approval-flow.fixture';
import { flowTarget, settle, teardown, waiting } from '../plugins-page/fixtures/approval-flow-harness';
import { openAttention } from './open';
import { approvalRows } from './rows';

const apps: ReturnType<typeof mount>[] = [];

beforeEach(() => {
    reset();
    server.rows.handoffs = row('handoffs');
    approvals.items = [];
    window.location.hash = '#sessions';
});

afterEach(async () => {
    for (const app of apps.splice(0)) unmount(app);
    await teardown();
    approvals.items = [];
});

function host(): HTMLElement {
    const target = document.createElement('div');
    document.body.append(target);
    return target;
}

describe('a waiting plugin row', () => {
    test('the shared door opens the flow in place', async () => {
        const target = approvalRows([waiting('handoffs')])[0]!.target;
        expect(await openAttention(target)).toEqual({ failedKey: '', failedText: '' });
        await settle();
        expect(flowTarget()).toBe('handoffs');
        expect(window.location.hash, 'no navigation').toBe('#sessions');
    });

    test('a compiled-in feature row still opens its pane', async () => {
        const target = approvalRows([{ ...waiting('beast'), target: '#settings/features/beast' }])[0]!.target;
        await openAttention(target);
        await settle();
        expect(window.location.hash).toBe('#settings/features/beast');
        expect(flowTarget()).toBeNull();
    });

    test('the bell: a click on the row opens the flow, not the Plugins page', async () => {
        approvals.items = [waiting('handoffs')];
        server.items = [waiting('handoffs')];
        const panel = host();
        apps.push(mount(AlertPanel, { target: panel, props: { onClose: () => {} } }));
        flushSync();
        await settle();
        panel.querySelector<HTMLButtonElement>('[data-bell-row="approval:plg:handoffs"]')!.click();
        await settle();
        expect(flowTarget()).toBe('handoffs');
        expect(window.location.hash).toBe('#sessions');
    });

    test('the dashboard Questions cell: a click on the row opens the flow, not the Plugins page', async () => {
        approvals.items = [waiting('handoffs')];
        server.items = [waiting('handoffs')];
        const cell = host();
        apps.push(mount(QuestionsCell, { target: cell, props: { width: 300, height: 300, meta: META.questions, instance: 'questions', page: 'home' } }));
        flushSync();
        await settle();
        cell.querySelector<HTMLElement>('[data-question-row="approval:plg:handoffs"]')!.click();
        await settle();
        expect(flowTarget()).toBe('handoffs');
        expect(window.location.hash).toBe('#sessions');
    });
});
