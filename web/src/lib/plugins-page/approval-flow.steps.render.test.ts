/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

vi.mock('../../opscenter/api/auth.svelte', async () => (await import('./fixtures/approval-flow.fixture')).authModule());

import { approvals } from '../approvals/approvals.svelte';
import { FakeApiError, PERMS, reset, row, server } from './fixtures/approval-flow.fixture';
import { flow, flowText, settle, teardown, tickAndGrant } from './fixtures/approval-flow-harness';
import { openPluginApproval } from './approval-flow-open';

beforeEach(() => {
    reset();
    approvals.items = [];
    window.location.hash = '#sessions';
});

afterEach(async () => {
    await teardown();
    approvals.items = [];
});

async function open(id: string): Promise<void> {
    void openPluginApproval(id);
    await settle();
}

describe('P4 the owner sees which plugin, which source and which version he grants', () => {
    test('the sheet step shows the version, id, source, the unverified mark and the unreviewed-code warning', async () => {
        server.rows.handoffs = row('handoffs', { changed_files: ['main.py'] });
        server.sideloads = [{ id: 'handoffs', kind: 'cplug', item_id: 'local/handoffs', source: '/Users/dev/handoffs', synced_at: 1 }];
        await open('handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('sheet');
        const identity = flow()!.querySelector<HTMLElement>('[data-plugin-flow-identity="handoffs"]')!;
        expect(identity.querySelector('[data-plugin-version]')?.textContent).toContain('1.3.7');
        expect(identity.querySelector('[data-plugin-id]')?.textContent).toBe('handoffs');
        expect(identity.querySelector('[data-plugin-source]')?.textContent).toBe('/Users/dev/handoffs');
        expect(identity.querySelector('[data-plugin-changed]')?.textContent).toBe('main.py');
        expect(identity.querySelector('[data-plugin-flow-trust]')?.textContent?.trim()).toBe('unverified, sideloaded');
        expect(identity.querySelector('[data-plugin-flow-risk]')?.textContent).toContain('sideloaded plugins are not reviewed or signed by anyone');
    });

    test('a reviewed catalog install shows its facts and no unverified mark or sideload warning', async () => {
        server.rows.clock = row('clock', { tier: 'community', unverified: false, publisher: 'carnivore' });
        await open('clock');
        const identity = flow()!.querySelector<HTMLElement>('[data-plugin-flow-identity="clock"]')!;
        expect(identity.querySelector('[data-plugin-flow-trust]')).toBeNull();
        expect(identity.querySelector('[data-plugin-flow-risk]')).toBeNull();
        expect(server.calls.some((c) => c.path === '/cplug-owner/sideload'), 'only a sideload reads the sideload list').toBe(false);
    });
});

describe('P5 a stale sheet (code moved while open)', () => {
    test('after consent_stale the dialog re-reads the sheet, draws the fresh one and keeps the refusal line', async () => {
        server.rows.handoffs = row('handoffs');
        await open('handoffs');
        server.putRefusal = new FakeApiError('handoffs changed since the sheet was shown; read it again', { detail: { code: 'consent_stale' } });
        server.sheetDigest = 'moved';
        await tickAndGrant();
        expect(flow()!.querySelector('[data-plugin-flow-error]')?.textContent).toContain('read it again');
        expect(server.calls.filter((c) => c.path === '/cplugs/handoffs/sheet').length, 'the sheet is read again').toBe(2);
        const ticks = [...flow()!.querySelectorAll<HTMLInputElement>('[data-perm-tick]')];
        expect(ticks.length).toBeGreaterThan(0);
        expect(ticks.every((box) => !box.checked), 'the fresh sheet starts with no ticks').toBe(true);
        await tickAndGrant();
        const puts = server.calls.filter((c) => c.method === 'PUT');
        expect((puts[1]!.body as { consent: { digest: string } }).consent.digest, 'the next press echoes the fresh sheet').toBe('moved-handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('done');
    });

    test('a refusal that is not stale leaves the sheet as it was', async () => {
        server.rows.handoffs = row('handoffs');
        await open('handoffs');
        server.putRefusal = new FakeApiError('a plugin it needs is off', { detail: { code: 'dependency_off' } });
        await tickAndGrant();
        expect(flow()!.querySelector('[data-plugin-flow-error]')?.textContent).toBe('a plugin it needs is off');
        expect(server.calls.filter((c) => c.path === '/cplugs/handoffs/sheet').length).toBe(1);
    });
});

describe('P8/N5 an OFF plugin with only new code (row disabled, nothing missing, consent owed)', () => {
    const offOwed = (): Record<string, unknown> => row('handoffs', { enabled: false, state: 'disabled', needs: [], grants: { app: PERMS }, consent_owed: true });

    function onePutAfterTheSheet(): { enabled?: boolean; consent?: { digest?: string } } {
        const sheetAt = server.calls.findIndex((c) => c.path === '/cplugs/handoffs/sheet');
        const puts = server.calls.filter((c) => c.method === 'PUT');
        expect(puts.length).toBe(1);
        expect(server.calls.indexOf(puts[0]!)).toBeGreaterThan(sheetAt);
        expect(server.calls.filter((c) => c.path === '/cplugs/handoffs/sheet').length, 'no second sheet read at press time').toBe(1);
        return puts[0]!.body as { enabled?: boolean; consent?: { digest?: string } };
    }

    test('the "?" opens both presses: "approve and turn on" (the default) and "approve, keep it off"', async () => {
        server.rows.handoffs = offOwed();
        await open('handoffs');
        expect(flow()?.dataset.pluginFlowStep, 'never "needs nothing more" while the server counts it waiting').toBe('sheet');
        expect(flow()!.querySelector('[data-plugin-flow-turns-on]')?.textContent).toBe('it is off. approve its code and turn it on, or approve it and keep it off.');
        const actions = [...flow()!.querySelectorAll<HTMLButtonElement>('.plp-actions button')];
        expect(actions.map((b) => b.textContent?.trim())).toEqual(['approve, keep it off', 'approve and turn on']);
        expect(actions[1]!.hasAttribute('data-cplug-grant'), 'the confirming press is the default, last').toBe(true);
    });

    test('opening and closing writes nothing (probe Q3)', async () => {
        server.rows.handoffs = offOwed();
        await open('handoffs');
        document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-close]')!.click();
        await settle();
        expect(server.calls.filter((c) => c.method !== 'GET')).toEqual([]);
    });

    test('"approve and turn on" sends enabled true with the digest of the sheet read, then it runs', async () => {
        server.rows.handoffs = offOwed();
        await open('handoffs');
        flow()!.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
        await settle();
        const body = onePutAfterTheSheet();
        expect(body.enabled, 'the default press turns it on, as the page switch does (#2572)').toBe(true);
        expect(body.consent?.digest).toBe('tree-digest-handoffs');
        expect(flow()!.querySelector('[data-plugin-flow-done]')?.getAttribute('data-plugin-flow-done')).toBe('active');
    });

    test('"approve, keep it off" sends the same digest with no enabled, and it stays off with nothing owed', async () => {
        server.rows.handoffs = offOwed();
        await open('handoffs');
        flow()!.querySelector<HTMLButtonElement>('[data-cplug-approve-keep-off]')!.click();
        await settle();
        const body = onePutAfterTheSheet();
        expect('enabled' in body, 'keep it off never sends enabled').toBe(false);
        expect(body.consent?.digest).toBe('tree-digest-handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('done');
        expect(flow()!.querySelector('[data-plugin-flow-done="disabled"]')?.textContent?.trim()).toBe('handoffs is off');
    });

    test('an off plugin whose grants the code move dropped gets the one grant that turns it on, and no keep-off press', async () => {
        server.rows.handoffs = row('handoffs', { enabled: false, state: 'disabled', needs: PERMS, grants: { app: PERMS }, consent_owed: true });
        await open('handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('sheet');
        expect(flow()!.querySelector('[data-cplug-grant]')?.textContent?.trim()).toBe('grant 4 and turn on');
        expect(flow()!.querySelector('[data-cplug-approve-keep-off]')).toBeNull();
    });

    test('an off plugin that owes nothing is named off, never "needs nothing more"', async () => {
        server.rows.handoffs = row('handoffs', { enabled: false, state: 'disabled', needs: [], grants: { app: PERMS }, consent_owed: false });
        await open('handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('done');
        expect(flow()!.querySelector('[data-plugin-flow-done="disabled"]')?.textContent?.trim()).toBe('handoffs is off');
        expect(flowText()).not.toContain('needs nothing more');
    });
});

describe('M4 a revoked plugin, and the real state of a settled one', () => {
    test('a revoked plugin keeps its revocation banner and wording, and offers no grant', async () => {
        server.rows.handoffs = row('handoffs', { revoked: true, revocation_reason: 'malware' });
        await open('handoffs');
        expect(flow()?.dataset.pluginFlowStep).toBe('revoked');
        expect(flow()!.querySelector('[data-revoked-banner]')).not.toBeNull();
        expect(flow()!.querySelector('[data-revoked-reason]')?.textContent).toContain('malware');
        expect(flow()!.querySelector('[data-cplug-grant]'), 'no grant for a revoked plugin').toBeNull();
        expect(flow()!.querySelector('[data-cplug-update-run]')).toBeNull();
        expect(server.calls.some((c) => c.path.endsWith('/sheet')), 'no sheet is read for it').toBe(false);
    });

    test('a held plugin is named held with the pane reason, never "needs nothing more"', async () => {
        server.rows.handoffs = row('handoffs', { state: 'unavailable', needs: [], detail: 'start hook failed: OSError' });
        await open('handoffs');
        expect(flow()!.querySelector('[data-plugin-flow-done="unavailable"]')?.textContent?.trim()).toBe('handoffs is held');
        expect(flowText()).toContain('start hook failed: OSError');
    });
});

describe('M5 the short update card through the flow', () => {
    test('code only: the card confirms with the sheet it read, no ticks, then the plugin runs', async () => {
        server.rows.clock = row('clock', { tier: 'community', unverified: false, needs: [], grants: { app: PERMS } });
        server.sheetExtra = { update_kind: 'code_only', direction: 'update', from_version: '1.3.6', to_version: '1.3.7' };
        await open('clock');
        expect(flow()?.dataset.pluginFlowStep).toBe('update');
        expect(flow()!.querySelector('[data-plugin-flow-identity="clock"]'), 'the identity shows over the card too').not.toBeNull();
        flow()!.querySelector<HTMLButtonElement>('[data-cplug-update-run]')!.click();
        await settle();
        const put = server.calls.find((c) => c.method === 'PUT');
        expect((put!.body as { consent: { digest: string } }).consent.digest).toBe('tree-digest-clock');
        expect(flow()!.querySelector('[data-plugin-flow-done="active"]')?.textContent?.trim()).toBe('clock is running');
    });
});
