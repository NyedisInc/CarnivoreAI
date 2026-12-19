/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

const RULE = { question: 'q1', choice: 'until' };
const ASK = {
  item: 1, message: 10, typed: true, answered: false, answer_message_id: null,
  ask: { context: '', questions: [
    { id: 'q1', type: 'single', prompt: 'what now?', required: true, options: [
      { id: 'handle', label: "i'll handle it" }, { id: 'drop', label: 'drop it' }, { id: 'check', label: 'check it now' }, { id: 'until', label: 'give it until...' }] },
    { id: 'q2', type: 'datetime', prompt: 'until when? (only for give it until)', required: false, required_when: RULE, future: true },
  ] },
};
const server = vi.hoisted(() => ({ refuse: '' as string, calls: [] as { path: string; body: unknown }[] }));

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { body?: string }) => {
      server.calls.push({ path, body: init?.body ? JSON.parse(init.body) : null });
      if (path.endsWith('/questions/10')) return ASK;
      if (path.endsWith('/questions/10/answer')) {
        if (server.refuse) {
          const detail = { code: 'task_manager_invalid', detail: `question q2: ${server.refuse}`, question: { id: 'q2', rule: 'time_past', item: 1 } };
          throw new real.ApiError(detail.detail, 400, null, { detail });
        }
        return { item: {}, message: { id: 11 } };
      }
      if (path.endsWith('/send')) return { results: [{ list: 'all', status: 'sent' }] };
      if (path.endsWith('/focus')) return { focus: null };
      if (path.endsWith('/lists')) return { cursor: 0, lists: [] };
      return { revision: 1, settings: { hideCompleted: false, view: 'status', density: 'normal' } };
    },
  };
});

import { cplugEnablement } from '../../host/enablement.svelte';
import { entries } from '../../../lib/outbox/outbox';
import { resetStore } from '../../../lib/outbox/outbox-store';
import TaskManagerAskForm from './TaskManagerAskForm.svelte';

cplugEnablement.enabled = { taskmanager: true };
let app: ReturnType<typeof mount> | null = null;

async function settle(): Promise<void> {
  for (let i = 0; i < 12; i += 1) { await Promise.resolve(); await tick(); }
  flushSync();
}

async function open(closed = vi.fn()): Promise<HTMLElement> {
  const host = document.createElement('div');
  document.body.appendChild(host);
  app = mount(TaskManagerAskForm, { target: host, props: { messageId: 10, mode: 'panel', onClose: closed } });
  await settle();
  return host;
}

const sel = <T extends HTMLElement>(css: string): T | null => document.querySelector<T>(css);
const submit = (): HTMLButtonElement => sel<HTMLButtonElement>('[data-ask-submit]')!;
const label = (): string => submit().getAttribute('aria-label') ?? '';
async function pick(id: string): Promise<void> {
  const pills = [...document.querySelectorAll<HTMLElement>('[data-qid="q1"] [role="radio"], [data-qid="q1"] button')];
  const labels: Record<string, string> = { handle: "i'll handle it", drop: 'drop it', check: 'check it now', until: 'give it until...' };
  pills.find((p) => p.textContent?.includes(labels[id] ?? '#'))!.click();
  await settle();
}
async function typeTime(local: string): Promise<void> {
  const field = sel<HTMLInputElement>('[data-ask-field="q2"]')!;
  field.value = local;
  field.dispatchEvent(new Event('input', { bubbles: true }));
  await settle();
}
function local(hours: number): string {
  const at = new Date(Date.now() + hours * 3_600_000);
  const p = (n: number): string => String(n).padStart(2, '0');
  return `${at.getFullYear()}-${p(at.getMonth() + 1)}-${p(at.getDate())}T${p(at.getHours())}:${p(at.getMinutes())}`;
}
const answerCall = (): { answers: Record<string, Record<string, unknown>> } | undefined =>
  server.calls.find((c) => c.path.endsWith('/answer'))?.body as { answers: Record<string, Record<string, unknown>> } | undefined;

beforeEach(() => {
  server.calls.length = 0;
  server.refuse = '';
  globalThis.localStorage?.clear();
  resetStore();
});
afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
});

