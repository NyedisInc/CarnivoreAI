import { beforeEach, describe, expect, test } from 'vitest';
import { approvals, questionPending } from '../approvals/approvals.svelte';
import { attentionRows, bellBadge, bellRows } from './read.svelte';
import { alertCenter } from '../app-alerts/alerts.svelte';
import { bellGroups } from '../sidebar-waiting/waiting-groups.svelte';
import { DEFAULT_BELL_GROUPS } from '../sidebar-waiting/waiting-groups';
import type { ApprovalItem } from '../approvals/approvals-model';

const item = (id: string, kind: string): ApprovalItem => ({ id, source: 'dialog', kind, session_id: `ses_${id}`, question: 'q?' }) as ApprovalItem;

const alertFixture = { id: 7, key: 'k7', source: 's', severity: 'error', state: 'active', title_key: 'app_alert.panel.title', params: {}, first_seen: '2026-12-01T00:00:00Z', last_seen: '2026-12-01T00:00:00Z', source_label_key: 'app_alert.source.backups' } as never;

beforeEach(() => {
  approvals.items = [];
  alertCenter.alerts = [];
  bellGroups.groups = DEFAULT_BELL_GROUPS;
});

describe('bellRows', () => {
  test('an ask_user_question is no bell row, a permission dialog is', () => {
    approvals.items = [item('ask', 'ask_user_question'), item('perm', 'permission')];
    expect(bellRows().map((r) => r.key)).toEqual(['approval:perm']);
  });

  test('the questions slide-out source keeps the question, and it still counts as pending', () => {
    approvals.items = [item('ask', 'ask_user_question')];
    expect(attentionRows().map((r) => r.key)).toEqual(['approval:ask']);
    expect(bellRows()).toEqual([]);
    expect(questionPending()).toBe(true);
  });

  test('nothing waiting is not pending', () => {
    expect(questionPending()).toBe(false);
  });
});

describe('the bell groups (#3432)', () => {
  test('by default every group is on: the permission and the alert both show and both count', () => {
    approvals.items = [item('perm', 'permission')];
    alertCenter.alerts = [alertFixture];
    expect(bellRows().map((r) => r.key).sort()).toEqual(['alert:7', 'approval:perm']);
    expect(bellBadge()).toEqual({ count: 2, severity: 'error' });
  });

  test('with the alerts group off an alert is no bell row and the badge does not count it', () => {
    approvals.items = [item('perm', 'permission')];
    alertCenter.alerts = [alertFixture];
    bellGroups.groups = { ...DEFAULT_BELL_GROUPS, alerts: false };
    expect(bellRows().map((r) => r.key)).toEqual(['approval:perm']);
    expect(bellBadge().count).toBe(1);
  });

  test('every group off leaves an empty bell and no badge', () => {
    approvals.items = [item('perm', 'permission')];
    alertCenter.alerts = [alertFixture];
    bellGroups.groups = { approvals: false, waiting: false, task_manager: false, automations: false, alerts: false };
    expect(bellRows()).toEqual([]);
    expect(bellBadge()).toEqual({ count: 0, severity: null });
  });
});
