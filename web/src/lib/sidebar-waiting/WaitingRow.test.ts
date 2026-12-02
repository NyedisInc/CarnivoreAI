/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import WaitingRow from './WaitingRow.svelte';
import { approvals } from '../approvals/approvals.svelte';
import type { ApprovalItem } from '../approvals/approvals-model';
import { sidebarWaitingRow } from './waiting-row.svelte';
import { sidebarWaitingGroups } from './waiting-groups.svelte';
import { DEFAULT_WAITING_GROUPS } from './waiting-groups';
import { barKindOf, waitingBars } from './waiting-bars';
import type { AttentionRow } from '../attention-kinds/rows';
import { registerCoreSidebarWidgets } from '../sidebar-widgets/core-widgets';
import { sidebarWidgets } from '../sidebar-widgets/registry';
import { activeFlyout, closeFlyout } from '../sidebar-widgets/flyout.svelte';
import { setLocale } from '../i18n/index.svelte';
import { alertCenter } from '../app-alerts/alerts.svelte';
import type { AppAlert } from '../app-alerts/alerts-model';
import { installPluginApprovalDoors } from '../plugins-page/approval-flow-doors';

const tm = vi.hoisted(() => ({ rows: [] as unknown[], build: null as ((groups: unknown) => unknown[]) | null }));
vi.mock('../attention-kinds/rows', async (original) => {
  const actual = await original<typeof import('../attention-kinds/rows')>();
  tm.build = actual.taskManagerRows as unknown as (groups: unknown) => unknown[];
  return { ...actual, taskManagerRows: () => tm.rows } as typeof actual;
});

setLocale('en');
// What web/src/main.ts does at boot: a waiting plugin opens its step in place (#3452).
installPluginApprovalDoors();

const plugin = (id: string): ApprovalItem => ({
  id: `plg:${id}`, source: 'waiting', host: 'local', session_id: '', kind: 'plugin_approval', title: id, reason: 'code_changed',
  target: `#plugins/${id}/permissions`, created_at: id === 'flow' ? '2026-11-27T10:00:00Z' : '2026-11-27T11:00:00Z',
});
let handle: Record<string, unknown> | null = null;

function draw(on = false): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  handle = mount(WaitingRow, { target }) as Record<string, unknown>;
  sidebarWaitingRow.on = on;
  flushSync();
  return target;
}

beforeEach(() => {
  registerCoreSidebarWidgets(sidebarWidgets);
  approvals.items = [];
  sidebarWaitingRow.on = false;
  sidebarWaitingGroups.groups = DEFAULT_WAITING_GROUPS;
  tm.rows.length = 0;
  alertCenter.alerts = [];
  window.location.hash = '';
  closeFlyout();
});
afterEach(async () => {
  if (handle) unmount(handle);
  handle = null;
  document.body.innerHTML = '';
  approvals.items = [];
  await tick();
});

test('off by default: nothing draws even while something waits', () => {
  approvals.items = [plugin('flow')];
  expect(draw().querySelector('[data-waiting-row]')).toBeNull();
});

test('on and nothing waiting: nothing draws', () => {
  expect(draw(true).querySelector('[data-waiting-row]')).toBeNull();
});

test('one bar per waiting item, oldest first, and a click opens THAT item\'s pending step in place (#3452)', async () => {
  approvals.items = [plugin('beast'), plugin('flow')];
  const bars = [...draw(true).querySelectorAll<HTMLButtonElement>('[data-waiting-bar]')];
  expect(bars.map((b) => b.textContent?.trim())).toEqual(['flow', 'beast']);
  bars[1]!.click();
  await vi.waitFor(() => expect(document.body.querySelector('[data-plugin-flow="beast"]')).not.toBeNull());
  expect(window.location.hash, 'a waiting plugin is never a navigation').toBe('');
  expect(activeFlyout()).toBeNull();
  document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-close]')!.click();
});

test('color follows the real kind: question, approval, failure, unknown falls back to question', () => {
  const row = (over: Partial<AttentionRow>): AttentionRow => ({ key: 'k', source: 'alert', kindId: 'x', severity: 'warn', sender: '', what: 'w', where: '', atMs: 1, target: { source: 'alert', alertId: 1 }, ...over });
  expect(barKindOf(row({ question: true, source: 'approval' }))).toBe('question');
  expect(barKindOf(row({ source: 'approval' }))).toBe('approval');
  expect(barKindOf(row({ severity: 'error', source: 'automation' }))).toBe('failure');
  expect(barKindOf(row({ severity: 'info' }))).toBe('question');
});

test('a plugin approval draws as an approval bar with its own icon', () => {
  approvals.items = [plugin('flow')];
  const bar = draw(true).querySelector<HTMLElement>('[data-waiting-bar]')!;
  expect(bar.dataset.kind).toBe('approval');
    expect(bar.querySelectorAll('svg').length).toBe(2);
});

