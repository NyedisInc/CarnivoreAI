/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const NOW = Math.floor(Date.now() / 1000);
const task = (id: number, over: Record<string, unknown>) => ({
  id, list: '12', text: `text ${id}`, title: `task ${id}`, note: '', position: id, created_by: 'claude', state: 'open', kind: 'task', revision: 1, created_seq: id, seq: id,
  deleted: false, status: 'open', section: 'open', unread: false, needs_you: false, created_at: NOW - 9000, updated_at: NOW - 100, ...over,
});
const LIVE = [
  task(101, { title: 'alpha board task', updated_at: NOW - 100, attached: { boards: 1, boards_new: 1, files: 0, files_new: 0 } }),
  task(102, { title: 'nightly sweep', status: 'scheduled', updated_at: NOW - 500, start_trigger: { kind: 'at', fire_at: NOW + 2 * 86_400, fired_at: null, last_error: null } }),
  task(103, { title: 'zeta working task', status: 'working', state: 'working', updated_at: NOW - 50 }),
];
const VIEWED_POSTS: unknown[] = [];
const ATTACH = {
  item: 101, attached: { boards: 1, boards_new: 1, files: 1, files_new: 0 },
  entries: [
    { kind: 'board', ref: 'plan@r2', name: 'the plan', message_id: 5, at: NOW - 60, author: 'claude', viewed: false, viewed_at: null, slug: 'plan', revision: 'r2' },
    { kind: 'file', ref: 'abcd1234', name: 'notes.txt', message_id: 4, at: NOW - 120, author: 'joe', viewed: true, viewed_at: NOW - 10, file_id: 'abcd1234' },
  ],
};
const SLIPPED = [task(104, { title: 'closed thin review', status: 'done', state: 'done', updated_at: NOW - 1000, slipped: ['thin_review'] })];

vi.mock('../../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { body?: string }) => {
      if (path === '/cplugs/huddle/viewed') { VIEWED_POSTS.push(JSON.parse(init?.body ?? 'null')); return {}; }
      if (path === '/cplugs/huddle/items/101/attachments') return ATTACH;
      if (path === '/swarm/roster') return { agents: [] };
      if (path === '/cplugs/huddle') return { revision: 1, settings: { view: 'status', hideCompleted: false } };
      if (path === '/cplugs/huddle/focus') return { focus: null };
      if (path === '/cplugs/huddle/lists') return { cursor: 0, lists: [{ key: '12', name: 'Carnivore', project_id: 12, items: 3, open: 3, review: 0, questions: 0, claude_seq: 0 }] };
      if (path.startsWith('/cplugs/huddle/aggregate')) return { cursor: 0, groups: [{ list: '12', name: 'Carnivore', project_id: 12, revision: 1, groups: [], items: LIVE }] };
      if (path.startsWith('/cplugs/huddle/slipped')) return { items: SLIPPED };
      return {};
    },
  };
});
vi.mock('../../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

import { taskmanagerCplug } from '../../index';
import LargeRail from '../LargeRail.svelte';
import { largeView } from '../large-view-state.svelte';
import { rail } from './rail-state.svelte';
import ReaderAttach from '../ReaderAttach.svelte';

let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ListingPush?: unknown }).ListingPush = { rows: () => [], onChange: () => () => {} };
  taskmanagerCplug.start?.();
});
afterEach(() => {
  Object.assign(rail, { view: 'session', folded: [], sort: 'activity', slipped: false, needsYou: false, unread: false, statuses: [], query: '' });
  if (app) void unmount(app);
  app = null;
  document.body.innerHTML = '';
});

