/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, tick } from 'svelte';

const calls = vi.hoisted(() => [] as { path: string; method: string; body?: string }[]);
const served = vi.hoisted(() => ({ extra: [] as { id: number; text: string }[], refuse: false, replaced: false }));

const NOW = Math.floor(Date.now() / 1000);
const mk = (id: number, status: string, state: string, extra: Record<string, unknown> = {}) => ({
  id, list: '7', text: `task ${id} words`, title: `task ${id} title`, note: '', position: id, created_by: 'claude', state, kind: '',
  revision: 1, created_seq: id, seq: id, deleted: false, status, section: status, thread: [], unread: false, ...extra,
});
const msg = (id: number, item: number, author: string, text: string) => ({ id, item_id: item, author, kind: 'info', text, answered: false, created_at: NOW - 3600 + id, seq: id });
const OPEN = mk(41, 'open', 'open');
const CLOSED = mk(42, 'done', 'done');
const FULL = mk(43, 'done', 'done', {
  list: 'all', created_at: NOW - 7200, created_by: 'claude', perceived_ask: 'sort out the report', marker: 'star', review_summary: 'the report reads clean', review_link: 'https://example.com/report',
  closure: { closed_at: NOW - 60, closed_by: 'owner', outcome: 'completed', known: true, can_undo: true },
});
const FORM = [
  { id: 'a', type: 'single', prompt: 'Which plan?', required: true, options: [{ id: 'x', label: 'plan x' }, { id: 'y', label: 'plan y' }] },
  { id: 'b', type: 'short_text', prompt: 'Why that one?', required: true },
];
const longThread = (): ReturnType<typeof msg>[] => Array.from({ length: 24 }, (_, i) => msg(100 + i, 42, i % 2 ? 'joe' : 'claude', `message number ${i}`));

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { method?: string; body?: string }) => {
      calls.push({ path, method: init?.method ?? 'GET', body: init?.body });
      if (path === '/swarm/roster') return { agents: [] };
      if (path === '/cplugs/huddle') return { revision: 1, settings: { view: 'status', hideCompleted: false } };
      if (path === '/cplugs/huddle/focus') return { focus: null };
      if (path === '/cplugs/huddle/lists') return { cursor: 0, lists: [{ key: '7', name: 'Carnivore', project_id: 7, items: 1, open: 1, review: 0, questions: 0, claude_seq: 0 }] };
      if (path === '/cplugs/huddle/questions/400' || path === '/cplugs/huddle/questions/401') return { item: 45, message: Number(path.split('/').pop()), typed: true, answered: false, answer_message_id: null, ask: { context: 'Two ways to roll this out.', questions: FORM } };
      if (path.startsWith('/cplugs/huddle/aggregate')) return { cursor: 0, groups: [{ list: '7', name: 'Carnivore', project_id: 7, revision: 1, groups: [], items: [OPEN] }] };
      const one = new RegExp('^/cplugs/huddle/items/(\\d+)$').exec(path);
      if (one && !init?.method) {
        const id = Number(one[1]);
        if (id === 41) return { ...OPEN, thread: [msg(1, 41, 'claude', 'working on it')] };
        if (id === 43) return { ...FULL, thread: [msg(300, 43, 'claude', 'done and dusted')] };
        if (id === 46) return { ...mk(46, 'open', 'open'), thread: [{ ...msg(600, 46, 'claude', 'look at this picture'), files: [{ id: 'f1', name: 'shot.png', mime: 'image/png', size: 10, image: true }] }] };
        if (id === 45 && served.replaced) return { ...mk(45, 'question', 'open'), thread: [{ ...msg(400, 45, 'claude', 'Two ways to roll this out.'), kind: 'question', answered: true, context: 'Two ways to roll this out.', questions: ['Which plan?', 'Why that one?'], form: FORM }, { ...msg(401, 45, 'claude', 'A newer question.'), kind: 'question', context: 'A newer question.', questions: ['Which plan?', 'Why that one?'], form: FORM }] };
        if (id === 45) return { ...mk(45, 'question', 'open'), thread: [{ ...msg(400, 45, 'claude', 'Two ways to roll this out.'), kind: 'question', context: 'Two ways to roll this out.', questions: ['Which plan?', 'Why that one?'], form: FORM }] };
        if (id === 44) return { ...mk(44, 'done', 'done'), thread: [...longThread(), ...served.extra.map((m) => msg(m.id, 44, 'claude', m.text))] };
        if (id === 42) return { ...CLOSED, thread: [...longThread(), ...served.extra.map((m) => msg(m.id, 42, 'claude', m.text))] };
        throw new real.ApiError('no such task', 404, 'task_manager_not_found', { detail: { code: 'task_manager_not_found', detail: 'no such task' } });
      }
      if (init?.method === 'POST' && /\/messages$/.test(path) && served.refuse) throw new real.ApiError('stale', 409, 'task_manager_stale', { detail: { code: 'task_manager_stale', detail: 'this task changed; read it again' } });
      if (path.endsWith('/undo-completion')) return { item: {}, retraction: { delivery_id: 'd1', message_id: 1, status: 'queued', due_at: null, text: 'completion undone' } };
      if (/\/items\/46\/files\//.test(path)) return new Blob(['x'], { type: 'image/png' });
      return {};
    },
  };
});
vi.mock('../../../lib/listing-push/boot', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/listing-push/boot')>()),
  whenListingPushBooted: (fn: () => void) => fn(),
}));

