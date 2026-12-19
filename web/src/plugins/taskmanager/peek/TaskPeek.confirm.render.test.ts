/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const calls = vi.hoisted(() => [] as { path: string; method: string; body?: string }[]);
const approved = vi.hoisted(() => [] as number[]);
const mk = (id: number, status: string, state: string) => ({
  id, list: '7', text: `task ${id} words`, title: `task ${id} title`, note: '', position: id, created_by: 'claude', state, kind: '',
  revision: 1, created_seq: id, seq: id, deleted: false, status, section: status, thread: [], unread: false,
});

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { method?: string; body?: string }) => {
      calls.push({ path, method: init?.method ?? 'GET', body: init?.body });
      if (path === '/swarm/roster') return { agents: [] };
      if (path === '/cplugs/huddle') return { revision: 1, settings: { view: 'status', hideCompleted: false } };
      if (path === '/cplugs/huddle/focus') return { focus: null };
      if (path === '/cplugs/huddle/lists') return { cursor: 0, lists: [{ key: '7', name: 'Carnivore', project_id: 7, items: 2, open: 2, review: 0, questions: 0, claude_seq: 0 }] };
      if (path.startsWith('/cplugs/huddle/aggregate')) return { cursor: 0, groups: [{ list: '7', name: 'Carnivore', project_id: 7, revision: 1, groups: [], items: [mk(1, 'open', 'open'), mk(5, 'open', 'open'), mk(6, 'done', 'done')] }] };
      const one = new RegExp('^/cplugs/huddle/items/(\\d+)$').exec(path);
      if (one && !init?.method) return { ...mk(Number(one[1]), 'open', 'open'), thread: [] };
      return {};
    },
  };
});
vi.mock('../task-submit', async (importOriginal) => ({ ...(await importOriginal<typeof import('../task-submit')>()), approveNow: async (item: { id: number }) => { approved.push(item.id); return true; } }));
vi.mock('../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

import { noticeLine, setNotice } from '../ask/ask-notice.svelte';
import { closeActivePeek } from './peek-active';
import { clearPeekNotice } from './peek-notices.svelte';
import { peekItem } from './peek';
import { closeTickConfirm, confirmTick, tickConfirm, tickItem } from '../task-manager-tick-confirm.svelte';
import TaskManagerTickConfirm from '../TaskManagerTickConfirm.svelte';
import { TICK_PLACE } from '../tick-place';

beforeEach(() => { calls.length = 0; approved.length = 0; });
afterEach(() => { closeActivePeek(); closeTickConfirm(); document.body.innerHTML = ''; });

/** Let reads land and the pop-over redraw. Output: Promise<void>. */
async function settle(): Promise<void> {
  for (let i = 0; i < 14; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

async function open(id: number): Promise<HTMLElement> {
  await peekItem('7', id);
  await settle();
  return document.querySelector<HTMLElement>('[data-task-manager-peek]')!;
}

const cards = (): string[] => [...document.querySelectorAll('[data-task-manager-tick-confirm]')].map((c) => c.getAttribute('data-task-manager-tick-confirm') ?? '');

describe('finding A: the question ends with the pop-over that asked it', () => {
  test('tick task 1, click outside, open task 5: no card shows and Enter closes nothing (RED before: task 1\'s card showed over task 5)', async () => {
    const first = await open(1);
    first.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="1"]')!.click();
    await settle();
    expect(cards()).toEqual(['1']);
    closeActivePeek();
    await settle();
    expect(tickConfirm.open).toBe(false);
    const second = await open(5);
    expect(second.getAttribute('data-task-manager-peek')).toBe('5');
    expect(cards()).toEqual([]);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  test('a question asked in the pop-over is gone when the next task opens over it (the replaced pop-over)', async () => {
    const first = await open(1);
    first.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="1"]')!.click();
    await settle();
    expect(tickConfirm.open).toBe(true);
    await open(5);
    expect(tickConfirm.open).toBe(false);
    expect(cards()).toEqual([]);
  });
});

describe('a second card in the same widget starts a fresh hold', () => {
  test('a card for an open task, then a tick on an already done task: the second card stays', async () => {
    await open(1);
    closeActivePeek();
    await settle();
    const target = document.body.appendChild(document.createElement('div'));
    const surface = mount(TaskManagerTickConfirm, { target, context: new Map([[TICK_PLACE, 'row']]) });
    await tickItem(mk(1, 'open', 'open') as never, true, 'row');
    await settle();
    expect(target.querySelector('[data-task-manager-tick-confirm="1"]')).not.toBeNull();
    await tickItem(mk(6, 'done', 'done') as never, true, 'row');
    await settle();
    expect(tickConfirm.open).toBe(true);
    expect(target.querySelector('[data-task-manager-tick-confirm="6"]')).not.toBeNull();
    unmount(surface);
  });
});

describe('a pop-over opening ends an older card from a list row', () => {
  test('the row\'s card ends, and the pop-over\'s own card still comes up and confirms', async () => {
    const target = document.body.appendChild(document.createElement('div'));
    const row = mount(TaskManagerTickConfirm, { target, context: new Map([[TICK_PLACE, 'row']]) });
    await tickItem(mk(1, 'open', 'open') as never, true, 'row');
    await settle();
    expect(tickConfirm.open).toBe(true);
    const dialog = await open(5);
    expect(tickConfirm.open).toBe(false);
    dialog.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="5"]')!.click();
    await settle();
    expect(cards()).toEqual(['5']);
    document.querySelector<HTMLElement>('[data-task-manager-tick-confirm-yes]')!.click();
    await settle();
    expect(approved).toEqual([5]);
    unmount(row);
  });
});

describe('a card draws only in the place that asked, and a confirm acts on the task it names', () => {
  test('two widgets: the card of a tick in one never draws in the other', async () => {
    const surface = (which: string): ReturnType<typeof mount> => {
      const target = document.body.appendChild(document.createElement('div'));
      target.setAttribute('data-place', which);
      return mount(TaskManagerTickConfirm, { target, context: new Map([[TICK_PLACE, which]]) });
    };
    const a = surface('a');
    const b = surface('b');
    await settle();
    await tickItem(mk(1, 'open', 'open') as never, true, 'a');
    await settle();
    expect(document.querySelector('[data-place="a"] [data-task-manager-tick-confirm]')).not.toBeNull();
    expect(document.querySelector('[data-place="b"] [data-task-manager-tick-confirm]')).toBeNull();
    unmount(a);
    await settle();
    expect(tickConfirm.open).toBe(false);
    unmount(b);
  });

  test('a confirm that names another task than the question now holds does nothing', async () => {
    await tickItem(mk(5, 'open', 'open') as never, true);
    expect(await confirmTick(1)).toBe(false);
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
    expect(tickConfirm.open).toBe(true);
  });
});

describe('finding B: the card keeps the keyboard', () => {
  test('Escape closes the card first wherever focus is, the pop-over stays, and focus returns to the tick', async () => {
    const dialog = await open(1);
    const check = dialog.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="1"]')!;
    check.focus();
    check.click();
    await settle();
    expect(cards()).toEqual(['1']);
    const outside = dialog.querySelector<HTMLElement>('.mk2-reply textarea') ?? check;
    outside.focus();
    outside.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await settle();
    expect(cards()).toEqual([]);
    expect(document.querySelector('[data-task-manager-peek]')).not.toBeNull();
    expect(document.activeElement).toBe(check);
  });

  test('Tab stays in the card: from the last key it wraps to the first, and from outside it enters the card', async () => {
    const dialog = await open(1);
    const check = dialog.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="1"]')!;
    check.focus();
    check.click();
    await settle();
    const card = document.querySelector<HTMLElement>('[data-task-manager-tick-confirm]')!;
    const keys = [...card.querySelectorAll<HTMLElement>('button')];
    expect(card.contains(document.activeElement)).toBe(true);
    const press = (shiftKey = false): void => { (document.activeElement as HTMLElement).dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true })); };
    press();
    expect(document.activeElement).toBe(keys[0]);
    press(true);
    expect(document.activeElement).toBe(keys[keys.length - 1]);
    check.focus();
    press();
    expect(card.contains(document.activeElement)).toBe(true);
  });
});

