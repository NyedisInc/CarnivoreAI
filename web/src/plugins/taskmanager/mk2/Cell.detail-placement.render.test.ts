/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { metaFor } from '../../../opscenter/engine/meta';

const OPEN = (list: string) => ({
  id: 5, list, text: 'ship it', title: 'ship it', note: '', position: 5, created_by: 'joe', state: 'open', kind: 'task', revision: 1, created_seq: 5, seq: 5,
  deleted: false, thread: [], waited_on_by: [{ id: 9, title: 'Reprint' }],
});

vi.mock('../../sdk', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../sdk')>()),
  itemRecordGroups: (id: number) => (id === 5 ? [{ pluginId: 'handoffs', label: 'handoffs', records: [{ item_id: 5, title: 'mute-ci', state: 'ran', tone: 'ok' }] }] : []),
}));
vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string) => {
      if (path === '/swarm/roster') return { agents: [] };
      if (/^\/cplugs\/[a-z]+$/.test(path)) return { revision: 1, settings: { view: 'area', hideCompleted: false } };
      if (path.endsWith('/focus')) return { focus: null };
      if (path.endsWith('/lists')) return { cursor: 0, lists: [{ key: '7', name: 'Carnivore', project_id: 7, items: 1, open: 1, review: 0, questions: 0, claude_seq: 0, unread: 0 }] };
      if (path.includes('/aggregate')) return { cursor: 0, groups: [{ list: '7', name: 'Carnivore', project_id: 7, revision: 1, groups: [], items: [OPEN('7')] }] };
      const one = /\/lists\/(\d+)(?:\?.*)?$/.exec(path);
      if (one) return { list: one[1], revision: 1, cursor: 0, groups: [], items: [OPEN(one[1] as string)] };
      return {};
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
import { resetInspections } from '../task-manager-design/inspection.svelte';

cplugEnablement.enabled = { taskmanager: true };
const apps: Array<ReturnType<typeof mount>> = [];

afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
  resetInspections();
});

/** Settle the mocked reads. */
async function settle(): Promise<void> {
  for (let i = 0; i < 10; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

async function openTask(): Promise<[HTMLElement, HTMLElement]> {
  const host = document.createElement('div');
  document.body.appendChild(host);
  apps.push(mount(Mark2, { target: host, props: { width: 380, height: 600, meta: metaFor('task-manager-mk2'), instance: 'tm', scope: { sessionId: 'ses_1', rowId: 1, workingDir: '/x', projectId: 7 } } }));
  await settle();
  if (!host.querySelector('[data-task-manager-detail="5"]')) {
    (host.querySelector('[data-task-manager-toggle="5"]') as HTMLButtonElement).click();
    await settle();
  }
  return [host, host.querySelector('[data-task-manager-detail="5"]') as HTMLElement];
}

test('the records and the watched line are not drawn outside the tabs, and show in the details tab', async () => {
  const [, detail] = await openTask();
  const tabs = detail.querySelector('[data-task-manager-mk2-tabs]') as HTMLElement;
  const outside = (selector: string): Element[] => [...detail.querySelectorAll(selector)].filter((el) => !tabs.contains(el));
  expect(outside('[data-task-manager-records]')).toHaveLength(0);
  expect(outside('[data-task-manager-watched]')).toHaveLength(0);
  (detail.querySelector('[role="tab"][id$="-details"]') as HTMLButtonElement).click();
  await settle();
  const body = detail.querySelector('[data-task-manager-mk2-tab="details"]') as HTMLElement;
  expect(body.querySelector('[data-task-manager-records="handoffs"]')?.textContent).toContain('mute-ci');
  expect(body.querySelector('[data-task-manager-watched="5"]')?.textContent).toContain('Reprint');
});
