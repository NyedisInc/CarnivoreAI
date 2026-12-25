/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

const asked = vi.hoisted(() => [] as string[]);
vi.mock('../../opscenter/api/auth.svelte', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../opscenter/api/auth.svelte')>()),
  authFetch: async (path: string) => {
    asked.push(path);
    if (/^\/cplugs\/\w+\/aggregate/.test(path)) return { cursor: 1, groups: [] };
    if (/^\/cplugs\/\w+\/lists$/.test(path)) return { cursor: 0, lists: [] };
    return {};
  },
}));

import AlertDot from '../app-alerts/AlertDot.svelte';
import { approvals } from '../approvals/approvals.svelte';
import { alertCenter } from '../app-alerts/alerts.svelte';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';
import { listCount } from '../task-status-list/state.svelte';
import { attentionBroken } from './read.svelte';

/* the Task Manager */
async function reads(): Promise<string[]> {
  flushSync();
  await vi.advanceTimersByTimeAsync(3000);
  return asked.filter((path) => /^\/cplugs\/\w+\/(lists|aggregate)/.test(path));
}

function answer(taskmanager: boolean): void {
  cplugEnablement.enabled = { taskmanager };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

test('off asks nothing, on starts without a reload', async () => {
  answer(false);
  const dot = mount(AlertDot, { target: document.body });
  expect(await reads()).toEqual([]);
  expect(listCount()).toBeNull();

  answer(true);
  expect((await reads()).some((path) => path.includes('/aggregate'))).toBe(true);
  expect(listCount()).toBe(0);

  await unmount(dot);
});

test('a surface still says it could not read when every source it asked failed', () => {
  answer(false);
  approvals.status = 'error';
  alertCenter.status = 'error';
  expect(attentionBroken()).toBe(true);
  answer(true);
  expect(attentionBroken()).toBe(false);
});
