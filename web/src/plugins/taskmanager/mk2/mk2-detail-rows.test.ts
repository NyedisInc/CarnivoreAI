import { describe, expect, test } from 'vitest';
import { t } from '../../sdk';
import { detailRowsOf, stateWords, type DetailSource } from './mk2-detail-rows';

const NOW = 1_800_000_000;
const CLOCK = { nowSec: NOW, zone: 'UTC' };
const base = (extra: Partial<DetailSource> = {}): DetailSource => ({ created_by: 'joe', ...extra });
const ids = (item: DetailSource, group = ''): string[] => detailRowsOf(item, { clock: CLOCK, group, state: 'open' }).map((row) => row.id);

describe('detailRowsOf', () => {
  test('a closed task is worded as an outcome, an open one as its chip', () => {
    expect(stateWords(true, undefined, 'good')).toBe(t('opscenter.cell.task_manager_closed.outcome.completed'));
    expect(stateWords(false, undefined, 'working')).toBe('working');
  });

  test('a bare open task has only its state', () => {
    expect(ids(base())).toEqual(['state']);
  });

  test('every field that has a value gets a row, in reading order', () => {
    const item = base({
      created_at: NOW - 100, created_by: 'claude', marker: 'star', perceived_ask: ' what was asked ', review_summary: 'looks right',
      start_trigger: { fire_at: NOW + 3600, paused: true },
      closure: { closed_at: NOW - 10, closed_by: 'owner', outcome: 'completed' },
    });
    expect(ids(item, 'billing')).toEqual(['state', 'group', 'created', 'closed', 'schedule', 'marker', 'understood', 'review']);
    const rows = Object.fromEntries(detailRowsOf(item, { clock: CLOCK, group: 'billing', state: 'done' }).map((r) => [r.id, r.value]));
    expect(rows['schedule']).toContain(t('cplug.taskmanager.schedule.paused'));
    expect(rows['closed']).toContain(t('cplug.taskmanager.tm.you'));
    expect(rows['understood']).toBe('what was asked');
  });

  test('a closed task with no recorded time says so, and a cancelled one says canceled', () => {
    const item = base({ closure: { closed_at: null, closed_by: null, outcome: 'cancelled' } });
    expect(stateWords(true, item.closure?.outcome, 'good')).toBe(t('opscenter.cell.task_manager_closed.outcome.cancelled'));
    expect(detailRowsOf(item, { clock: CLOCK, group: '', state: 'canceled' }).find((r) => r.id === 'closed')?.value).toContain(t('cplug.taskmanager.tm.closure_time_unknown'));
  });
});
