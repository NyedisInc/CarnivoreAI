/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { run } from '../runs/fixtures';
import type { RunInfo } from '../runs/runs-api';

let answer: { run: RunInfo | null } = { run: null };
const paths: string[] = [];
vi.mock('../../opscenter/api/auth.svelte', async (original) => ({
  ...(await original<typeof import('../../opscenter/api/auth.svelte')>()),
  authFetch: vi.fn(async (path: string) => { paths.push(path); return answer; }),
  auth: { state: 'signed-in' },
}));
vi.mock('../runs/runs-store.svelte', async (original) => ({
  ...(await original<typeof import('../runs/runs-store.svelte')>()),
  acquireRuns: () => ({ data: [answer.run].filter(Boolean), status: 'ok', error: null, fetchedAt: 1, refresh: vi.fn(), stop() {} }),
  releaseRuns: vi.fn(),
}));
vi.mock('../../opscenter/cells/terminal-live/client', () => ({ startLiveTerminal: () => ({ client: {}, dispose(): void {} }) }));
vi.mock('../../opscenter/cells/terminal-live/theme', () => ({ bindTerminalTheme: () => () => {} }));

import ViewRunBlock from './ViewRunBlock.svelte';
import { t } from '../i18n/index.svelte';

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  paths.length = 0;
  answer = { run: null };
});

async function render(): Promise<ReturnType<typeof vi.fn>> {
  const onRun = vi.fn();
  mounted.push(mount(ViewRunBlock, { target: document.body, props: { cplugId: 'tmhooks', view: 'panel', onRun, t } }));
  for (let i = 0; i < 5; i += 1) await tick();
  flushSync();
  return onRun;
}

test('a view with no run draws nothing and tells the view nothing', async () => {
  const onRun = await render();
  expect(paths).toEqual(['/cplug-owner/view-run?cplug_id=tmhooks&view=panel']);
  expect(document.querySelector('[data-cplug-view-run]')).toBeNull();
  expect(onRun).not.toHaveBeenCalled();
});

test('the view run is drawn as a run terminal and the view hears only its id, outcome and exit code, once', async () => {
  answer = { run: run({ label: 'greet', outcome: 'exited', exit_code: 3 }) };
  const onRun = await render();
  const block = document.querySelector('[data-cplug-view-run]')!;
  expect(block.textContent).toContain('greet');
  expect(block.querySelector('[data-cplug-view-run-outcome]')?.textContent).toBe('exit 3');
  expect(block.querySelector('[data-run-terminal]')).not.toBeNull();
  expect(onRun).toHaveBeenCalledTimes(1);
  expect(onRun).toHaveBeenCalledWith({ id: answer.run!.id, outcome: 'exited', exit_code: 3 });
});