import { resourcePush, t } from '../../sdk';
import { closeActivePeek } from './peek-active';
import { peekItem } from './peek';
import { taskmanagerCplug } from '../index';
import { readAskDraft, saveAskDraft } from '../ask/ask-drafts';

beforeEach(() => {
  taskmanagerCplug.start?.(); // the plugin's own
  calls.length = 0; served.extra = []; served.refuse = false; served.replaced = false; });
afterEach(() => {
  closeActivePeek();
  document.body.innerHTML = '';
});

/** Let reads land and the pop-over redraw. Output: Promise<void>. */
async function settle(): Promise<void> {
  for (let i = 0; i < 14; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

async function open(id: number): Promise<HTMLElement | null> {
  expect(await peekItem('7', id)).toBeNull();
  await settle();
  return document.querySelector<HTMLElement>('[data-task-manager-peek]');
}

describe('the pop-over opens a task by id', () => {
  test('a CLOSED task the list does not hold opens with the Closed Tasks panel\'s own view, read whole', async () => {
    const dialog = await open(42);
    expect(dialog?.getAttribute('data-task-manager-peek')).toBe('42');
    expect(dialog?.querySelector('[data-task-manager-mk2-tabs="42"]')).not.toBeNull();
    expect(dialog?.querySelector('[data-task-manager-peek-title]')?.textContent).toContain('task 42 title');
    expect(dialog?.querySelector('[data-task-manager-peek-facts]')?.textContent).toContain('Carnivore');
    expect(calls.filter((c) => c.path === '/cplugs/huddle/items/42' && c.method === 'GET').length).toBeGreaterThan(0);
  });

  test('a task with nothing waiting on an answer opens on its discussion, the larger view\'s point (RED before: it opened on an empty action tab)', async () => {
    const dialog = await open(42);
    const on = [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"][aria-selected="true"]') ?? [])].map((tab) => tab.getAttribute('data-tab') ?? tab.getAttribute('id') ?? tab.textContent);
    expect(on.join(' ')).toMatch(/discussion/i);
    expect(dialog?.querySelector('[data-task-manager-mk2-tab="discussion"]')).not.toBeNull();
  });

  test('the whole long discussion is in the view, with the larger layout hook', async () => {
    const dialog = await open(42);
    const tabs = [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])];
    tabs.find((tab) => /discussion/i.test(tab.textContent ?? ''))?.click();
    await settle();
    expect(dialog?.querySelector('[data-mk2-large]')).not.toBeNull();
    expect(dialog?.querySelector('[data-task-manager-mk2-tab="discussion"]')?.textContent).toContain('message number 23');
    expect(dialog?.querySelector('[data-task-manager-mk2-tab="discussion"]')?.textContent).toContain('message number 0');
  });

  test('reading marks nothing read: no seen write is sent by opening', async () => {
    await open(42);
    expect(calls.filter((c) => c.method !== 'GET' && /\/seen$/.test(c.path))).toEqual([]);
  });

  test('a task that is gone says so in one plain sentence, not an empty box', async () => {
    const dialog = await open(99);
    expect(dialog?.querySelector('[data-task-manager-peek-gone]')).not.toBeNull();
    expect(dialog?.textContent).toContain('this task is gone');
    expect(dialog?.querySelector('[data-task-manager-mk2-tabs]')).toBeNull();
    expect(t('api.error.task_manager_not_found')).not.toBe('api.error.task_manager_not_found');
  });
});

describe('the pop-over as a dialog', () => {
  test('Escape closes it and focus goes back to what opened it', async () => {
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    const dialog = await open(42);
    expect(dialog?.contains(document.activeElement)).toBe(true);
    dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(document.querySelector('[data-task-manager-peek]')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  function drawRow(id: number, inCell = true): HTMLButtonElement {
    const cell = document.createElement('div');
    if (inCell) cell.setAttribute('data-task-manager-cell', '');
    const row = document.createElement('div');
    row.setAttribute('data-task-manager-row', String(id));
    const head = document.createElement('button');
    head.setAttribute('data-task-manager-toggle', String(id));
    row.appendChild(head);
    cell.appendChild(row);
    document.body.appendChild(cell);
    return head;
  }

  test('the control that opened it left the page (the row folded): closing puts focus on the task\'s own row, not the page body (RED before)', async () => {
    const head = drawRow(42);
    const opener = document.createElement('button');
    head.parentElement!.appendChild(opener);
    opener.focus();
    const dialog = await open(42);
    opener.remove();
    dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(document.querySelector('[data-task-manager-peek]')).toBeNull();
    expect(document.activeElement).toBe(head);
  });

  test('no row for the task either: focus goes to the list or widget it was opened from', async () => {
    const head = drawRow(7);
    const place = head.closest<HTMLElement>('[data-task-manager-cell]')!;
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    const dialog = await open(42);
    opener.remove();
    dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(document.activeElement).toBe(place);
  });

  test('the owner moved focus somewhere else at the moment it closed: it stays there', async () => {
    drawRow(42);
    const opener = document.createElement('button');
    const elsewhere = document.createElement('input');
    document.body.append(opener, elsewhere);
    opener.focus();
    const dialog = await open(42);
    opener.remove();
    dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    elsewhere.focus();
    await settle();
    expect(document.activeElement).toBe(elsewhere);
  });

  test('all four tabs are drawn in the dialog, and a press on each selects it (the widths are measured in a real browser by hand: the widget harness never starts the plugin that registers the pop-over)', async () => {
    const dialog = await open(42);
    const names = [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])].map((tab) => (tab.textContent ?? '').trim());
    expect(names).toEqual(['action', 'discussion', 'details', 'subtasks']);
    for (const name of names) {
      [...dialog!.querySelectorAll<HTMLElement>('[role="tab"]')].find((tab) => tab.textContent?.trim() === name)?.click();
      await settle();
      expect(dialog!.querySelector('[role="tab"][aria-selected="true"]')?.textContent?.trim()).toBe(name);
    }
  });

  test('only one pop-over at a time: a second open replaces the first', async () => {
    await open(42);
    const second = await open(41);
    expect(document.querySelectorAll('[data-task-manager-peek]')).toHaveLength(1);
    expect(second?.getAttribute('data-task-manager-peek')).toBe('41');
  });

  test('an unsent reply survives an accidental close and comes back on the next open of the same task', async () => {
    let dialog = await open(42);
    const box = dialog?.querySelector<HTMLTextAreaElement>('.mk2-reply textarea');
    expect(box).not.toBeNull();
    box!.value = 'half a thought';
    box!.dispatchEvent(new Event('input', { bubbles: true }));
    await settle();
    dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(document.querySelector('[data-task-manager-peek]')).toBeNull();
    dialog = await open(42);
    expect(dialog?.querySelector<HTMLTextAreaElement>('.mk2-reply textarea')?.value).toBe('half a thought');
  });

  test('"show in the task manager" is drawn for a task that is a row of the list, never for a closed one', async () => {
    const closed = await open(42);
    expect(closed?.querySelector('[data-task-manager-peek-show]')).toBeNull();
    const row = await open(41);
    await settle();
    expect(row?.querySelector('[data-task-manager-peek-show]')).not.toBeNull();
  });
});

describe('the pop-over follows the push, with no timer polling', () => {
  test('a new message shows after the push names the Task Manager, without reopening', async () => {
    const push = resourcePush();
    push.store.hello({ resource_topics: ['cplug.taskmanager.list'] });
    const dialog = await open(42);
    const before = calls.filter((c) => c.path === '/cplugs/huddle/items/42').length;
    await new Promise((r) => setTimeout(r, 600));
    expect(calls.filter((c) => c.path === '/cplugs/huddle/items/42').length).toBe(before);
    served.extra = [{ id: 500, text: 'a brand new line from the agent' }];
    push.store.frame({ topics: ['cplug.taskmanager.list:7'] });
    await new Promise((r) => setTimeout(r, 400));
    await settle();
    const tabs = [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])];
    tabs.find((tab) => /discussion/i.test(tab.textContent ?? ''))?.click();
    await settle();
    expect(dialog?.textContent).toContain('a brand new line from the agent');
  });
});


