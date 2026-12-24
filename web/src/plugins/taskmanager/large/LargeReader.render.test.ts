/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const NOW = Math.floor(Date.now() / 1000);
const mk40 = () => Array.from({ length: 40 }, (_, i) => ({
  id: 1000 + i, item_id: 2871, author: i % 2 ? 'joe' : 'claude', author_key: i % 2 ? '' : 'owner-key', kind: 'info', text: `message number ${i}`, answered: false,
  created_at: NOW - 7200 + i * 60, seq: 1000 + i, unread: false,
}));
const scenario = { unread: false };
const mkNews = () => [...mk40().slice(0, 38), ...[0, 1, 2].map((i) => ({ ...mk40()[0]!, id: 2000 + i, seq: 2000 + i, text: `news ${i}`, created_at: NOW - 60 + i, unread: true }))];
const TASK = {
  id: 2871, list: '12', text: 'build the large view', title: 'the large view', note: '', position: 1, created_by: 'claude', state: 'waiting', kind: 'task',
  revision: 1, created_seq: 1, seq: 1, deleted: false, status: 'waiting', section: 'waiting', unread: false, created_at: NOW - 86_400,
  owner_session_key: 'owner-key', github_issue: 'https://github.com/example/repo/issues/3586',
  wait: { waiting_on: 'the staging install', kind: 'install', set_at: NOW - 600, expect_by: NOW + 3600, deadline: NOW + 7200, extended: 0, extend_reason: '', check_kind: '', check_result: '', status: 'active' },
};

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string) => {
      if (path === '/swarm/roster') return { agents: [] };
      if (path === '/cplugs/huddle') return { revision: 1, settings: { view: 'status', hideCompleted: false } };
      if (path === '/cplugs/huddle/focus') return { focus: null };
      if (path === '/cplugs/huddle/lists') return { cursor: 0, lists: [{ key: '12', name: 'Carnivore', project_id: 12, items: 1, open: 1, review: 0, questions: 0, claude_seq: 0 }] };
      if (path.startsWith('/cplugs/huddle/aggregate')) return { cursor: 0, groups: [{ list: '12', name: 'Carnivore', project_id: 12, revision: 1, groups: [], items: [TASK] }] };
      if (path === '/cplugs/huddle/items/2871') return scenario.unread ? { ...TASK, unread: true, thread: mkNews() } : { ...TASK, thread: mk40() };
      if (path === '/cplugs/huddle/items/2871/lineage') return { item_id: 2871, deleted: false, lineage: [{ id: 1, item: 2871, list: '12', at: NOW - 3000, from: 'open', to: 'waiting', by: 'claude', detail: null }] };
      if (path === '/cplugs/huddle/items/2871/actors') return { item_id: 2871, source_item_id: null, actors: [] };
      if (path === '/cplugs/huddle/items/2871/waits') return { item: 2871, waits: [], blockers: [] };
      if (path.startsWith('/crosstalk/task-items/2871/messages')) return { task_item: 2871, messages: [{ id: 'm-1', thread: 't-1', sender_name: 'Carnivore', receiver_name: 'Review Boards', created_at: NOW - 600, status: 'delivered', preview: 'staging build is live' }] };
      return {};
    },
  };
});
vi.mock('../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));
vi.mock('../../sdk/tab-flyout', () => ({ openTabFlyout: () => true, isTabFlyoutOpen: () => false }));

import { openTaskLargeView } from '../../sdk';
import { taskmanagerCplug } from '../index';
import LargeReader from './LargeReader.svelte';
import { largeView } from './large-view-state.svelte';
import { rail } from './rail/rail-state.svelte';
import { resetInspections } from '../task-manager-design/inspection.svelte';

let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ListingPush?: unknown }).ListingPush = { rows: () => [{ session_uuid: 'owner-key', label: 'chatc', session: { id: 'ses_1' } }], onChange: () => () => {} };
  taskmanagerCplug.start?.();
});
afterEach(() => {
  scenario.unread = false;
  rail.view = 'session';
  resetInspections();
  if (app) void unmount(app);
  app = null;
  document.body.innerHTML = '';
  largeView.id = 0;
});

