/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import TaskManagerCommandBox from '../taskmanager/TaskManagerCommandBox.svelte';
import TaskManagerMarkdown from '../taskmanager/TaskManagerMarkdown.svelte';
import { CommandActionConflict, registerCommandAction, resetCommandActions, type CommandAction } from './command-actions';

let app: ReturnType<typeof mount> | null = null;
let on = true;
let settle: () => void = () => {};
const run = vi.fn((_target: string) => new Promise<void>((resolve) => (settle = resolve)));

const OPEN: CommandAction = {
  plugin: 'demo', id: 'open', label: () => 'open', enabled: () => on,
  targetOf: (text) => (/^open (\w+)$/.exec(text.trim())?.[1] ?? null), run,
};

async function draw(component: typeof TaskManagerCommandBox | typeof TaskManagerMarkdown, props: Record<string, unknown>): Promise<HTMLElement> {
  const host = document.createElement('div');
  document.body.appendChild(host);
  app = mount(component as typeof TaskManagerCommandBox, { target: host, props: props as never });
  flushSync();
  await tick();
  return host;
}

const button = (host: HTMLElement): HTMLButtonElement | null => host.querySelector('[data-task-manager-command-action="open"]');

beforeEach(() => {
  on = true;
  run.mockClear();
  resetCommandActions();
  registerCommandAction(OPEN);
});

afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
});

describe('command actions on a command box', () => {
  test('a claimed command gets the button; a click runs the target and holds the button until it settles', async () => {
    const host = await draw(TaskManagerCommandBox, { text: 'open door', actions: true });
    const key = button(host)!;
    expect(key.textContent!.trim()).toBe('open');
    key.click();
    key.click();
    await vi.waitFor(() => expect(run).toHaveBeenCalledWith('door'));
    flushSync();
    expect(run).toHaveBeenCalledTimes(1);
    expect(button(host)!.disabled).toBe(true);
    settle();
    await vi.waitFor(() => expect(button(host)!.disabled).toBe(false));
  });

  test('an unclaimed command, a disabled plugin, a box without actions and a code block in a post stay copy-only', async () => {
    expect(button(await draw(TaskManagerCommandBox, { text: 'make deploy', actions: true }))).toBeNull();
    on = false;
    expect(button(await draw(TaskManagerCommandBox, { text: 'open door', actions: true }))).toBeNull();
    on = true;
    expect(button(await draw(TaskManagerCommandBox, { text: 'open door' }))).toBeNull();
    expect(button(await draw(TaskManagerMarkdown, { text: '```bash\nopen door\n```' }))).toBeNull();
  });

  test('another plugin cannot take an id already owned', () => {
    expect(() => registerCommandAction({ ...OPEN, plugin: 'other' })).toThrow(CommandActionConflict);
  });
});
