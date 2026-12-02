import { TASK_MANAGER_KIND } from '../attention-kinds/kinds';
import type { AttentionRow } from '../attention-kinds/rows';

export const WAITING_GROUP_IDS = ['approvals', 'waiting', 'task_manager', 'automations', 'alerts'] as const;

export type WaitingGroupId = (typeof WAITING_GROUP_IDS)[number];

export type WaitingGroups = Readonly<Record<WaitingGroupId, boolean>>;

export const DEFAULT_WAITING_GROUPS: WaitingGroups = { approvals: true, waiting: true, task_manager: false, automations: false, alerts: false };

export const DEFAULT_BELL_GROUPS: WaitingGroups = { approvals: true, waiting: true, task_manager: true, automations: true, alerts: true };

export function waitingGroupOf(row: AttentionRow): WaitingGroupId {
  if (row.kindId === TASK_MANAGER_KIND) return 'task_manager';
  switch (row.source) {
    case 'approval':
      return row.target.source === 'link' ? 'waiting' : 'approvals';
    case 'automation':
      return 'automations';
    default:
      return 'alerts';
  }
}

export function coerceWaitingGroups(value: unknown, defaults: WaitingGroups = DEFAULT_WAITING_GROUPS): WaitingGroups {
  const stored = value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : {};
  const out = { ...defaults };
  for (const id of WAITING_GROUP_IDS) {
    const choice = stored[id];
    if (typeof choice === 'boolean') out[id] = choice;
  }
  return out;
}

export function rowsInGroups(rows: readonly AttentionRow[], groups: WaitingGroups): AttentionRow[] {
  return rows.filter((row) => groups[waitingGroupOf(row)]);
}
