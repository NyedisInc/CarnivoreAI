/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const server = vi.hoisted(() => ({ patches: [] as Record<string, unknown>[] }));

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (_path: string, init: RequestInit = {}) => {
      if (init.method !== 'PATCH') return {};
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      server.patches.push(body);
      if (body.confirm_open_questions !== true) {
        throw new real.ApiError('open questions', 409, 'open_questions', { detail: { code: 'open_questions', count: 1, detail: 'open questions' } });
      }
      return {};
    },
  };
});

import ChatCard from './ChatCard.svelte';
import TaskManagerTickConfirm from '../TaskManagerTickConfirm.svelte';
import { closeTickConfirm, tickConfirm } from '../task-manager-tick-confirm.svelte';
import { TICK_PLACE } from '../tick-place';
import type { ComponentProps } from 'svelte';

let apps: object[] = [];
afterEach(() => { apps.forEach((a) => unmount(a, { outro: false })); apps = []; closeTickConfirm(); server.patches.length = 0; document.body.innerHTML = ''; });

const item = { id: 5, list: 'agent:7', text: 'done', title: 'finished', note: '', position: 1, created_by: 'claude', state: 'open', kind: '',
               revision: 1, created_seq: 1, seq: 1, deleted: false, status: 'review', thread: [] } as unknown as ComponentProps<typeof ChatCard>['item'];

function mountCard(): void {
  document.body.innerHTML = '<div id="host"></div>';
  const context = new Map([[TICK_PLACE, 'place-chat']]);
  const target = document.getElementById('host') as HTMLElement;
  apps.push(mount(ChatCard, { target, context, props: { item: { ...item }, card: 'done', agentName: 'Loki' } }));
  apps.push(mount(TaskManagerTickConfirm, { target, context }));
  flushSync();
}

const approveButton = (): HTMLButtonElement => document.querySelector<HTMLButtonElement>('.hdc-card .oc-btn--confirm')!;

describe('the chat card approve button and the close guard', () => {
  test('a refused approve asks "close anyway?" and shows no error; confirm closes with the flag', async () => {
    mountCard();
    approveButton().click();
    await vi.waitFor(() => expect(tickConfirm.open).toBe(true));
    await tick(); flushSync();
    expect(tickConfirm.mode).toBe('questions');
    expect(document.querySelector('[data-task-manager-questions-ask]')!.textContent).toContain('1 open question');
    expect(server.patches).toEqual([{ approved: true, expected_revision: 1 }]);
    document.querySelector<HTMLElement>('[data-task-manager-tick-confirm-yes]')!.click();
    await vi.waitFor(() => expect(server.patches.length).toBe(2));
    expect(server.patches[1]).toMatchObject({ approved: true, confirm_open_questions: true });
  });

  test('cancel sends nothing more', async () => {
    mountCard();
    approveButton().click();
    await vi.waitFor(() => expect(tickConfirm.open).toBe(true));
    await tick(); flushSync();
    document.querySelector<HTMLElement>('[data-task-manager-tick-cancel]')!.click();
    flushSync();
    expect(server.patches).toHaveLength(1);
  });
});
