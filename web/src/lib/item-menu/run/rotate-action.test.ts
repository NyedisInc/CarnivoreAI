import { beforeEach, describe, expect, test, vi } from 'vitest';

const confirmOk = vi.fn();
vi.mock('../../confirm-ok/confirm-ok', () => ({ confirmOk: (o: unknown) => confirmOk(o) }));

import { followJob, runRotate } from './rotate-action';
import { runEnv } from './run-env';
import type { RowMenuCtx } from '../row-context';

const calls: Array<[string, unknown]> = [];

function api(answer: unknown): void {
    (runEnv() as unknown as { API: unknown }).API = {
        call: async (url: string, opts: unknown) => { calls.push([url, opts]); return typeof answer === 'function' ? (answer as () => unknown)() : answer; },
    };
}

const ctx = { sessionId: 'ses_1', name: 'carnivore_a', label: 'a' } as unknown as RowMenuCtx;

beforeEach(() => { calls.length = 0; confirmOk.mockReset(); });

describe('followJob', () => {
    test('reads the job until it stops running and returns the last read', async () => {
        const answers = [{ job_id: 'j', status: 'running' }, { job_id: 'j', status: 'failed', failed_step: 'rebind' }];
        api(() => answers.shift());
        const last = await followJob('ses 1', { job_id: 'j', status: 'running' }, async () => undefined);
        expect(calls.map((c) => c[0])).toEqual(['/sessions/ses%201/rotate/j', '/sessions/ses%201/rotate/j']);
        expect(last).toMatchObject({ status: 'failed', failed_step: 'rebind' });
    });
});

describe('runRotate', () => {
    test('asks the item menu confirm first and posts nothing when it is declined', async () => {
        api({ job_id: 'j', status: 'succeeded' });
        confirmOk.mockResolvedValue(false);
        await runRotate(ctx);
        expect(confirmOk).toHaveBeenCalledTimes(1);
        expect(calls).toEqual([]);
    });

    test('posts the rotate route once confirmed', async () => {
        api({ job_id: 'j', status: 'succeeded' });
        confirmOk.mockResolvedValue(true);
        await runRotate(ctx);
        expect(calls).toEqual([['/sessions/ses_1/rotate', { method: 'POST', body: {} }]]);
    });
});
