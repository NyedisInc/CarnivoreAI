/** @vitest-environment jsdom */
import { afterEach, expect, test } from 'vitest';
import { flushSync } from 'svelte';
import { activeScopeFor } from '../widgets/active-scope';
import { activeTerminalSessionId } from './active-terminal';
import { inputFocus } from './input-focus.svelte';
import { PRIMARY_BIND_EVENT } from '../engine/primary-bind';

let bound = 'ses_A';
(globalThis as Record<string, unknown>)['TerminalController'] = { _sessionId: () => bound };

afterEach(() => {
  inputFocus.forget('terminal:ses_other');
});

function bindPage(id: string): void {
  bound = id;
  globalThis.dispatchEvent(new CustomEvent(PRIMARY_BIND_EVENT, { detail: { sessionId: id } }));
  flushSync();
}

function watch(read: () => string | undefined): { seen: Array<string | undefined>; stop: () => void } {
  const seen: Array<string | undefined> = [];
  const stop = $effect.root(() => {
    const value = $derived(read());
    $effect(() => {
      seen.push(value);
    });
  });
  flushSync();
  return { seen, stop };
}

test('a reader of the page terminal session re-runs when the page binds another session', () => {
  bound = 'ses_A';
  const { seen, stop } = watch(() => activeTerminalSessionId());
  bindPage('ses_B');
  stop();
  expect(seen).toEqual(['ses_A', 'ses_B']);
});

test('so does the scope a session widget is handed', () => {
  bound = 'ses_A';
  const { seen, stop } = watch(() => activeScopeFor({ scope: 'session' })?.sessionId);
  bindPage('ses_B');
  stop();
  expect(seen).toEqual(['ses_A', 'ses_B']);
});

test('a selected terminal cell is untouched by the page moving', () => {
  inputFocus.select('terminal:ses_other');
  const { seen, stop } = watch(() => activeTerminalSessionId());
  bindPage('ses_B');
  stop();
  expect(seen).toEqual(['ses_other']);
});
