/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { metaFor } from '../../../opscenter/engine/meta';

const mk = (id: number, extra: Record<string, unknown>) => ({
  id, list: '7', text: `task ${id}`, title: `task ${id}`, note: '', position: id, created_by: 'joe', state: 'open', kind: 'task',
  revision: 1, created_seq: id, seq: id, deleted: false, thread: [], status: 'working', section: 'working', ...extra,
});
const ITEMS = () => [
  mk(31, { attached: { boards: 1, boards_new: 1, files: 2, files_new: 0 } }),
  mk(32, {}),
];

const wire = vi.hoisted(() => ({ writes: [] as string[], open: [] as Array<() => void> }));
vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: (path: string, init: RequestInit = {}) => {
      // A write that stays unanswered until the test ends: only the optimistic draw can move a task meanwhile.
      if (init.method === 'POST') { wire.writes.push(path); return new Promise((resolve) => { wire.open.push(() => resolve({})); }); }
      if (path === '/swarm/roster') return Promise.resolve({ agents: [] });
      const rest = path.replace(/^\/cplugs\/[a-z]+/, '');
      if (rest === '' && path.startsWith('/cplugs/')) return Promise.resolve({ revision: 1, settings: { view: 'status', hideCompleted: false } });
      if (rest === '/focus') return Promise.resolve({ focus: null });
      if (rest === '/lists') return Promise.resolve({ cursor: 0, lists: [{ key: '7', name: 'Carnivore', project_id: 7, items: 2, open: 2, review: 0, questions: 0, claude_seq: 0, unread: 1 }] });
      if (rest.startsWith('/aggregate')) return Promise.resolve({ cursor: 0, groups: [{ list: '7', name: 'Carnivore', project_id: 7, revision: 1, groups: [], items: ITEMS() }] });
      const one = /^\/lists\/(\d+)(?:\?.*)?$/.exec(rest);
      if (one) return Promise.resolve({ list: one[1], revision: 1, cursor: 0, groups: [], items: ITEMS() });
      return Promise.resolve({});
    },
  };
});
vi.mock('../../../opscenter/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../opscenter/api')>()),
  sessions: { data: [{ session_row_id: 1, project_id: 7, session: { id: 'ses_1', working_dir: '/x' } }] },
}));
vi.mock('../../../opscenter/lib/active-terminal', () => ({ activeTerminalSessionId: () => 'ses_1', activeTerminalSlot: () => 'terminal:@primary' }));
vi.mock('../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

import Mark2 from './Cell.svelte';
import { cplugEnablement } from '../../host/enablement.svelte';
import { clearViewFilter } from '../task-manager-view-filter.svelte';
import { resetInspections } from '../task-manager-design/inspection.svelte';
import { BASE_FIELDS_HOST } from '../task-manager-base-field';

cplugEnablement.enabled = { taskmanager: true };
const apps: Array<ReturnType<typeof mount>> = [];
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
  clearViewFilter();
  resetInspections();
  wire.writes.length = 0;
  for (const release of wire.open.splice(0)) release();
  try { localStorage.clear(); } catch { /* jsdom without storage */ }
});

/** Settle the mocked reads. */
async function settle(): Promise<void> {
  for (let i = 0; i < 10; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

/** Mount Mark II on project 7. Output: the host. */
async function draw(state: 'compact' | 'opened' | 'detailed' = 'opened'): Promise<HTMLElement> {
  localStorage.setItem('carnivore.core.task-manager-mk2.tm.task-state', JSON.stringify(state));
  const host = document.createElement('div');
  document.body.appendChild(host);
  const scope = { sessionId: 'ses_1', rowId: 1, workingDir: '/x', projectId: 7 };
  apps.push(mount(Mark2, { target: host, props: { width: 380, height: 600, meta: metaFor('task-manager-mk2'), instance: 'tm', scope } }));
  await settle();
  return host;
}


describe('the boards and files icons on a Mark II row', () => {
  for (const state of ['compact', 'opened'] as const) {
    test(`${state}: a task with attachments shows both icons, the board one lit, next to its title`, async () => {
      const host = await draw(state);
      const row = host.querySelector('[data-task-manager-row="31"]') as HTMLElement;
      const boards = row.querySelector('[data-task-manager-attach="boards"]') as HTMLElement;
      const files = row.querySelector('[data-task-manager-attach="files"]') as HTMLElement;
      expect(boards, 'no boards icon on the row').not.toBeNull();
      expect(files, 'no files icon on the row').not.toBeNull();
      expect(boards.hasAttribute('data-lit')).toBe(true);
      expect(files.hasAttribute('data-lit')).toBe(false);
      expect(row.querySelector('[data-task-manager-attach-n="files"]')?.textContent).toBe('2');
    });

    test(`${state}: a task with nothing attached draws no icon`, async () => {
      const host = await draw(state);
      expect(host.querySelector('[data-task-manager-row="32"] [data-task-manager-attach]')).toBeNull();
    });
  }
});
