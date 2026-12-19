import { expect, it } from 'vitest';
import { counts, type CounterRun } from './counters';

const run = (status: string, reason: string | null): CounterRun => ({ status, reason, ended_at: null, started_at: null, slot_at: 1, report_bytes: null, output_empty: null });

it('counts running and starting runs, not a slot waiting for a place', () => {
  expect(counts('running', run('running', null), 10)).toBe(true);
  expect(counts('running', run('claimed', null), 10)).toBe(true);
  expect(counts('running', run('claimed', 'two_runs_running'), 10)).toBe(false);
});
