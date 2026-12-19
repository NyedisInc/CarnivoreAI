/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { mount, unmount, flushSync } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import type { MenuHeaderAction } from '../../../lib/drawer-tabs/add-component-menu';

vi.mock('./actions', () => ({ terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../api', () => ({
  sessions: { data: [
    { session: { id: 'ses_a' }, tmux_session: 'cloude_a', label: 'a', activity_status: 'idle', pinned_theme: 'alien', host_key: 'local', agent_family: 'codex' },
  ], refresh: vi.fn() },
  asleep: { refresh: vi.fn() },
  sleepSession: vi.fn(),
}));
vi.mock('../../api/host', () => ({ primarySessionId: () => '' }));

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const c of mounted.splice(0)) await unmount(c);
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function setup(width = 200) {
  let onClose: (() => void) | undefined;
  const open = vi.fn((_ctx: unknown, _anchor: Element, _at: unknown, opts?: { onClose?: () => void; headerActions?: () => MenuHeaderAction[]; alignEnd?: boolean; pinnedTheme?: string | null }) => {
    onClose = opts?.onClose;
    return true;
  });
  const close = vi.fn(() => onClose?.());
  vi.stubGlobal('CloudeWeb', { rowMenu: { openRow: open, closeRow: close, closeAny: close, isOpen: () => true } });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: 'terminal:ses_a', sessionId: 'ses_a', width, sessionName: 'cloude_a', agentFamily: 'codex' } }));
  flushSync();
  const kebab = target.querySelector('[data-tool="overflow"]') as HTMLButtonElement;
  return { open, close, target, kebab };
}

test('there is no first-layer .cell-options popover or actions fold-out; pressing the kebab opens the row menu directly', () => {
  const { open, target, kebab } = setup();
  expect(target.querySelector('.cell-options')).toBeNull();
  expect(target.querySelector('[data-tool="actions"]')).toBeNull();
  kebab.click();
  flushSync();
  expect(open).toHaveBeenCalledOnce();
  expect(open.mock.calls[0]![1]).toBe(kebab);
  const opts = open.mock.calls[0]![3] as { alignEnd?: boolean; pinnedTheme?: string | null; headerActions?: () => MenuHeaderAction[] };
  expect(opts.alignEnd).toBe(true);
  expect(opts.pinnedTheme).toBe('alien');
  expect(typeof opts.headerActions).toBe('function');
  const iconIds = opts.headerActions!().map((a) => a.id);
  expect(iconIds).toEqual(['search', 'theme', 'background', 'keep-awake', 'sleep', 'size-master']);
  expect(kebab.getAttribute('aria-expanded')).toBe('true');
});

test('pressing the kebab a second time while open closes the row menu and clears aria-expanded', () => {
  const { open, close, kebab } = setup();
  kebab.click();
  flushSync();
  expect(open).toHaveBeenCalledOnce();
  expect(kebab.getAttribute('aria-expanded')).toBe('true');
  kebab.click();
  flushSync();
  expect(close).toHaveBeenCalledOnce();
  expect(kebab.getAttribute('aria-expanded')).toBe('false');
});
