/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('../../opscenter/api/auth.svelte', () => ({
    auth: { state: 'signed-in' },
    initAuth: async () => {},
    ApiError: class ApiError extends Error {},
    authFetch: async () => ({ status: 'approved', result: { content: [] } }),
}));

import { registerAfterApprove, runAfterApprove } from './after-approve';
import type { ApprovalItem } from './approvals-model';
import { decideAgentAction } from './approvals.svelte';

const ITEM: ApprovalItem = { id: 'act_9', source: 'agent_action', host: 'local', session_id: 'ses_1', kind: 'mcp', action: 'probe_tool', summary: 'x', args: {} };

afterEach(() => {
    vi.restoreAllMocks();
});

describe('a throwing hook', () => {
    test('does not turn an approve the server accepted into a failure', async () => {
        const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
        const off = registerAfterApprove('probe_tool', () => {
            throw new Error('hook blew up');
        });
        try {
            await expect(decideAgentAction(ITEM, true)).resolves.toBe(true);
        } finally {
            off();
        }
        expect(logged).toHaveBeenCalledWith('after-approve hook failed', expect.objectContaining({ action: 'probe_tool', id: 'act_9' }));
    });

    test('reports that it did not run to the end, and a working hook reports that it did', () => {
        vi.spyOn(console, 'error').mockImplementation(() => {});
        const offBad = registerAfterApprove('probe_tool', () => {
            throw new Error('hook blew up');
        });
        expect(runAfterApprove(ITEM, {})).toBe(false);
        offBad();
        const seen: string[] = [];
        const offGood = registerAfterApprove('probe_tool', (item) => seen.push(item.id));
        expect(runAfterApprove(ITEM, {})).toBe(true);
        offGood();
        expect(seen).toEqual(['act_9']);
    });
});
