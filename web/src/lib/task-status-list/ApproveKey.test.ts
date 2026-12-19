/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const ITEMS = [
  { id: 8, list: '1', text: 'review one', note: '', position: 8, created_by: 'claude', state: 'review', kind: '', revision: 1, created_seq: 8, seq: 8, deleted: false, status: 'review', section: 'review', title: null,
    review_checks: [{ text: 'one works', checked: false }, { text: 'two works', checked: false }], thread: [] },
];

vi.mock('../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string) => {
      if (path === '/cplugs/huddle/aggregate?live_only=1') return { cursor: 8, groups: [{ list: '1', name: 'p', project_id: 1, revision: 1, items: ITEMS }] };
      if (path === '/cplugs/huddle/lists') return { cursor: 0, lists: [{ key: '1', name: 'p', project_id: 1, items: 1, open: 0, review: 1, questions: 0, claude_seq: 8 }] };
      if (path === '/cplugs/huddle') return { revision: 1, settings: { hideCompleted: false } };
      if (path === '/cplugs/huddle/focus') return { focus: null, ok: true };
      return {};
    },
  };
});
vi.mock('../listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

import StatusList from './StatusList.svelte';
import { setLocale } from '../i18n/index.svelte';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';
import { closeTickConfirm } from '../../plugins/taskmanager/task-manager-tick-confirm.svelte';

setLocale('en');
cplugEnablement.enabled = { taskmanager: true };
let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver ??= class { observe(): void {} unobserve(): void {} disconnect(): void {} };
});
afterEach(() => { if (app) unmount(app); app = null; closeTickConfirm(); document.body.innerHTML = ''; });

describe('the approve key of the status list', () => {
  test('a review task with unticked checks shows its card in the list that asked', async () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    app = mount(StatusList, { target: host, props: { list: '1', kind: 'review' } });
    for (let i = 0; i < 12; i += 1) { await Promise.resolve(); await tick(); }
    flushSync();
    const key = host.querySelector<HTMLElement>('[data-task-manager-list-approve="8"]');
    expect(key).not.toBeNull();
    key!.click();
    for (let i = 0; i < 6; i += 1) { await Promise.resolve(); await tick(); }
    flushSync();
    expect(host.querySelector('[data-task-manager-tick-confirm="8"]')).not.toBeNull();
  });
});
