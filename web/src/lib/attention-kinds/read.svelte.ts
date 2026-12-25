/* the Task Manager */
import { approvals, startApprovals } from '../approvals/approvals.svelte';
import { isQuestionItem, type ApprovalItem } from '../approvals/approvals-model';
import { huddle } from '../../plugins/taskmanager/huddle.svelte';
import { alertCenter, startAlertCenter } from '../app-alerts/alerts.svelte';
import { t } from '../i18n/index.svelte';
import { holdList } from '../task-status-list/state.svelte';
import { taskManagerAddonOn } from '../task-manager-schedules/task-manager-addon.svelte';
import { acquireScheduledRuns, releaseScheduledRuns } from '../../opscenter/api/scheduled-runs.svelte';
import { bellGroups, startBellGroups } from '../sidebar-waiting/waiting-groups.svelte';
import { rowsInGroups } from '../sidebar-waiting/waiting-groups';
import { badgeOf } from './bell-badge';
import { alertRows, approvalRows, failedAutomationRows, taskManagerRows, type AttentionRow } from './rows';

let runs = $state.raw<ReturnType<typeof acquireScheduledRuns> | null>(null);

let holders = 0;

/* the Task Manager */
export function startAttentionSources(): () => void {
  startApprovals();
  startAlertCenter();
  startBellGroups();
  const releaseTaskManager = holdList();
  runs = acquireScheduledRuns();
  holders += 1;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    releaseTaskManager();
    releaseScheduledRuns();
    holders -= 1;
    if (holders === 0) runs = null;
  };
}

export function attentionRows(): AttentionRow[] {
  return rowsFor(approvals.items);
}

export function bellRows(): AttentionRow[] {
  return rowsInGroups(rowsFor(approvals.items.filter((item) => !isQuestionItem(item))), bellGroups.groups);
}

export function bellBadge(): ReturnType<typeof badgeOf> {
  return badgeOf(bellRows());
}

function rowsFor(items: readonly ApprovalItem[]): AttentionRow[] {
  return [
    ...approvalRows(items),
    ...taskManagerRows(huddle.groups),
    ...alertRows(alertCenter.alerts, t),
    ...failedAutomationRows(runs?.data?.runs ?? []),
  ];
}

export function attentionUnread(): boolean {
  return approvals.status === 'idle' && huddle.status === 'idle' && alertCenter.status === 'idle';
}

export function attentionBroken(): boolean {
  return approvals.status === 'error' && (huddle.status === 'error' || !taskManagerAddonOn()) && alertCenter.status !== 'ok';
}
