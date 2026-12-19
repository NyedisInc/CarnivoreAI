/** @vitest-environment jsdom */
import { beforeEach, describe, expect, test } from 'vitest';
import { ApiError } from '../sdk';
import { droppedTexts, keepDropped, releaseDropped, resetDropped, WaitingRows, type WaitingApi } from './panel-waiting.svelte';
import { row } from './fixtures/chat';
import type { RowAction } from './api';
import type { ChatRow } from './types';

const asking = (id: string, body: string): ChatRow => row(id, 'queued', { body, reason: 'waiting_for_your_ok' });

function fake(rows: ChatRow[]): { api: WaitingApi; calls: string[]; set: (next: ChatRow[]) => void } {
  const calls: string[] = [];
  let held = rows;
  const all = new Map(rows.map((r) => [r.id, r]));
  const api: WaitingApi = {
    rows: async () => { calls.push('rows'); return held; },
    action: async (id: string, action: RowAction) => {
      calls.push(`${action} ${id}`);
      const found = all.get(id)!;
      held = held.filter((r) => r.id !== id);
      return action === 'drop' ? { ...found, state: 'superseded', reason: 'dropped_by_you' } : { ...found, reason: null };
    },
  };
  return { api, calls, set: (next) => { held = next; } };
}

beforeEach(() => resetDropped());

describe('the waiting messages in a session panel', () => {
  test('keeps only the messages that ask the owner, in send order', async () => {
    const { api } = fake([row('r0', 'answered', {}), asking('r1', 'first'), row('r2', 'queued', { reason: 'input_box_busy' }), asking('r3', 'third')]);
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    expect(store.rows.map((r) => r.id)).toEqual(['r1', 'r3']);
  });

  test('drop keeps the text where the owner can read and copy it, once, and the row leaves the list', async () => {
    const { api, calls } = fake([asking('r1', 'order the pizza')]);
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    await store.act('r1', 'drop');
    expect(calls).toEqual(['rows', 'drop r1', 'rows']);
    expect(store.rows).toEqual([]);
    expect(droppedTexts('uuid-1')).toEqual([{ id: 'r1', text: 'order the pizza' }]);
    await store.act('r1', 'drop');
    expect(droppedTexts('uuid-1')).toHaveLength(1);
    releaseDropped('uuid-1', 'r1');
    expect(droppedTexts('uuid-1')).toEqual([]);
  });

  test('send now runs the route and keeps no text; a refusal stays on the row as its sentence', async () => {
    const { api } = fake([asking('r1', 'go')]);
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    api.action = async () => { throw new Error('that message was dropped, so it cannot be sent.'); };
    await store.act('r1', 'send-now');
    expect(store.errors['r1']).toBe('that message was dropped, so it cannot be sent.');
    expect(droppedTexts('uuid-1')).toEqual([]);
  });

  test('N8: a drop whose answer is lost keeps the text the panel was showing; a refusal lets it go again', async () => {
    const { api } = fake([asking('r1', 'long message')]);
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    api.action = async () => { throw new TypeError('network'); };
    await store.act('r1', 'drop');
    expect(droppedTexts('uuid-1')).toEqual([{ id: 'r1', text: 'long message' }]);
    releaseDropped('uuid-1', 'r1');
    api.action = async () => { throw new ApiError('that message is being sent right now, so it cannot be dropped.', 409, 'being_sent'); };
    await store.act('r1', 'drop');
    expect(droppedTexts('uuid-1')).toEqual([]);
    expect(store.errors['r1']).toBe('that message is being sent right now, so it cannot be dropped.');
  });

  test('N8: a failed first read says so, a later failed read keeps what is shown, and reading again clears it', async () => {
    let fail = true;
    const api: WaitingApi = { rows: async () => { if (fail) throw new Error('503'); return [asking('r1', 'go')]; }, action: async () => asking('x', 'x') };
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    expect(store.loadFailed).toBe(true);
    fail = false;
    await store.load();
    expect([store.loadFailed, store.rows.map((r) => r.id)]).toEqual([false, ['r1']]);
    fail = true;
    await store.load();
    expect([store.loadFailed, store.rows.map((r) => r.id)]).toEqual([false, ['r1']]);
  });

  test('N7: signing out clears the kept texts, and a drop answered after sign-out keeps nothing', async () => {
    let answer: (value: ChatRow) => void = () => {};
    const api: WaitingApi = { rows: async () => [asking('r1', 'secret words')], action: () => new Promise<ChatRow>((resolve) => { answer = resolve; }) };
    const store = new WaitingRows('uuid-1', api);
    await store.load();
    keepDropped('uuid-1', { id: 'old', body: 'older words' });
    const pending = store.act('r1', 'drop');
    expect(droppedTexts('uuid-1').map((d) => d.id)).toEqual(['old', 'r1']);
    globalThis.dispatchEvent(new Event('logged-out'));
    expect(droppedTexts('uuid-1')).toEqual([]);
    answer({ ...asking('r1', 'secret words'), state: 'superseded', reason: 'dropped_by_you' });
    await pending;
    expect(droppedTexts('uuid-1')).toEqual([]);
  });

  test('a slow read that a newer one overtook never overwrites the newer answer', async () => {
    let release: (rows: ChatRow[]) => void = () => {};
    let first = true;
    const api: WaitingApi = {
      rows: () => (first ? ((first = false), new Promise<ChatRow[]>((resolve) => { release = resolve; })) : Promise.resolve([asking('r2', 'newer')])),
      action: async () => row('x', 'queued', {}),
    };
    const store = new WaitingRows('uuid-1', api);
    const slow = store.load();
    await store.load();
    release([asking('r1', 'older')]);
    await slow;
    expect(store.rows.map((r) => r.id)).toEqual(['r2']);
  });
});
