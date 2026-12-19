/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import { run } from './fixtures';

const store = new SvelteMap<string, unknown>([['data', null]]);
const acquired = vi.hoisted(() => vi.fn());
const released = vi.hoisted(() => vi.fn());
vi.mock('./runs-store.svelte', () => ({
  acquireRuns: () => {
    acquired();
    return { get data() { return store.get('data'); }, status: 'ok', error: null, fetchedAt: 2000, refresh: vi.fn(), stop() {} };
  },
  releaseRuns: () => released(),
}));
const openLog = vi.hoisted(() => vi.fn());
vi.mock('./screen-host', () => ({ openRunsScreen: () => openLog() }));
const auth = vi.hoisted(() => ({ state: 'signed-in' }));
vi.mock('../../opscenter/api/auth.svelte', () => ({ auth }));

import FootRuns from './FootRuns.svelte';

let host: HTMLElement;
let app: ReturnType<typeof mount> | null = null;

async function draw(): Promise<void> {
  app = mount(FootRuns, { target: host });
  flushSync();
  await tick();
}

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  store.set('data', null);
  auth.state = 'signed-in';
});
afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
  for (const fn of [acquired, released, openLog]) fn.mockClear();
});

const segment = (): HTMLElement | null => host.querySelector<HTMLElement>('[data-foot-runs]');

test('no run going draws nothing: not before the first read, not with only finished runs', async () => {
  await draw();
  expect(segment()).toBeNull();
  store.set('data', [run({ outcome: 'exited', exit_code: 0, attachable: false }), run({ id: 'run_bbbbbbbbbbbb', outcome: 'stopped' })]);
  flushSync();
  expect(segment()).toBeNull();
});

test('shows the number of runs going and follows the pushed list', async () => {
  store.set('data', [run({ id: 'run_aaaaaaaaaaaa' }), run({ id: 'run_bbbbbbbbbbbb', outcome: 'exited', exit_code: 0 })]);
  await draw();
  expect(segment()?.textContent?.trim()).toBe('1');
  expect(segment()?.getAttribute('aria-label')).toBe('1 run going, open the run log');
  store.set('data', [run({ id: 'run_aaaaaaaaaaaa' }), run({ id: 'run_cccccccccccc' }), run({ id: 'run_dddddddddddd' })]);
  flushSync();
  expect(segment()?.textContent?.trim()).toBe('3');
  expect(segment()?.getAttribute('aria-label')).toBe('3 runs going, open the run log');
  store.set('data', []);
  flushSync();
  expect(segment()).toBeNull();
});

test('a click opens the run log page', async () => {
  store.set('data', [run()]);
  await draw();
  segment()!.click();
  expect(openLog).toHaveBeenCalledTimes(1);
});

test('holds one lease on the list while mounted and gives it back; a signed-out page asks for nothing', async () => {
  await draw();
  expect(acquired).toHaveBeenCalledTimes(1);
  unmount(app!);
  app = null;
  expect(released).toHaveBeenCalledTimes(1);
  auth.state = 'signed-out';
  acquired.mockClear();
  await draw();
  expect(acquired).not.toHaveBeenCalled();
});