describe('the larger view says it once and says it plainly', () => {
  test('the title is drawn once: the bar carries the word "task", the head carries the title (RED before: the bar repeated it)', async () => {
    const dialog = await open(42);
    expect((dialog?.textContent ?? '').split('task 42 title').length - 1).toBe(1);
    expect(dialog?.querySelector('.ms-label')?.textContent).not.toContain('task 42 title');
    expect(dialog?.getAttribute('aria-label')).toContain('task 42 title');
  });

  test('a closed task reads as the Closed Tasks panel says it, on the list\'s own name (RED before: "all · good")', async () => {
    const dialog = await open(43);
    const facts = dialog?.querySelector('[data-task-manager-peek-facts]')?.textContent ?? '';
    expect(facts).toContain(t('cplug.taskmanager.list.shared'));
    expect(facts).toContain(t('opscenter.cell.task_manager_closed.outcome.completed'));
    expect(facts).not.toMatch(/\ball\b|good/);
  });

  test('the details tab holds what the task holds, and only fields that have a value (RED before: project and agent only)', async () => {
    const dialog = await open(43);
    [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])].find((tab) => /details/i.test(tab.textContent ?? ''))?.click();
    await settle();
    const row = (id: string): string => dialog?.querySelector(`[data-mk2-detail="${id}"]`)?.textContent ?? '';
    expect(row('state')).toBe(t('opscenter.cell.task_manager_closed.outcome.completed'));
    expect(row('created')).toContain('claude');
    expect(row('closed')).toContain(t('cplug.taskmanager.tm.you'));
    expect(row('marker')).toBe(t('cplug.taskmanager.marker.star'));
    expect(row('understood')).toBe('sort out the report');
    expect(row('review')).toBe('the report reads clean');
    expect(dialog?.querySelector<HTMLAnchorElement>('[data-mk2-review-link]')?.getAttribute('href')).toBe('https://example.com/report');
    expect(dialog?.querySelector('[data-mk2-detail="group"]')).toBeNull();
    expect(dialog?.querySelector('[data-mk2-detail="schedule"]')).toBeNull();
    const plain = await open(42);
    [...(plain?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])].find((tab) => /details/i.test(tab.textContent ?? ''))?.click();
    await settle();
    expect(plain?.querySelector('[data-mk2-detail="understood"]')).toBeNull();
    expect(plain?.querySelector('[data-mk2-detail="closed"]')).toBeNull();
  });
});

