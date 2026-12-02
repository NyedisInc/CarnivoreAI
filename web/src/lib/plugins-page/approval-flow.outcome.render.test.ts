/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

vi.mock('../../opscenter/api/auth.svelte', async () => (await import('./fixtures/approval-flow.fixture')).authModule());

import { approvals, decideAgentAction } from '../approvals/approvals.svelte';
import type { ApprovalItem } from '../approvals/approvals-model';
import { t } from '../i18n/index.svelte';
import { loadedAnswer, reset, row, server } from './fixtures/approval-flow.fixture';
import { approve, flow, flowTarget, flowText, settle, sideload, teardown, waiting } from './fixtures/approval-flow-harness';
import { openPluginApproval, queuedSideloads } from './approval-flow-open';
import { sideloadOutcome } from './sideload-outcome';

beforeEach(() => {
    reset();
    approvals.items = [];
    window.location.hash = '#sessions';
});

afterEach(async () => {
    await teardown();
    approvals.items = [];
    vi.useRealTimers();
});

describe('P1 a sideload the server refused or that failed never reads as approved', () => {
    test('a failed load (isError) says it did not load, in the server words', async () => {
        server.approveAnswer = { status: 'approved', result: { isError: true, content: [{ type: 'text', text: 'plugin_sideload_add failed: HTTPException' }] } };
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        expect(flow()?.querySelector('[data-plugin-flow-approved]'), 'no "sideload approved" for a failed load').toBeNull();
        expect(flow()?.querySelector('[data-plugin-flow-refused]')?.textContent).toBe('the sideload did not load: plugin_sideload_add failed: HTTPException');
        expect(flowText()).toContain('sideload not loaded');
    });

    test('a refusal at the approve-time re-check says why', async () => {
        server.approveAnswer = { status: 'refused', reason: 'sideload_off', result: { isError: true, content: [{ type: 'text', text: 'refused: sideload_off; nothing was done' }] } };
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        expect(flow()?.querySelector('[data-plugin-flow-approved]'), 'no "sideload approved" for a refused load').toBeNull();
        expect(flow()?.querySelector('[data-plugin-flow-refused]')?.textContent).toBe('the sideload did not load: sideload_off');
    });

});

describe('N1 a route refusal, on the real wire, reads in the Plugins page own words', () => {
    async function refusedWith(text: string): Promise<string> {
        server.approveAnswer = { status: 'approved', result: { isError: true, content: [{ type: 'text', text }] } };
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        expect(flow()?.querySelector('[data-plugin-flow-approved]'), 'a refusal never reads as approved').toBeNull();
        return flow()?.querySelector('[data-plugin-flow-refused]')?.textContent ?? '';
    }

    test('sideload_off (the switch check)', async () => {
        const text = 'refused (409): sideload_off: developer mode is off; only the owner turns it on, on the Plugins page';
        expect(await refusedWith(text)).toBe('the sideload did not load: developer mode is off; turn it on first');
    });

    test('consent_required: a code-shipping theme or skill points to the plugins page, never the agent protocol text', async () => {
        const text = 'refused (409): consent_required: this folder runs code; show the sheet and send its digest and body_sha back as consent';
        const line = await refusedWith(text);
        expect(line).toContain('load it from the plugins page');
        expect(line).not.toContain('body_sha');
    });

    test('source_not_downloaded (a route refusal)', async () => {
        const line = await refusedWith('refused (422): source_not_downloaded: download the folder first');
        expect(line).toBe('the sideload did not load: the folder has files that are not downloaded from iCloud yet; download the folder first');
    });

    test('manifest_invalid keeps the server reason after the page words, as the page does', async () => {
        const line = await refusedWith('refused (422): manifest_invalid: cplug.json is unreadable or not a JSON object');
        expect(line).toBe('the sideload did not load: the plugin manifest is not valid: cplug.json is unreadable or not a JSON object');
    });

    test('an unknown code shows the server text as it came', async () => {
        expect(await refusedWith('refused (500): sideload_failed: the folder could not be copied or recorded')).toBe(
            'the sideload did not load: refused (500): sideload_failed: the folder could not be copied or recorded',
        );
    });
});

