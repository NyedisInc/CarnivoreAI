/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const calls = vi.hoisted(() => [] as string[]);

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string) => {
      calls.push(path);
      if (path === '/cplugs/huddle/items/91') return { id: 91, list: '7', thread: [1, 2, 3].map((n) => ({ id: n, item_id: 91, author: 'claude', kind: 'info', text: `message ${n}`, answered: false, created_at: 1, seq: n })) };
      return {};
    },
  };
});

import { taskManagerPopout } from '../popout';
import OpenTask from './OpenTask.svelte';

const SLIM = { id: 91, list: '7', text: 'a task', title: 'a task', note: '', position: 1, created_by: 'claude', state: 'open', kind: '', revision: 1, created_seq: 1, seq: 1, deleted: false,
  status: 'open', section: 'open', unread: false, thread_slim: true, thread_count: 3, thread: [{ id: 3, item_id: 91, author: 'claude', kind: 'info', text: 'message 3', answered: false, created_at: 1, seq: 3 }] };

afterEach(() => { document.body.innerHTML = ''; calls.length = 0; });

describe('a pop-out window starts only its own part', () => {
  test('the single-task view asks for the task\'s whole thread', async () => {
    taskManagerPopout.start?.();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(OpenTask, { target, props: { item: SLIM as never } });
    flushSync();
    for (let i = 0; i < 6; i += 1) { await Promise.resolve(); await tick(); }
    expect(calls).toContain('/cplugs/huddle/items/91');
    unmount(app, { outro: false });
  });
});