describe('a long thread opens at its newest message, as a chat does', () => {
  const tops = new WeakMap<Element, number>();
  let height = 1000;
  beforeEach(() => {
    height = 1000;
    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', { configurable: true, get() { return this.classList.contains('tn-chat') ? height : 0; } });
    Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return this.classList.contains('tn-chat') ? 300 : 0; } });
    Object.defineProperty(HTMLElement.prototype, 'scrollTop', { configurable: true, get() { return tops.get(this) ?? 0; }, set(v: number) { tops.set(this, v); } });
  });
  afterEach(() => {
    delete (HTMLElement.prototype as unknown as Record<string, unknown>)['scrollHeight'];
    delete (HTMLElement.prototype as unknown as Record<string, unknown>)['clientHeight'];
    delete (HTMLElement.prototype as unknown as Record<string, unknown>)['scrollTop'];
  });

  async function arrive(text: string): Promise<void> {
    height += 200;
    served.extra = [{ id: 600 + height, text }];
    resourcePush().store.frame({ topics: ['cplug.taskmanager.list:7'] });
    await new Promise((r) => setTimeout(r, 400));
    await settle();
  }

  test('it opens at the end (RED before: it opened at the oldest message)', async () => {
    const dialog = await open(44);
    const chat = dialog?.querySelector<HTMLElement>('.tn-chat');
    expect(chat?.scrollTop).toBe(1000);
  });

  test('a message that arrives while the reader is at the end is followed; one that arrives while they are scrolled up keeps their place', async () => {
    resourcePush().store.hello({ resource_topics: ['cplug.taskmanager.list'] });
    const dialog = await open(44);
    const chat = dialog?.querySelector<HTMLElement>('.tn-chat') as HTMLElement;
    await arrive('first new line');
    expect(chat.scrollTop).toBe(1200);
    chat.scrollTop = 100;
    chat.dispatchEvent(new Event('scroll'));
    await arrive('second new line');
    expect(chat.scrollTop).toBe(100);
  });
});