describe('the time box of the stuck-wait question', () => {
  test('is drawn only while "give it until" is picked, and the other three answers submit at once with no time', async () => {
    await open();
    expect(sel('[data-ask-field="q2"]')).toBeNull();
    for (const id of ['handle', 'drop', 'check']) {
      await pick(id);
      expect(sel('[data-ask-field="q2"]')).toBeNull();
      expect(submit().disabled).toBe(false);
    }
    await pick('until');
    expect(sel('[data-ask-field="q2"]')).not.toBeNull();
  });

  test('a time typed first is kept when the pick is toggled away and back, and is not sent for the other answer', async () => {
    await open();
    await pick('until');
    await typeTime(local(48));
    const typed = sel<HTMLInputElement>('[data-ask-field="q2"]')!.value;
    await pick('handle');
    expect(sel('[data-ask-field="q2"]')).toBeNull();
    await pick('until');
    expect(sel<HTMLInputElement>('[data-ask-field="q2"]')!.value).toBe(typed);
    await pick('drop');
    submit().click();
    await settle();
    expect(answerCall()?.answers).toEqual({ q1: { choice: 'drop' } });
  });

  test('submit is disabled with its reason as the label until a full time in the future is picked', async () => {
    await open();
    await pick('until');
    expect(submit().disabled).toBe(true);
    expect(label()).toBe('pick a time');
    await typeTime(local(-2));
    expect(submit().disabled).toBe(true);
    expect(label()).toBe('pick a later time');
    expect(sel('[data-ask-when-note]')?.textContent).toContain('passed');
    await typeTime(local(5));
    expect(submit().disabled).toBe(false);
    expect(sel('[data-ask-when-note]')).toBeNull();
  });

  test('Cmd+Enter obeys the same rule: a missing or past time sends nothing', async () => {
    await open();
    await pick('until');
    const send = async (): Promise<void> => { sel('[data-ask-form]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, bubbles: true })); await settle(); };
    await send();
    await typeTime(local(-2));
    await send();
    expect(answerCall()).toBeUndefined();
  });

  test('a time that passes while the form is open is caught at submit', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2030-05-01T10:00:00'));
      await open();
      await pick('until');
      await typeTime('2030-05-01T10:30');
      expect(submit().disabled).toBe(false);
      vi.setSystemTime(new Date('2030-05-01T11:00:00'));
      sel('[data-ask-form]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, bubbles: true }));
      await settle();
      expect(answerCall()).toBeUndefined();
      expect(sel('[data-ask-error]')?.textContent).toContain('later');
    } finally {
      vi.useRealTimers();
    }
  });

  test('sends the time with its offset for give it until', async () => {
    await open();
    await pick('until');
    await typeTime(local(30));
    submit().click();
    await settle();
    expect(answerCall()?.answers.q1).toEqual({ choice: 'until' });
    expect(answerCall()?.answers.q2?.text).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d:00[+-]\d\d:\d\d$/);
  });
});

describe('a time months away', () => {
  test('is re-judged when it passes: the timer is capped and re-armed, never fired at once by the 24.8 day overflow', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
    try {
      vi.setSystemTime(new Date('2030-05-01T10:00:00'));
      await open();
      await pick('until');
      await typeTime('2030-08-01T10:00');
      expect(submit().disabled).toBe(false);
      await vi.advanceTimersByTimeAsync(30 * 86_400_000);
      await settle();
      expect(submit().disabled).toBe(false);
      await vi.advanceTimersByTimeAsync(63 * 86_400_000);
      await settle();
      expect(submit().disabled).toBe(true);
      expect(label()).toBe('pick a later time');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the server still refuses the time', () => {
  test('the form stays open with every pick and the reason in it, and a later save settles the refused copy', async () => {
    const closed = vi.fn();
    await open(closed);
    await pick('until');
    await typeTime(local(30));
    server.refuse = 'that time is already past';
    submit().click();
    await settle();
    expect(closed).not.toHaveBeenCalled();
    expect(sel('[data-ask-form]')).not.toBeNull();
    expect(sel('[data-ask-error]')?.textContent).toContain('past');
    expect(sel<HTMLInputElement>('[data-ask-field="q2"]')!.value).not.toBe('');
    expect(sel('[data-qid="q1"] [aria-checked="true"]')?.textContent).toContain('give it until');
    expect(submit().disabled).toBe(false);
    expect(entries().filter((e) => e.state === 'failed')).toHaveLength(1);
    server.refuse = '';
    submit().click();
    await settle();
    expect(closed).toHaveBeenCalledTimes(1);
    expect(entries().filter((e) => e.state === 'failed')).toHaveLength(0);
  });
});
