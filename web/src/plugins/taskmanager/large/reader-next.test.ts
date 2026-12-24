import { describe, expect, it } from 'vitest';
import { nextLine } from './reader-next';

const words = { t: (key: string, p?: Record<string, string | number>) => `${key}${p ? JSON.stringify(p) : ''}`, due: { today: 'today', tomorrow: 'tomorrow' } };
const now = new Date(2026, 11, 19, 12, 0);
const at = (d: Date) => Math.floor(d.getTime() / 1000);
const base = { id: 1, state: 'open', wait: null, blockers: [], start_trigger: null } as const;

describe('nextLine', () => {
  it('a scheduled task names its next run', () => {
    const item = { ...base, start_trigger: { kind: 'at', fire_at: at(new Date(2026, 11, 21, 9, 45)), fired_at: null, last_error: null } };
    expect(nextLine(item as never, now, words)).toBe('cplug.taskmanager.large.facts.next_scheduled{"time":"mon 9:45 am"}');
  });

  it('a waiting task with a timed check says when it checks', () => {
    const item = { ...base, state: 'waiting', wait: { waiting_on: 'drives', expect_by: at(new Date(2026, 11, 23, 17)), status: 'waiting', check_next_at: at(new Date(2026, 11, 21, 9)) } };
    expect(nextLine(item as never, now, words)).toBe('cplug.taskmanager.wait.next_check{"when":"mon 9:00 am"}');
  });

  it('a task with nothing ahead says nothing', () => {
    expect(nextLine(base as never, now, words)).toBe('');
  });
});
