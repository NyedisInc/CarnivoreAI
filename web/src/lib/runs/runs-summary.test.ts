import { describe, expect, it } from 'vitest';
import { run } from './fixtures';
import { liveRuns, recentRuns, runningCount, RECENT_RUN_LIMIT } from './runs-summary';

const finished = (n: number) => run({ id: `run_${String(n).padStart(12, '0')}`, outcome: 'exited', exit_code: n % 2, attachable: false });

describe('runs summary', () => {
  it('counts only the runs going now', () => {
    const list = [run({ id: 'run_aaaaaaaaaaaa' }), finished(1), run({ id: 'run_bbbbbbbbbbbb' }), run({ outcome: 'stopped' })];
    expect(runningCount(list)).toBe(2);
    expect(liveRuns(list).map((one) => one.id)).toEqual(['run_aaaaaaaaaaaa', 'run_bbbbbbbbbbbb']);
  });

  it('reads nothing as zero before the first read', () => {
    expect(runningCount(null)).toBe(0);
    expect(runningCount(undefined)).toBe(0);
    expect(recentRuns(null)).toEqual([]);
  });

  it('keeps the newest ten finished runs and leaves live ones out of them', () => {
    const list = [run(), ...Array.from({ length: 14 }, (_, i) => finished(i))];
    const recent = recentRuns(list);
    expect(recent).toHaveLength(RECENT_RUN_LIMIT);
    expect(recent[0]!.id).toBe(finished(0).id);
    expect(recent.every((one) => one.outcome !== 'running')).toBe(true);
  });
});
