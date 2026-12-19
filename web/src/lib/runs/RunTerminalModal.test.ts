/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import type { RunInfo } from './runs-api';
import { run } from './fixtures';

const store = new SvelteMap<string, unknown>([['data', [] as RunInfo[]]]);
vi.mock('./runs-store.svelte', () => ({
  acquireRuns: () => ({ get data() { return store.get('data'); }, status: 'ok', error: null, fetchedAt: 1, refresh: vi.fn(), stop() {} }),
  releaseRuns: vi.fn(),
}));
const stopRun = vi.fn(async () => run({ outcome: 'stopped' }));
vi.mock('./runs-api', () => ({ stopRun: (id: string) => stopRun(id) }));
vi.mock('../../opscenter/cells/terminal-live/client', () => ({
  startLiveTerminal: () => ({ client: {}, dispose(): void {} }),
}));
vi.mock('../../opscenter/cells/terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));

import RunTerminalModal from './RunTerminalModal.svelte';

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  stopRun.mockClear();
  store.set('data', []);
});

function render(): { close: ReturnType<typeof vi.fn> } {
  const close = vi.fn();
  mounted.push(mount(RunTerminalModal, { target: document.body, props: { runId: 'run_aaaaaaaaaaaa', close } }));
  flushSync();
  return { close };
}

test('a live run shows running and a stop button that stops that run', async () => {
  store.set('data', [run({ label: 'handoff' })]);
  render();
  const panel = document.querySelector('[data-run-panel]')!;
  expect(panel.textContent).toContain('handoff');
  expect(panel.querySelector('[data-run-outcome]')?.textContent).toBe('running');
  panel.querySelector<HTMLButtonElement>('[data-run-stop]')!.click();
  await Promise.resolve();
  expect(stopRun).toHaveBeenCalledWith('run_aaaaaaaaaaaa');
});

test('the exit code shows in the head when the run ends, and the panel closes once the run is reaped', () => {
  store.set('data', [run()]);
  const { close } = render();
  store.set('data', [run({ outcome: 'exited', exit_code: 4 })]);
  flushSync();
  expect(document.querySelector('[data-run-outcome]')?.textContent).toBe('exit 4');
  expect(document.querySelector('[data-run-stop]')).toBeNull();
  expect(close).not.toHaveBeenCalled();
  store.set('data', [run({ outcome: 'exited', exit_code: 4, attachable: false, session: null })]);
  flushSync();
  expect(close).toHaveBeenCalledWith(null);
});

test('a run already ended when opened stays open on its plate', () => {
  store.set('data', [run({ outcome: 'exited', exit_code: 0, attachable: false, session: null, output_tail: 'done' })]);
  const { close } = render();
  expect(document.querySelector('[data-run-tail]')?.textContent).toBe('done');
  expect(close).not.toHaveBeenCalled();
});

test('an ended run still on screen says it is closing, counts down, and closes now on the button', () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(100_000);
    store.set('data', [run({ outcome: 'exited', exit_code: 0, ended_at: 100, closes_at: 160 })]);
    const { close } = render();
    const line = () => document.querySelector('[data-run-closing]')?.textContent?.trim();
    expect(line()).toBe('exit 0, closing in 60 s');
    vi.advanceTimersByTime(5000);
    flushSync();
    expect(line()).toBe('exit 0, closing in 55 s');
    document.querySelector<HTMLButtonElement>('[data-run-close]')!.click();
    expect(close).toHaveBeenCalledWith(null);
  } finally {
    vi.useRealTimers();
  }
});

test('a live run shows no closing line', () => {
  store.set('data', [run()]);
  render();
  expect(document.querySelector('[data-run-closing]')).toBeNull();
  expect(document.querySelector('[data-run-close]')).toBeNull();
});

test('arrow keys pressed in the run terminal reach it: the panel neither prevents nor stops them', () => {
  store.set('data', [run()]);
  render();
  const pane = document.querySelector<HTMLElement>('.run-pane')!;
  const heard: string[] = [];
  pane.addEventListener('keydown', (event) => heard.push(event.key));
  for (const key of ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']) {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    pane.dispatchEvent(event);
    expect(event.defaultPrevented, key).toBe(false);
  }
  expect(heard).toEqual(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']);
});