async function settle(): Promise<void> {
  for (let i = 0; i < 20; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

describe('the large view reader', () => {
  test('the door opens task 2871: five facts, nine tabs and all 40 messages with no show read fold', async () => {
    expect(await openTaskLargeView('12', 2871)).toBeNull();
    expect(largeView.id).toBe(2871);
    app = mount(LargeReader, { target: document.body });
    await settle();

    const fact = (name: string): string => document.querySelector(`[data-fact="${name}"] dd`)?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    expect(fact('state')).toBe('waiting');
    expect(fact('owner')).toBe('chatc');
    expect(fact('wait')).toContain('the staging install');
    expect(fact('issue')).toBe('#3586');
    expect(fact('activity')).toContain('ago');

    const tabs = [...document.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent ?? '');
    expect(tabs).toHaveLength(9);
    expect(document.querySelector('.lv .oc-ptabs')?.classList.contains('oc-ptabs--compact')).toBe(true);
    for (const word of ['discussion', 'progress', 'boards and files', 'proof', 'blockers', 'sessions', 'crosstalk', 'history', 'links']) expect(tabs.some((tab) => tab.includes(word))).toBe(true);

    expect(document.querySelectorAll('article.tn-message')).toHaveLength(40);
    expect(document.body.textContent).not.toMatch(/show read \(/);
    expect(document.querySelector('[data-task-manager-earlier]')).toBeNull();
    expect(document.querySelector('[data-task-manager-jump-unread]')).toBeNull();
    expect(document.querySelector('[data-task-manager-new-line]')).toBeNull();
    expect(document.body.textContent).toContain('message number 0');
    expect(document.body.textContent).toContain('message number 39');

    const chat = document.querySelector('[data-task-manager-large-discussion] .tn-chat');
    expect(chat?.closest('.mk2-design[data-mk2-large]')).not.toBeNull();
  });

  test('the crosstalk tab lists the agents\' messages about the task, counted on the tab (#2946)', async () => {
    await openTaskLargeView('12', 2871);
    app = mount(LargeReader, { target: document.body });
    await settle();
    const tab = [...document.querySelectorAll<HTMLElement>('[role="tab"]')].find((el) => el.textContent?.includes('crosstalk'));
    expect(tab?.textContent).toContain('1');
    tab?.click();
    await settle();
    const row = document.querySelector('[data-task-manager-large-crosstalk] li');
    expect(row?.textContent).toContain('Carnivore');
    expect(row?.textContent).toContain('staging build is live');
  });

  test('an unread task: the whole thread, read lines dimmer, an "N unread" line before the first new one and a key that jumps to it', async () => {
    scenario.unread = true;
    await openTaskLargeView('12', 2871);
    app = mount(LargeReader, { target: document.body });
    await settle();

    expect(document.querySelector('[data-task-manager-earlier]')).toBeNull();
    expect(document.body.textContent).not.toMatch(/hide read|show read/);
    expect(document.querySelectorAll('article.tn-message')).toHaveLength(41);
    const line = document.querySelector('[data-task-manager-new-line]');
    expect(line?.textContent?.trim()).toBe('3 unread');
    expect(line?.nextElementSibling?.textContent).toContain('news 0');
    expect(document.querySelectorAll('article.tn-read')).toHaveLength(38);
    expect(document.querySelectorAll('article.tn-message:not(.tn-read)')).toHaveLength(3);

    const jump = document.querySelector<HTMLButtonElement>('[data-task-manager-jump-unread]');
    expect(jump?.textContent).toContain('jump to unread (3)');
    const scrolled: Element[] = [];
    Element.prototype.scrollIntoView = function scrollIntoView(this: Element): void { scrolled.push(this); }; // jsdom has no layout
    jump!.click();
    expect(scrolled).toEqual([line]);
  });

  test('the rail view lays the reader out: compact has a state pill and a meta column, state has the facts in a right column', async () => {
    scenario.unread = true;
    await openTaskLargeView('12', 2871);
    app = mount(LargeReader, { target: document.body });
    await settle();

    expect(document.querySelectorAll('[data-fact-group]')).toHaveLength(4);
    expect(document.querySelector('[data-fact="project"] dd')?.textContent).toBe('Carnivore');
    expect(document.querySelector('[data-task-manager-large-line]')?.textContent).toContain('Carnivore');
    expect(document.querySelector('.tn-meta')).toBeNull();

    rail.view = 'compact';
    await settle();
    expect(document.querySelector('[data-task-manager-large-state]')?.textContent?.trim()).toBe('waiting');
    expect(document.querySelectorAll('[data-fact-group]')).toHaveLength(0);
    expect(document.querySelector('[data-fact="owner"] dd')?.textContent).toBe('chatc');
    expect(document.querySelectorAll('.tn-meta').length).toBe(41);

    rail.view = 'state';
    await settle();
    expect(document.querySelector('[data-task-manager-large-side] [data-fact-group="who"]')).not.toBeNull();
    expect(document.querySelectorAll('[data-task-manager-large-side] [data-fact-group]')).toHaveLength(4);
    expect(document.querySelector('[data-task-manager-large-line]')?.textContent).toContain('waiting');
  });
});
