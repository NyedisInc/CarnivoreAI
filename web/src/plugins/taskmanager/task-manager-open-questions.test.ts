/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const mk = (id: number, extra: Record<string, unknown> = {}) => ({
  id, list: 'all', text: `item ${id}`, note: '', position: id, created_by: 'claude', state: 'open', kind: '',
  number: null, revision: 3, created_seq: id, seq: id, deleted: false, thread: [], unread: false, group: null, status: 'review', section: 'review', ...extra,
});

const server = vi.hoisted(() => ({ patches: [] as Record<string, unknown>[], openQuestions: 2 }));

vi.mock('../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init: RequestInit = {}) => {
      if (init.method !== 'PATCH') return {};
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      server.patches.push(body);
      if (server.openQuestions && body.confirm_open_questions !== true) {
        const detail = { code: 'open_questions', count: server.openQuestions, detail: 'open questions' };
        throw new real.ApiError('open questions', 409, 'open_questions', { detail });
      }
      return {};
    },
  };
});

import { closeTickConfirm, tickConfirm, tickItem } from './task-manager-tick-confirm.svelte';
import TaskManagerTickConfirm from './TaskManagerTickConfirm.svelte';

let app: ReturnType<typeof mount> | null = null;
afterEach(() => { if (app) unmount(app); app = null; closeTickConfirm(); server.patches.length = 0; server.openQuestions = 2; document.body.innerHTML = ''; });

async function mountDialog(): Promise<void> {
  app = mount(TaskManagerTickConfirm, { target: document.body });
  await tick();
}

describe('the close guard', () => {
  test('a refused close asks "N open questions: close anyway?" and shows no error', async () => {
    await mountDialog();
    expect(await tickItem(mk(1) as never, true)).toBe(false);
    await tick(); await tick(); flushSync();
    expect(server.patches[0]).toEqual({ approved: true, expected_revision: 3 });
    expect(tickConfirm.mode).toBe('questions');
    expect(document.querySelector('[data-task-manager-questions-ask]')!.textContent).toContain('2 open questions');
    expect(document.body.textContent).not.toContain('refused');
  });

  test('cancel closes nothing', async () => {
    await mountDialog();
    await tickItem(mk(2) as never, true);
    await tick(); await tick(); flushSync();
    document.querySelector<HTMLElement>('[data-task-manager-tick-cancel]')!.click();
    flushSync();
    expect(document.querySelector('[data-task-manager-tick-confirm]')).toBeNull();
    expect(server.patches).toHaveLength(1);
  });

  test('close anyway sends the confirm flag', async () => {
    server.openQuestions = 1;
    await mountDialog();
    await tickItem(mk(3) as never, true);
    await tick(); await tick(); flushSync();
    expect(document.querySelector('[data-task-manager-questions-ask]')!.textContent).toContain('1 open question:');
    document.querySelector<HTMLElement>('[data-task-manager-tick-confirm-yes]')!.click();
    await tick(); await tick();
    expect(server.patches).toHaveLength(2);
    expect(server.patches[1]).toMatchObject({ approved: true, confirm_open_questions: true });
  });

  test('an item with no open question closes with one write and no dialog', async () => {
    server.openQuestions = 0;
    await mountDialog();
    await tickItem(mk(4) as never, true);
    await tick(); flushSync();
    expect(tickConfirm.open).toBe(false);
    expect(server.patches).toHaveLength(1);
  });
});
