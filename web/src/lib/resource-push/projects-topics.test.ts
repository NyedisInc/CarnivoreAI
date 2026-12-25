/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { mount, unmount } from 'svelte';

const gets: string[] = [];
vi.mock('../../opscenter/api/auth.svelte', async (original) => ({
  ...(await original<Record<string, unknown>>()),
  authFetch: async (path: string) => {
    gets.push(path.split('?')[0]!);
    if (path === '/projects' || path.startsWith('/sessions/list') || path === '/sessions/records') return [];
    return { groups: [], projects: [], replicas: [], sessions: [], next_offset: null, pack_state: 'home', by_session: {} };
  },
}));

import { auth } from '../../opscenter/api/auth.svelte';
import { projects } from '../../opscenter/api/projects.svelte';
import { DataMonitor } from '../sessions-page/sessions-data-monitor.svelte';
import { SessionsData, defaultReaders } from '../sessions-page/sessions-data.svelte';
import { historyApi } from '../projects-shared/history-api';
import ProjectReplicas from '../pack-transport/ProjectReplicas.svelte';
import { resourcePush } from './boot';

const settle = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 30));

async function readsAfter(topic: string, path: string): Promise<number> {
  gets.length = 0;
  resourcePush().store.frame({ topics: [topic] });
  await settle();
  return gets.filter((p) => p === path).length;
}

beforeEach(() => {
  auth.state = 'signed-in';
  resourcePush().store.hello({ resource_topics: ['projects'] });
});
afterEach(() => resourcePush().store.closed());

describe('a last worked time moved', () => {
  const lists: [string, string, () => () => void][] = [
    ['the project list', '/projects', () => { void projects.refresh(true); return () => projects.stop(); }],
    ['the sessions page', '/projects/history', () => { const d = new SessionsData(historyApi, defaultReaders, 'none', 'none'); d.start(); return () => d.stop(); }],
    ['the sessions page data view', '/sessions/data', () => { const d = new DataMonitor(); d.start(); return () => d.stop(); }],
  ];
  test.each(lists)('%s reads again on both names', async (_name, path, start) => {
    const stop = start();
    await settle();
    expect(await readsAfter('projects:work', path)).toBeGreaterThan(0);
    expect(await readsAfter('projects', path)).toBeGreaterThan(0);
    stop();
  });

  test('the replicas page of the project pack window reads again on a real change only', async () => {
    const view = mount(ProjectReplicas, { target: document.body, props: { name: 'notes' } });
    await settle();
    expect(await readsAfter('projects:work', '/projects/notes/replicas')).toBe(0);
    expect(await readsAfter('projects', '/projects/notes/replicas')).toBe(1);
    await unmount(view);
  });
});