test('capped at three bars; "+N more" unfolds the rest in place and folds them back (Joe, 2026-12-01: "the chevron doesnt work")', async () => {
  approvals.items = ['a', 'b', 'c', 'd', 'e'].map(plugin);
  const root = draw(true);
  const actions = () => root.querySelectorAll('[data-waiting-bar]:not([data-waiting-more])').length;
  expect(actions()).toBe(3);
  const more = () => root.querySelector<HTMLButtonElement>('[data-waiting-more]')!;
  expect(more().textContent).toContain('+2 more');
  expect(more().getAttribute('aria-expanded')).toBe('false');
  more().click();
  flushSync();
  expect(actions()).toBe(5);
  expect(more().getAttribute('aria-expanded')).toBe('true');
  expect(more().textContent).toContain('show fewer');
  expect(activeFlyout()).not.toBe('core.questions');
  more().click();
  flushSync();
  expect(actions()).toBe(3);
});

test('three or fewer: no more bar', () => {
  approvals.items = [plugin('a'), plugin('b'), plugin('c')];
  expect(draw(true).querySelector('[data-waiting-more]')).toBeNull();
});

test('the row follows the setting live', async () => {
  approvals.items = [plugin('flow')];
  const root = draw();
  expect(root.querySelector('[data-waiting-row]')).toBeNull();
  sidebarWaitingRow.on = true;
  await tick();
  expect(root.querySelector('[data-waiting-row]')).not.toBeNull();
});

test('the stored setting is its own top-level field and reads off with no stored value', async () => {
  const { WAITING_ROW_FIELD, waitingRowField } = await import('./waiting-row.svelte');
  expect(WAITING_ROW_FIELD).toBe('sidebar_waiting_row');
  expect(waitingRowField.read()).toBe(false);
});

const alertRow = (over: Partial<AttentionRow>): AttentionRow => ({ key: 'alert:1', source: 'alert', kindId: 'alert_x', severity: 'warn', sender: '', what: 'automation failed: Urgent alert check', where: '', atMs: 1, target: { source: 'alert', alertId: 1 }, ...over });

test('an alert row with severity warn or error is a failure bar with the warning triangle', () => {
  expect(barKindOf(alertRow({ severity: 'warn' }))).toBe('failure');
  expect(barKindOf(alertRow({ severity: 'error' }))).toBe('failure');
  expect(waitingBars([alertRow({ severity: 'warn' })]).bars[0]!.icon).toBe('alert-triangle');
});

test('only a real question wears the help icon; an unknown row stays yellow with a neutral icon', () => {
  const unknown = waitingBars([alertRow({ severity: 'info' })]).bars[0]!;
  expect(unknown.kind).toBe('question');
  expect(unknown.icon).not.toBe('help');
  expect(waitingBars([alertRow({ severity: 'info', question: true })]).bars[0]!.icon).toBe('help');
});

const tmQuestion = (): void => {
  tm.rows.push(...tm.build!([{ list: '18', name: 'api', items: [{ id: 4, needs_you: true, text: 'ship it?' }] }]));
};
const anAlert = (): void => {
  alertCenter.alerts = [{ id: 7, state: 'active', severity: 'warn', title_key: 'app_alert.x.title', params: {}, source: 'x', first_seen: '2026-12-01T10:00:00Z' } as unknown as AppAlert];
};

test('by default the bars are what the ? list shows: a session question draws, a Task Manager row and an alert draw nothing (Joe, 2026-12-01)', () => {
  const ask: ApprovalItem = { id: 'q1', source: 'dialog', host: 'local', session_id: 'ses_1', session_name: 'api', kind: 'ask_user_question', question: 'Which branch?', created_at: '2026-12-01T10:00:00Z' };
  approvals.items = [ask];
  tmQuestion();
  anAlert();
  const bars = [...draw(true).querySelectorAll('[data-waiting-bar]')];
  expect(bars.length).toBe(1);
  expect(bars[0]!.textContent).toContain('Which branch?');
});

test('turning a group on shows its rows, and the +N more count follows the filtered list', async () => {
  approvals.items = [plugin('a'), plugin('b'), plugin('c')];
  tmQuestion();
  anAlert();
  const root = draw(true);
  expect(root.querySelector('[data-waiting-more]')).toBeNull();
  sidebarWaitingGroups.groups = { ...DEFAULT_WAITING_GROUPS, task_manager: true };
  await tick();
  expect(root.querySelectorAll('[data-waiting-bar]:not([data-waiting-more])').length).toBe(3);
  expect(root.querySelector('[data-waiting-more]')!.textContent).toContain('+1 more');
  sidebarWaitingGroups.groups = { ...DEFAULT_WAITING_GROUPS, task_manager: true, alerts: true };
  await tick();
  expect(root.querySelector('[data-waiting-more]')!.textContent).toContain('+2 more');
});

test('the groups are their own top-level field and read the defaults with no stored value', async () => {
  const { WAITING_GROUPS_FIELD, waitingGroupsField } = await import('./waiting-groups.svelte');
  expect(WAITING_GROUPS_FIELD).toBe('sidebar_waiting_groups');
  expect(waitingGroupsField.read()).toEqual(DEFAULT_WAITING_GROUPS);
});