async function settle(): Promise<void> {
  for (let i = 0; i < 20; i += 1) { await Promise.resolve(); await tick(); }
  await new Promise((resolve) => setTimeout(resolve, 300));
  for (let i = 0; i < 10; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

const rowIds = (): number[] => [...document.querySelectorAll('[data-task-manager-large-row]')].map((el) => Number(el.getAttribute('data-task-manager-large-row')));

describe('the large view rail', () => {
  test('a scheduled row shows its next run, the slipped chip narrows the list, a sort reorders it, a lit board icon shows', async () => {
    app = mount(LargeRail, { target: document.body });
    await settle();

    expect(rowIds()).toEqual([103, 101, 102]);
    expect(largeView.id).toBe(103);
    const scheduled = document.querySelector('[data-task-manager-large-row="102"]');
    expect(scheduled?.getAttribute('title')).toContain('next run');
    expect(document.querySelector('[data-task-manager-large-row="101"]')?.getAttribute('title') ?? '').not.toContain('next run');
    expect(document.querySelector('[data-task-manager-attach="boards"][data-task-manager-attach-for="101"][data-lit]')).not.toBeNull();

    document.querySelector<HTMLElement>('[data-task-manager-large-menu-key]')!.click();
    await settle();
    const sort = document.querySelector<HTMLSelectElement>('[data-task-manager-large-sort]');
    sort!.value = 'oldest';
    sort!.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(rowIds()).toEqual([102, 101, 103]);

    document.querySelector<HTMLElement>('[data-task-manager-large-chip="slipped"]')!.click();
    await settle();
    expect(rowIds()).toEqual([104]);
  });

  test('four chips on one line, the view switches the tree, and a shut fold hides its tasks and keeps its count', async () => {
    app = mount(LargeRail, { target: document.body });
    await settle();

    const chips = [...document.querySelectorAll('[data-task-manager-large-chip]')].map((el) => el.getAttribute('data-task-manager-large-chip'));
    expect(chips).toEqual(['needs_you', 'unread', 'slipped', 'scheduled']);
    expect(document.querySelector('[data-task-manager-large-status]')).toBeNull();

    const folds = (): string[] => [...document.querySelectorAll('[data-task-manager-large-fold]')].map((el) => el.getAttribute('data-task-manager-large-fold') ?? '');
    expect(folds()).toEqual(['p:12', 's:12:']);

    const view = document.querySelector<HTMLSelectElement>('[data-task-manager-large-view]')!;
    view.value = 'state';
    view.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(folds()).toEqual(['p:12', 't:12:working', 't:12:open', 't:12:scheduled']);
    expect(document.querySelector('[data-task-manager-large-fold="t:12:working"]')?.textContent?.trim()).toMatch(/^working\b/);
    expect(rowIds()).toEqual([103, 101, 102]);

    view.value = 'compact';
    view.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(folds()).toEqual(['p:12']);

    document.querySelector<HTMLElement>('[data-task-manager-large-fold="p:12"]')!.click();
    await settle();
    expect(rowIds()).toEqual([]);
    expect(document.querySelector('[data-task-manager-large-fold="p:12"]')?.textContent).toContain('3');
    document.querySelector<HTMLElement>('[data-task-manager-large-fold="p:12"]')!.click();
    await settle();
    expect(rowIds()).toEqual([103, 101, 102]);
  });

  test('the boards and files tab lists lit and quiet entries, and opening a lit one marks it viewed', async () => {
    app = mount(ReaderAttach, { target: document.body, props: { item: { id: 101, thread: [] }, onJump: () => {} } });
    await settle();
    const entry = (ref: string): Element | null => document.querySelector(`[data-task-manager-attach-entry="${ref}"]`);
    expect(entry('plan@r2')?.hasAttribute('data-lit')).toBe(true);
    expect(entry('abcd1234')?.hasAttribute('data-lit')).toBe(false);

    document.querySelector<HTMLElement>('[data-task-manager-attach-open="plan@r2"]')!.click();
    await settle();
    expect(entry('plan@r2')?.hasAttribute('data-lit')).toBe(false);
    expect(VIEWED_POSTS).toContainEqual({ kind: 'board', ref: 'plan@r2' });
  });
});
