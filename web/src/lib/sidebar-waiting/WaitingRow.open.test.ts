/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const opened = vi.hoisted(() => ({ calls: [] as unknown[] }));
vi.mock('../attention-kinds/open', () => ({
  openAttention: async (target: unknown) => {
    opened.calls.push(target);
    return { failedKey: '', failedText: '' };
  },
}));

import WaitingRow from './WaitingRow.svelte';
import { approvals } from '../approvals/approvals.svelte';
import type { ApprovalItem } from '../approvals/approvals-model';
import { sidebarWaitingRow } from './waiting-row.svelte';
import { registerCoreSidebarWidgets } from '../sidebar-widgets/core-widgets';
import { sidebarWidgets } from '../sidebar-widgets/registry';
import { activeFlyout, closeFlyout } from '../sidebar-widgets/flyout.svelte';
import { QUESTIONS_FLYOUT } from '../sidebar-widgets/widget-ids';
import { setLocale } from '../i18n/index.svelte';

setLocale('en');

const question: ApprovalItem = {
  id: 'q1', source: 'dialog', host: 'local', session_id: 'ses_1', session_name: 'api', kind: 'ask_user_question', question: 'Which branch?',
  created_at: '2026-12-01T10:00:00Z',
};
const plugin: ApprovalItem = {
  id: 'plg:flow', source: 'waiting', host: 'local', session_id: '', kind: 'plugin_approval', title: 'flow', reason: 'code_changed',
  target: '#plugins/flow/permissions', created_at: '2026-12-01T09:00:00Z',
};
let handle: Record<string, unknown> | null = null;

function draw(): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  handle = mount(WaitingRow, { target }) as Record<string, unknown>;
  sidebarWaitingRow.on = true;
  flushSync();
  return target;
}

beforeEach(() => {
  registerCoreSidebarWidgets(sidebarWidgets);
  opened.calls = [];
  approvals.items = [];
  closeFlyout();
});
afterEach(async () => {
  if (handle) unmount(handle);
  handle = null;
  document.body.innerHTML = '';
  approvals.items = [];
  closeFlyout();
  await tick();
});

test('the "?" bar of a session question opens the questions list, never the item alone', async () => {
  approvals.items = [question, plugin];
  const bar = draw().querySelector<HTMLButtonElement>('[data-waiting-bar][data-kind="question"]')!;
  bar.click();
  await tick();
  expect(activeFlyout()).toBe(QUESTIONS_FLYOUT);
  expect(opened.calls).toEqual([]);
});

test('a waiting plugin bar still goes straight to its own page', async () => {
  approvals.items = [question, plugin];
  const bar = draw().querySelector<HTMLButtonElement>('[data-waiting-bar][data-kind="approval"]')!;
  bar.click();
  await vi.waitFor(() => expect(opened.calls).toEqual([{ source: 'link', href: '#plugins/flow/permissions' }]));
  expect(activeFlyout()).toBeNull();
});
