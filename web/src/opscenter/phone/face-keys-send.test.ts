/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import { KEY_QUEUE_MAX, KEY_TIMEOUT_MS, routeFaceKeys } from './face-keys-send';
import type { SessionFace } from '../../lib/session-faces/registry.svelte';

const failures: string[] = [];
vi.mock('../../lib/sidebar-shell/interaction-globals', () => ({ announceFailure: (text: string) => failures.push(text) }));

interface Call { session: string; name: string; signal?: AbortSignal; ok: () => void; fail: (message: string) => void }
let calls: Call[] = [];
let sender: ((name: string) => void) | null = null;

const face = {
  id: 'chat',
  pressKey: (session: string, name: string, signal?: AbortSignal) => new Promise<void>((resolve, reject) => {
    calls.push({ session, name, signal, ok: resolve, fail: (message) => reject(new Error(message)) });
  }),
} as unknown as SessionFace;

const flush = async (): Promise<void> => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); };
const sent = (): string[] => calls.map((c) => c.name);

beforeEach(() => {
  calls = []; failures.length = 0; sender = null;
  (globalThis as Record<string, unknown>).DPad = { setFaceSender: (fn: ((name: string) => void) | null) => { sender = fn; } };
});
afterEach(() => { delete (globalThis as Record<string, unknown>).DPad; vi.useRealTimers(); });

describe('face key queue', () => {
  test('down, down, enter with a slow first request arrive in that order, one at a time', async () => {
    routeFaceKeys(face, 'ses_a');
    sender!('DOWN'); sender!('DOWN'); sender!('ENTER');
    expect(sent()).toEqual(['DOWN']);
    calls[0]!.ok(); await flush();
    expect(sent()).toEqual(['DOWN', 'DOWN']);
    calls[1]!.ok(); await flush();
    calls[2]!.ok(); await flush();
    expect(sent()).toEqual(['DOWN', 'DOWN', 'ENTER']);
    expect(failures).toEqual([]);
  });

  test('a refusal drops every key still waiting, says one sentence, and the next tap goes through', async () => {
    routeFaceKeys(face, 'ses_a');
    sender!('DOWN'); sender!('DOWN'); sender!('ENTER');
    calls[0]!.fail('a question is open in the terminal.'); await flush();
    expect(sent()).toEqual(['DOWN']);
    expect(failures).toEqual(['a question is open in the terminal.']);
    sender!('UP');
    expect(sent()).toEqual(['DOWN', 'UP']);
  });

  test('leaving the face or switching session drops the queue: nothing arrives late', async () => {
    const stop = routeFaceKeys(face, 'ses_a');
    sender!('DOWN'); sender!('ENTER');
    stop();
    expect(sender).toBeNull();
    calls[0]!.ok(); await flush();
    expect(sent()).toEqual(['DOWN']);
    routeFaceKeys(face, 'ses_b');
    sender!('UP');
    expect(calls.map((c) => [c.session, c.name])).toEqual([['ses_a', 'DOWN'], ['ses_b', 'UP']]);
  });

  test('a stalled request times out, says so, drops the queue and frees the bar', async () => {
    vi.useFakeTimers();
    routeFaceKeys(face, 'ses_a');
    sender!('DOWN'); sender!('ENTER');
    await vi.advanceTimersByTimeAsync(KEY_TIMEOUT_MS + 1);
    expect(failures).toEqual(['the session did not answer, so the key may not have been sent. check the terminal.']);
    expect(sent()).toEqual(['DOWN']);
    sender!('UP');
    expect(sent()).toEqual(['DOWN', 'UP']);
  });

  test('the timeout aborts the request and says the key MAY not have been sent', async () => {
    vi.useFakeTimers();
    routeFaceKeys(face, 'ses_a');
    sender!('DOWN');
    expect(calls[0]!.signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(KEY_TIMEOUT_MS + 1);
    expect(calls[0]!.signal?.aborted).toBe(true);
    expect(failures[0]).toContain('may not have been sent');
    expect(failures[0]).toContain('terminal');
  });

  test('leaving the face aborts the key in flight', async () => {
    const stop = routeFaceKeys(face, 'ses_a');
    sender!('DOWN');
    stop();
    expect(calls[0]!.signal?.aborted).toBe(true);
  });

  test('the waiting line is bounded', async () => {
    routeFaceKeys(face, 'ses_a');
    for (let i = 0; i < KEY_QUEUE_MAX + 10; i += 1) sender!('DOWN');
    for (let i = 0; i < KEY_QUEUE_MAX + 5; i += 1) { calls[i]?.ok(); await flush(); }
    expect(calls).toHaveLength(KEY_QUEUE_MAX + 1);
  });
});