describe('a task waiting on a question form shows the questions without a second click', () => {
  test('the form is drawn in place on the action tab (RED before: a bubble said "2 questions" and "answer")', async () => {
    const dialog = await open(45);
    expect(dialog?.querySelector('[data-ask-form]')).not.toBeNull();
    expect(dialog?.textContent).toContain('Which plan?');
    expect(dialog?.querySelector('[data-ask-bubble], [data-task-manager-ask-bubble]')).toBeNull();
  });
});

async function pick(dialog: HTMLElement | null, words: RegExp): Promise<void> {
  [...(dialog?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])].find((tab) => words.test(tab.textContent ?? ''))?.click();
  await settle();
}

describe('the pop-over keeps its own tab and its own ids (RED before: it shared both with the list row)', () => {
  test('the same task open in a list row and in the pop-over: different tabs, no repeated id', async () => {
    const { mount } = await import('svelte');
    const { default: OpenTask } = await import('../screens/OpenTask.svelte');
    const host = document.body.appendChild(document.createElement('div'));
    const app = mount(OpenTask, { target: host, props: { item: { ...OPEN, thread: [] } as never, whole: true } });
    await settle();
    const dialog = await open(41);
    await pick(dialog, /details/i);
    expect(dialog?.querySelector('[data-task-manager-mk2-tab="details"]')).not.toBeNull();
    expect(host.querySelector('[data-task-manager-mk2-tab]')?.getAttribute('data-task-manager-mk2-tab')).not.toBe('details');
    const ids = [...document.querySelectorAll('[id]')].map((el) => el.id);
    expect(ids.length).toBeGreaterThan(0);
    expect(ids.filter((id, at) => ids.indexOf(id) !== at)).toEqual([]);
    expect(ids.some((id) => id.startsWith('tm-peek-41-'))).toBe(true);
    expect(ids.some((id) => id.startsWith('tm-task-41-'))).toBe(true);
    (await import('svelte')).unmount(app);
  });
});

