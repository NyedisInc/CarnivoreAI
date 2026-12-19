/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

const sent = vi.hoisted(() => ({ bodies: [] as string[] }));

vi.mock('../../../opscenter/api/auth.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { method?: string; body?: string }) => {
      if (init?.method === 'POST') sent.bodies.push(String(init.body));
      throw Object.assign(new Error('down'), { status: 0 });
    },
  };
});

import { submitAsk } from './ask-api';
import { entries, stopOutbox } from '../../../lib/outbox/outbox';
import { resetStore } from '../../../lib/outbox/outbox-store';
import type { AskQuestion } from './ask-model';

const FORM: AskQuestion[] = [{ id: 'i54', type: 'yes_no', prompt: 'Close #54?', required: true }];

beforeEach(() => { sent.bodies = []; globalThis.localStorage?.clear(); resetStore(); });
afterEach(() => stopOutbox());

test('the kept copy of a submit reads as its words; the body is unchanged; with no form the old text stays', async () => {
  const answers = { i54: { value: true } };
  await submitAsk(901, answers, { list: null, item: 7, title: 'fix it', questions: FORM });
  await submitAsk(902, answers, { list: null, item: 7, title: 'fix it' });
  const kept = entries();
  expect(kept.find((e) => e.request.path.includes('/902/'))?.label.text).toBe('i54: {"value":true}');
  expect(kept.find((e) => e.request.path.includes('/901/'))?.label.text).toBe('1. Close #54? yes');
  expect(JSON.stringify(kept.find((e) => e.request.path.includes('/901/'))?.request.body)).toBe('{"answers":{"i54":{"value":true}}}');
  expect(sent.bodies[0]).toBe('{"answers":{"i54":{"value":true}}}');
});