describe('P2/P3 the flow opens the plugin the sideload loaded, never another waiting plugin', () => {
    test('P2 the folder name matches a DIFFERENT plugin already waiting: the answer names evil, so evil opens', async () => {
        server.rows.handoffs = row('handoffs', { tier: 'community', unverified: false });
        server.rows.evil = row('evil');
        server.approveAnswer = loadedAnswer('evil');
        server.afterApprove = [waiting('handoffs'), waiting('evil')];
        approvals.items = [sideload({ path: '/Users/dev/handoffs' }), waiting('handoffs')];
        await approve(approvals.items[0]!);
        expect(flowTarget(), 'the sideload loaded evil').toBe('evil');
        expect(flowText()).toContain('evil');
        expect(flow()?.dataset.pluginFlowStep).toBe('sheet');
        expect(server.calls.some((c) => c.path.startsWith('/cplugs/handoffs')), 'handoffs is never read').toBe(false);
    });

    test('P3 an unrelated plugin that newly starts waiting is never picked', async () => {
        server.rows.other = row('other');
        server.rows.mine = row('mine');
        server.approveAnswer = loadedAnswer('mine');
        server.afterApprove = [waiting('other')];
        approvals.items = [sideload({ path: '/Users/dev/cc-handoffs' })];
        await approve(approvals.items[0]!);
        expect(flowTarget(), 'other was not loaded by this sideload').toBe('mine');
    });

    test('P2 pure: the outcome is the id the answer names, local/ dropped, whatever the call named', () => {
        expect(sideloadOutcome(loadedAnswer('evil'), t)).toEqual({ kind: 'loaded', id: 'evil', plugin: true });
        const viaItemId = { status: 'approved', result: { content: [{ type: 'text', text: JSON.stringify({ item_id: 'local/evil', kind: 'cplug' }) }] } };
        expect(sideloadOutcome(viaItemId, t)).toEqual({ kind: 'loaded', id: 'evil', plugin: true });
    });

    test('an answer that names no plugin says so and points to the Plugins page, opening no plugin', async () => {
        server.rows.handoffs = row('handoffs');
        server.approveAnswer = { status: 'approved', result: { content: [{ type: 'text', text: 'done' }] } };
        server.afterApprove = [waiting('handoffs')];
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        expect(flow()?.dataset.pluginFlowStep).toBe('unnamed');
        expect(server.calls.filter((c) => c.path.startsWith('/cplugs/')), 'no plugin is guessed').toEqual([]);
        document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-open-page]')!.click();
        await settle();
        expect(window.location.hash, 'the owner chose to go there').toBe('#plugins');
    });
});

describe('P6/P7 no timer: the step comes from the answer at once', () => {
    test('P6 an unrelated approvals change neither restarts anything nor moves the step', async () => {
        vi.useFakeTimers();
        server.rows.handoffs = row('handoffs');
        approvals.items = [sideload({ path: '/Users/dev/theme-x' })];
        await approve(approvals.items[0]!);
        expect(flow()?.dataset.pluginFlowStep).toBe('sheet');
        const reads = (): number => server.calls.filter((c) => c.path.startsWith('/cplugs/')).length;
        const before = reads();
        await vi.advanceTimersByTimeAsync(15_000);
        approvals.items = [{ id: 'q1', source: 'dialog', host: 'local', session_id: 'ses_2', question: 'run ls?' } as ApprovalItem];
        await settle();
        await vi.advanceTimersByTimeAsync(30_000);
        await settle();
        expect(flow()?.dataset.pluginFlowStep, 'still the step the answer named, no "following" that never ends').toBe('sheet');
        expect(reads(), 'no plugin re-read on an unrelated push or a timer').toBe(before);
    });

    test('P7 closing right after the approve leaves no late read', async () => {
        vi.useFakeTimers();
        server.rows.handoffs = row('handoffs');
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-close]')!.click();
        await settle();
        expect(flow()).toBeNull();
        const before = server.calls.length;
        await vi.advanceTimersByTimeAsync(60_000);
        await settle();
        expect(server.calls.slice(before).filter((c) => c.path.startsWith('/cplugs/'))).toEqual([]);
    });
});

describe('L4/L6 every approve shows what it did', () => {
    test('L4 a second sideload approved while the dialog is up opens after the first closes', async () => {
        server.rows.handoffs = row('handoffs');
        server.rows.second = row('second');
        approvals.items = [sideload({ path: '/Users/dev/handoffs' })];
        await approve(approvals.items[0]!);
        expect(flowTarget()).toBe('handoffs');
        server.approveAnswer = loadedAnswer('second');
        await approve({ ...sideload({ path: '/Users/dev/second' }), id: 'act_2' });
        expect(flowTarget(), 'the open step stays').toBe('handoffs');
        expect(queuedSideloads()).toBe(1);
        document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-close]')!.click();
        await settle();
        expect(flowTarget(), 'the queued one opens next').toBe('second');
        expect(flow()!.querySelector('[data-plugin-flow-approved]')).not.toBeNull();
    });

    test('Q6 a "?" while the dialog is up opens nothing new and writes nothing', async () => {
        server.rows.handoffs = row('handoffs');
        server.rows.other = row('other');
        void openPluginApproval('handoffs');
        await settle();
        expect(await openPluginApproval('other')).toBeNull();
        expect(document.body.querySelectorAll('[data-plugin-flow]').length).toBe(1);
        expect(flowTarget()).toBe('handoffs');
        expect(server.calls.filter((c) => c.method !== 'GET')).toEqual([]);
    });

    test('L6 the one approve path (the card and the code review modal both call decideAgentAction) follows the sideload', async () => {
        server.rows.handoffs = row('handoffs');
        const item = sideload({ path: '/Users/dev/handoffs' });
        approvals.items = [item];
        expect(await decideAgentAction(item, true)).toBe(true);
        await settle();
        expect(flowTarget()).toBe('handoffs');
    });

    test('a deny opens nothing', async () => {
        const item = sideload({ path: '/Users/dev/handoffs' });
        expect(await decideAgentAction(item, false)).toBe(true);
        await settle();
        expect(flow()).toBeNull();
    });
});
