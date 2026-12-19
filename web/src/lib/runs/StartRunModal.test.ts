/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { ApiError } from '../../opscenter/api/auth.svelte';
import { run } from './fixtures';

const startRun = vi.fn();
vi.mock('./runs-api', () => ({ startRun: (...args: unknown[]) => startRun(...args) }));

import StartRunModal from './StartRunModal.svelte';

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  startRun.mockReset();
});

function render(): { close: ReturnType<typeof vi.fn> } {
  const close = vi.fn();
  mounted.push(mount(StartRunModal, { target: document.body, props: { close } }));
  flushSync();
  return { close };
}

function type(hook: string, value: string): void {
  const el = document.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[${hook}]`)!;
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
}

test('start stays off until a command and a folder are given', () => {
  render();
  const go = document.querySelector<HTMLButtonElement>('[data-run-submit]')!;
  expect(go.disabled).toBe(true);
  type('data-run-command', 'make-test');
  expect(go.disabled).toBe(true);
  type('data-run-folder', '/work/app');
  expect(go.disabled).toBe(false);
});

test('start sends command, folder and name, and closes with the started run', async () => {
  startRun.mockResolvedValue(run());
  const { close } = render();
  type('data-run-command', 'make-test');
  type('data-run-folder', ' /work/app ');
  type('data-run-name', 'tests');
  document.querySelector<HTMLButtonElement>('[data-run-submit]')!.click();
  await Promise.resolve(); await Promise.resolve();
  expect(startRun).toHaveBeenCalledWith('make-test', '/work/app', 'tests');
  expect(close).toHaveBeenCalledWith(expect.objectContaining({ id: 'run_aaaaaaaaaaaa' }));
});

test("a refusal shows the server's sentence and keeps the dialog open", async () => {
  startRun.mockRejectedValue(new ApiError('HTTP 409', 409, null, { detail: { code: 'folder_missing', detail: 'that folder is not there' } }));
  const { close } = render();
  type('data-run-command', 'make-test');
  type('data-run-folder', '/nope');
  document.querySelector<HTMLButtonElement>('[data-run-submit]')!.click();
  await new Promise((resolve) => setTimeout(resolve, 0)); flushSync();
  expect(document.querySelector('[data-run-error]')?.textContent).toContain('that folder is not there');
  expect(close).not.toHaveBeenCalled();
});