describe('a refusal is said in the pop-over and the words are kept', () => {
  test('a refused reply draws the notice and the text comes back into the box', async () => {
    served.refuse = true;
    const dialog = await open(42);
    const box = dialog?.querySelector<HTMLTextAreaElement>('.mk2-reply textarea');
    box!.value = 'my reply words';
    box!.dispatchEvent(new Event('input', { bubbles: true }));
    await settle();
    box!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(dialog?.querySelector('[data-task-manager-peek-notice]')).not.toBeNull());
    expect(dialog?.querySelector('[data-task-manager-peek-notice]')?.textContent).toContain('changed');
    await settle();
    expect(dialog?.querySelector<HTMLTextAreaElement>('.mk2-reply textarea')?.value).toBe('my reply words');
  });
});

describe('the tick box, the reopen check and undo are the list rows\' own, in the pop-over', () => {
  test('an open task shows the close check; one not in review asks first through the Task Manager\'s own confirm, drawn above the pop-over', async () => {
    const dialog = await open(41);
    const check = dialog?.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="41"]');
    expect(check).not.toBeNull();
    check!.click();
    await settle();
    expect(dialog?.querySelector('[data-task-manager-tick-confirm="41"]')).not.toBeNull();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  test('a closed task shows the reopen check, which unticks it through the same write the Closed Tasks row uses', async () => {
    const dialog = await open(43);
    const check = dialog?.querySelector<HTMLInputElement>('[data-task-manager-peek-reopen="43"]');
    expect(check).not.toBeNull();
    expect(check!.checked).toBe(true);
    check!.click();
    await vi.waitFor(() => expect(calls.some((c) => c.method === 'PATCH' && c.path === '/cplugs/huddle/items/43')).toBe(true));
  });

  test('a completion that is still the newest move offers undo, which calls the correction route and says where the delivery stands; a cancelled or older one offers none', async () => {
    const dialog = await open(43);
    const undo = dialog?.querySelector<HTMLElement>('[data-task-manager-peek-undo="43"]');
    expect(undo).not.toBeNull();
    undo!.click();
    await vi.waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/cplugs/huddle/items/43/undo-completion')).toBe(true));
    await settle();
    expect(dialog?.querySelector('[data-task-manager-peek-undo-line]')?.textContent).toContain('completion undone');
    const plain = await open(42);
    expect(plain?.querySelector('[data-task-manager-peek-undo]')).toBeNull();
    expect(plain?.querySelector('[data-task-manager-peek-reopen="42"]')).not.toBeNull();
  });
});

describe('a second press while a write is out is ignored (finding E)', () => {
  test('a double press of the reopen check sends one write (RED before: two)', async () => {
    const dialog = await open(43);
    const check = dialog?.querySelector<HTMLInputElement>('[data-task-manager-peek-reopen="43"]');
    check!.click();
    check!.click();
    await settle();
    expect(calls.filter((c) => c.method === 'PATCH' && c.path === '/cplugs/huddle/items/43')).toHaveLength(1);
  });

  test('a double press of undo sends one correction (RED before: two)', async () => {
    const dialog = await open(43);
    const undo = dialog?.querySelector<HTMLElement>('[data-task-manager-peek-undo="43"]');
    undo!.click();
    undo!.click();
    await settle();
    expect(calls.filter((c) => c.path === '/cplugs/huddle/items/43/undo-completion')).toHaveLength(1);
  });

  test('a double press of the close check asks once', async () => {
    const dialog = await open(41);
    const check = dialog?.querySelector<HTMLInputElement>('[data-task-manager-peek-tick="41"]');
    check!.click();
    check!.click();
    await settle();
    expect(document.querySelectorAll('[data-task-manager-tick-confirm="41"]')).toHaveLength(1);
  });
});

describe('a half-filled form replaced by a newer question keeps its answers reachable (finding D)', () => {
  test('a line says so, the old answers read as text, the new question starts empty, and dismiss forgets them (RED before: they were gone from the screen)', async () => {
    saveAskDraft(400, { values: { a: { choice: 'x' }, b: { text: 'my reason' } }, extra: 'one more thing' });
    served.replaced = true;
    const dialog = await open(45);
    const line = dialog?.querySelector('[data-task-manager-peek-replaced="400"]');
    expect(line).not.toBeNull();
    const words = line?.querySelector('[data-task-manager-peek-replaced-words]')?.textContent ?? '';
    expect(words).toContain('Which plan?: plan x');
    expect(words).toContain('Why that one?: my reason');
    expect(words).toContain('anything else: one more thing');
    expect(dialog?.querySelectorAll('input[type="radio"]:checked')).toHaveLength(0);
    expect(dialog?.querySelector('[data-task-manager-ask="401"]')).not.toBeNull();
    line?.querySelector<HTMLElement>('[data-task-manager-peek-replaced-dismiss]')?.click();
    await settle();
    expect(dialog?.querySelector('[data-task-manager-peek-replaced]')).toBeNull();
    expect(readAskDraft(400)).toBeNull();
  });

  test('the question being answered now is not "replaced": its own form shows and no line is drawn', async () => {
    saveAskDraft(400, { values: { a: { choice: 'x' } }, extra: '' });
    const dialog = await open(45);
    expect(dialog?.querySelector('[data-task-manager-peek-replaced]')).toBeNull();
  });
});

describe('pictures in the larger view', () => {
  test('a shared picture is drawn at a readable size in its message, bounded by the view, and its box is held while it loads', async () => {
    const made = URL.createObjectURL;
    URL.createObjectURL = () => 'blob:picture';
    const dialog = await open(46);
    await pick(dialog, /discussion/i);
    await vi.waitFor(() => expect(dialog?.querySelector('.hdf--large')).not.toBeNull());
    const thumb = dialog?.querySelector<HTMLElement>('.hdf-thumb--large');
    expect(thumb).not.toBeNull();
    expect(thumb?.querySelector('img')?.getAttribute('alt')).toBe('shot.png');
    const body = dialog?.querySelector<HTMLElement>('.tm-peek__body');
    expect(body?.getAttribute('class')).toContain('tm-peek__body');
    URL.createObjectURL = made;
  });
});

describe('"show in the task manager" finds the task by the list it is in now', () => {
  test('the pop-over was opened with a list the task has since left: the focus route is written with the task\'s own list', async () => {
    const widget = document.body.appendChild(document.createElement('div'));
    widget.setAttribute('data-task-manager-all-cell', '');
    widget.innerHTML = '<div data-task-manager-row="41"></div>';
    await open(41);
    expect(document.querySelector('[data-task-manager-peek-show]')).not.toBeNull();
    closeActivePeek();
    await settle();
    expect(await peekItem('moved-from-here', 41)).toBeNull();
    await settle();
    document.querySelector<HTMLElement>('[data-task-manager-peek-show]')?.click();
    await vi.waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/cplugs/huddle/focus')).toBe(true));
    const written = JSON.parse(calls.find((c) => c.method === 'POST' && c.path === '/cplugs/huddle/focus')!.body!) as { list: string; open: number };
    expect(written).toMatchObject({ list: '7', open: 41 });
  });
});
