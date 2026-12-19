/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import type { RunInfo } from './runs-api';
import { run } from './fixtures';

const store = new SvelteMap<string, unknown>([['data', null as RunInfo[] | null]]);
vi.mock('./runs-store.svelte', () => ({
  acquireRuns: () => ({ get data() { return store.get('data'); }, status: 'ok', error: null, fetchedAt: 1, refresh: vi.fn(), stop() {} }),
  releaseRuns: vi.fn(),
}));

const built: { id: string; slot: string }[] = [];
let disposed = 0;
vi.mock('../../opscenter/cells/terminal-live/client', () => ({
  startLiveTerminal: (_host: HTMLElement, slot: string, session: unknown) => {
    built.push({ id: (session as { session_id: string }).session_id, slot });
    return { client: { fake: true }, dispose(): void { disposed += 1; } };
  },
}));
vi.mock('../../opscenter/cells/terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));

import RunTerminal from './RunTerminal.svelte';
import { inputFocus } from '../../opscenter/lib/input-focus.svelte';

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  built.length = 0;
  disposed = 0;
  store.set('data', null);
  inputFocus.forget('run:run_aaaaaaaaaaaa');
});

function render(onReaped = vi.fn()): { target: HTMLElement; onReaped: ReturnType<typeof vi.fn> } {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(RunTerminal, { target, props: { runId: 'run_aaaaaaaaaaaa', onReaped } }));
  flushSync();
  return { target, onReaped };
}

test('a live run builds one client on its registration, under a run: slot', () => {
  store.set('data', [run()]);
  const { target } = render();
  expect(built).toEqual([{ id: 'ses_run00001', slot: 'run:run_aaaaaaaaaaaa' }]);
  expect(target.querySelector('[data-run-terminal]')?.getAttribute('data-plate')).toBe('live');
  expect(target.querySelector('[data-run-slot]')?.getAttribute('data-run-slot')).toBe('run:run_aaaaaaaaaaaa');
});

test('a re-read with new row objects for the same run rebuilds nothing', () => {
  store.set('data', [run()]);
  render();
  store.set('data', [run({ output_tail: 'more' })]);
  flushSync();
  store.set('data', [run()]);
  flushSync();
  expect(built).toHaveLength(1);
  expect(disposed).toBe(0);
});

test('an ended run draws its plate with the exit and the tail, and builds no terminal', () => {
  store.set('data', [run({ attachable: false, outcome: 'exited', exit_code: 3, output_tail: 'boom line', session: null, session_id: null })]);
  const { target, onReaped } = render();
  expect(built).toHaveLength(0);
  expect(target.querySelector('[data-run-ended]')?.textContent).toContain('exit 3');
  expect(target.querySelector('[data-run-tail]')?.textContent).toBe('boom line');
  expect(onReaped, 'a run never live here is not "reaped" out from under the panel').not.toHaveBeenCalled();
});

test('a run absent from the log says so', () => {
  store.set('data', []);
  const { target } = render();
  expect(target.querySelector('[data-run-terminal]')?.getAttribute('data-plate')).toBe('missing');
});

test('a run that was live here and is reaped calls onReaped once and disposes the client', () => {
  store.set('data', [run()]);
  const { onReaped } = render();
  store.set('data', [run({ attachable: false, outcome: 'exited', exit_code: 0, session: null })]);
  flushSync();
  expect(onReaped).toHaveBeenCalledTimes(1);
  expect(disposed).toBe(1);
});

test('unmounting disposes the client and releases input ownership', async () => {
  store.set('data', [run()]);
  render();
  inputFocus.claim('run:run_aaaaaaaaaaaa');
  await unmount(mounted.pop()!);
  expect(disposed).toBe(1);
  expect(inputFocus.owner).not.toBe('run:run_aaaaaaaaaaaa');
  expect(inputFocus.selected, 'a run slot is never the files and notes scope').not.toBe('run:run_aaaaaaaaaaaa');
});
