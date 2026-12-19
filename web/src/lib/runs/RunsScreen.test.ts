/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import type { RunInfo } from './runs-api';
import { run } from './fixtures';

const store = new SvelteMap<string, unknown>([['data', [] as RunInfo[]]]);
const acquired = vi.fn();
const released = vi.fn();
vi.mock('./runs-store.svelte', () => ({
  acquireRuns: () => {
    acquired();
    return { get data() { return store.get('data'); }, status: 'ok', error: null, fetchedAt: 2000, refresh: vi.fn(), stop() {} };
  },
  releaseRuns: () => released(),
}));
const stopRun = vi.fn(async () => run({ outcome: 'stopped' }));
vi.mock('./runs-api', () => ({ stopRun: (id: string) => stopRun(id), listRuns: vi.fn(), startRun: vi.fn() }));
const openTerminal = vi.fn();
vi.mock('./run-panel', () => ({ openRunTerminal: (id: string) => openTerminal(id) }));
const started = { value: null as RunInfo | null };
vi.mock('../modal', () => ({ openModal: async () => started.value }));

import RunsScreen from './RunsScreen.svelte';

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  acquired.mockClear(); released.mockClear(); stopRun.mockClear(); openTerminal.mockClear();
  store.set('data', []);
  started.value = null;
});

function render(): { target: HTMLElement; handle: { show(): void; close(): void; isOpen(): boolean } } {
  const target = document.createElement('div');
  document.body.append(target);
  const handle = mount(RunsScreen, { target }) as unknown as { show(): void; close(): void; isOpen(): boolean };
  mounted.push(handle as never);
  flushSync();
  return { target, handle };
}

const ended = run({ id: 'run_bbbbbbbbbbbb', outcome: 'exited', exit_code: 2, attachable: false, session: null, session_id: null, label: 'lint', ended_at: 1010, output_tail: 'tail line one', command: 'npm run lint' });

test('a closed page reads nothing; opening reads, closing releases', () => {
  const { handle, target } = render();
  expect(acquired).not.toHaveBeenCalled();
  expect(target.querySelector('[data-runs-page]')).toBeNull();
  handle.show(); flushSync();
  expect(acquired).toHaveBeenCalledTimes(1);
  expect(target.querySelector('[data-runs-page]')).not.toBeNull();
  handle.close(); flushSync();
  expect(released).toHaveBeenCalledTimes(1);
});

test('an empty log says so', () => {
  const { handle, target } = render();
  handle.show(); flushSync();
  expect(target.textContent).toContain('no runs yet');
});

test('the page count is singular for one run and plural for the rest (#3359)', () => {
  store.set('data', [run()]);
  const one = render();
  one.handle.show(); flushSync();
  expect(one.target.textContent).toMatch(/\b1 run\b(?!s)/);
  store.set('data', [run(), ended]);
  flushSync();
  expect(one.target.textContent).toMatch(/\b2 runs\b/);
});

test('each run is a row: outcome, title, computer and folder; live offers open and stop, ended only the toggle', () => {
  store.set('data', [run(), ended]);
  const { handle, target } = render();
  handle.show(); flushSync();
  const live = target.querySelector('[data-run-row="run_aaaaaaaaaaaa"]')!;
  const done = target.querySelector('[data-run-row="run_bbbbbbbbbbbb"]')!;
  expect(live.textContent).toContain('running');
  expect(live.textContent).toContain('make-test');
  expect(live.textContent).toContain('mini');
  expect(live.textContent).toContain('/work/app');
  expect(live.querySelector('[data-run-open]')).not.toBeNull();
  expect(live.querySelector('[data-run-stop]')).not.toBeNull();
  expect(done.textContent).toContain('exit 2');
  expect(done.textContent).toContain('lint');
  expect(done.querySelector('[data-run-open]')).toBeNull();
  expect(done.querySelector('[data-run-stop]')).toBeNull();
});

test('the toggle shows the full command and the stored output, and hides them again', () => {
  store.set('data', [ended]);
  const { handle, target } = render();
  handle.show(); flushSync();
  expect(target.querySelector('[data-run-detail]')).toBeNull();
  target.querySelector<HTMLButtonElement>('[data-run-toggle]')!.click(); flushSync();
  expect(target.querySelector('[data-run-detail] [data-run-command]')?.textContent).toBe('npm run lint');
  expect(target.querySelector('[data-run-detail] [data-run-tail]')?.textContent).toBe('tail line one');
  target.querySelector<HTMLButtonElement>('[data-run-toggle]')!.click(); flushSync();
  expect(target.querySelector('[data-run-detail]')).toBeNull();
});

test('open puts the run in the temporary panel; stop calls the route for that run', async () => {
  store.set('data', [run()]);
  const { handle, target } = render();
  handle.show(); flushSync();
  target.querySelector<HTMLButtonElement>('[data-run-open]')!.click();
  expect(openTerminal).toHaveBeenCalledWith('run_aaaaaaaaaaaa');
  target.querySelector<HTMLButtonElement>('[data-run-stop]')!.click();
  await Promise.resolve();
  expect(stopRun).toHaveBeenCalledWith('run_aaaaaaaaaaaa');
});

test('a started run opens its terminal; a cancelled dialog opens nothing', async () => {
  const { handle, target } = render();
  handle.show(); flushSync();
  target.querySelector<HTMLButtonElement>('[data-run-start]')!.click();
  await Promise.resolve(); await Promise.resolve();
  expect(openTerminal).not.toHaveBeenCalled();
  started.value = run({ id: 'run_cccccccccccc' });
  target.querySelector<HTMLButtonElement>('[data-run-start]')!.click();
  await Promise.resolve(); await Promise.resolve();
  expect(openTerminal).toHaveBeenCalledWith('run_cccccccccccc');
});
