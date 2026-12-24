/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { openTaskLargeView } from '../../sdk/task-manager-large';
import { READER_TABS } from '../large/large-view-state.svelte';
import { flushSync, mount, unmount } from 'svelte';

vi.mock('../../sdk/task-manager-large', () => ({ openTaskLargeView: vi.fn() }));

import TaskAttachIcons from './TaskAttachIcons.svelte';

let app: ReturnType<typeof mount> | null = null;
afterEach(() => {
  if (app) void unmount(app);
  app = null;
  document.body.innerHTML = '';
});

function draw(attached: { boards: number; boards_new: number; files: number; files_new: number }): HTMLElement {
  const host = document.createElement('div');
  document.body.append(host);
  app = mount(TaskAttachIcons, { target: host, props: { item: { id: 7, list: '12', attached } } });
  flushSync();
  return host;
}

test('a seen kind still shows its total, quiet', () => {
  const host = draw({ boards: 0, boards_new: 0, files: 3, files_new: 0 });
  const files = host.querySelector<HTMLElement>('[data-task-manager-attach-n="files"]');
  expect(files?.textContent).toBe('3');
  expect(files?.closest('.tkm-attach')?.hasAttribute('data-lit')).toBe(false);
});

test('an unseen kind is lit and its tip counts the unseen', () => {
  const host = draw({ boards: 2, boards_new: 1, files: 0, files_new: 0 });
  const key = host.querySelector<HTMLElement>('[data-task-manager-attach="boards"]')!;
  expect(key.hasAttribute('data-lit')).toBe(true);
  expect(host.querySelector('[data-task-manager-attach-n="boards"]')?.textContent).toBe('2');
  expect(key.getAttribute('aria-label')).toContain('1 unseen');
});

test('a kind the task lacks keeps its slot, so the columns line up', () => {
  const onlyFile = [...draw({ boards: 0, boards_new: 0, files: 1, files_new: 0 }).children].map((el) => el.className.split(' ')[0]);
  expect(onlyFile).toEqual(['tkm-attach-slot', 'tkm-attach']);
  void unmount(app!);
  const onlyBoard = [...draw({ boards: 1, boards_new: 0, files: 0, files_new: 0 }).children].map((el) => el.className.split(' ')[0]);
  expect(onlyBoard).toEqual(['tkm-attach', 'tkm-attach-slot']);
});

test('a click opens the large view on a tab the reader has (boards and files)', () => {
  const host = draw({ boards: 1, boards_new: 1, files: 0, files_new: 0 });
  host.querySelector<HTMLElement>('[data-task-manager-attach="boards"]')!.click();
  const opts = vi.mocked(openTaskLargeView).mock.calls.at(-1)?.[2];
  expect(opts?.tab).toBe('attach');
  expect(READER_TABS as readonly string[]).toContain(opts?.tab);
});