describe('finding G: a notice belongs to its task', () => {
  test('a refusal that lands in task 1\'s pop-over shows there, not in task 5\'s, and opening task 5 does not wipe it (RED before: shown for every task, wiped at open)', async () => {
    const first = await open(1);
    setNotice('this task changed; read it again', 1);
    await settle();
    expect(first.querySelector('[data-task-manager-peek-notice]')?.textContent).toContain('changed');
    const second = await open(5);
    expect(second.querySelector('[data-task-manager-peek-notice]')).toBeNull();
    expect(noticeLine()).toBe('this task changed; read it again');
    const again = await open(1);
    expect(again.querySelector('[data-task-manager-peek-notice]')?.textContent).toContain('changed');
  });

  test('a refusal made by an action on ANOTHER task is not kept by the open pop-over (RED before: credited to whichever pop-over was open)', async () => {
    clearPeekNotice(1);
    const dialog = await open(1);
    setNotice('task 5 could not be moved', 5);
    await settle();
    expect(dialog.querySelector('[data-task-manager-peek-notice]')).toBeNull();
    setNotice('a sentence no task owns');
    await settle();
    expect(dialog.querySelector('[data-task-manager-peek-notice]')).toBeNull();
    setNotice('');
  });

  test('a sentence that was already on the line when a pop-over opened is not that task\'s', async () => {
    setNotice('an older refusal');
    const dialog = await open(5);
    expect(dialog.querySelector('[data-task-manager-peek-notice]')).toBeNull();
    setNotice('');
  });

  test('a close that is confirmed on the task ends its refusal', async () => {
    const dialog = await open(1);
    setNotice('could not do that', 1);
    await settle();
    expect(dialog.querySelector('[data-task-manager-peek-notice]')).not.toBeNull();
    dialog.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="1"]')!.click();
    await settle();
    document.querySelector<HTMLElement>('[data-task-manager-tick-confirm-yes]')!.click();
    await settle();
    expect(approved).toEqual([1]);
    expect(document.querySelector('[data-task-manager-peek-notice]')).toBeNull();
  });
});
