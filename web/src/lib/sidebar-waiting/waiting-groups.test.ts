import { expect, test } from 'vitest';
import { taskManagerRows, type AttentionRow } from '../attention-kinds/rows';
import { coerceWaitingGroups, DEFAULT_WAITING_GROUPS, rowsInGroups, waitingGroupOf, WAITING_GROUP_IDS } from './waiting-groups';

const tmRow = (): AttentionRow => taskManagerRows([{ list: '1', name: 'api', items: [{ id: 2, needs_you: true, text: 'q?' }] }] as unknown as Parameters<typeof taskManagerRows>[0])[0]!;
const row = (over: Partial<AttentionRow>): AttentionRow => ({ key: 'k', source: 'alert', kindId: 'x', severity: 'warn', sender: '', what: 'w', where: '', atMs: 1, target: { source: 'alert', alertId: 1 }, ...over });

test('each row source lands in its own group, and an approval with a link target is a plugin waiting item', () => {
  expect(waitingGroupOf(row({ source: 'approval', target: { source: 'approval', sessionId: 's' } }))).toBe('approvals');
  expect(waitingGroupOf(row({ source: 'approval', target: { source: 'link', href: '#plugins/x' } }))).toBe('waiting');
  expect(waitingGroupOf(tmRow())).toBe('task_manager');
  expect(waitingGroupOf(row({ source: 'automation', target: { source: 'automation', automationId: 'a' } }))).toBe('automations');
  expect(waitingGroupOf(row({ source: 'alert' }))).toBe('alerts');
});

test('defaults: the inbox groups on, the rest off', () => {
  expect(DEFAULT_WAITING_GROUPS).toEqual({ approvals: true, waiting: true, task_manager: false, automations: false, alerts: false });
  expect(WAITING_GROUP_IDS.length).toBe(5);
});

test('coerce: absent or malformed is the defaults; a stored boolean wins per group; unknown keys are dropped', () => {
  expect(coerceWaitingGroups(undefined)).toEqual(DEFAULT_WAITING_GROUPS);
  expect(coerceWaitingGroups('x')).toEqual(DEFAULT_WAITING_GROUPS);
  expect(coerceWaitingGroups({ task_manager: true, approvals: false, alerts: 'yes', other: true })).toEqual({ ...DEFAULT_WAITING_GROUPS, task_manager: true, approvals: false });
});

test('rowsInGroups keeps only the rows of a group that is on', () => {
  const rows = [{ ...tmRow(), key: 'a' }, row({ key: 'b' })];
  expect(rowsInGroups(rows, DEFAULT_WAITING_GROUPS)).toEqual([]);
  expect(rowsInGroups(rows, { ...DEFAULT_WAITING_GROUPS, alerts: true }).map((r) => r.key)).toEqual(['b']);
});
