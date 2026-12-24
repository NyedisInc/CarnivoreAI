/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { mount, unmount, flushSync } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';
import { noteViewedSession, RECENT_SESSIONS_KEY } from '../../../lib/drawer/recent-sessions';

installPopoverPolyfill();

const state = vi.hoisted(() => ({ primary: '' }));
const mocks = vi.hoisted(() => ({
  sleepSession: vi.fn(),
  refreshSessions: vi.fn(),
  refreshAsleep: vi.fn(),
  openSession: vi.fn(() => true),
}));
const { sleepSession, refreshSessions, refreshAsleep } = mocks;

vi.mock('./actions', () => ({ terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../api', () => ({
  sessions: { data: [
    { session: { id: 'second' }, tmux_session: 'cloude_second', pinned_theme: 'matrix', agent_type: 'claude' },
    { session: { id: 'no-uuid' }, tmux_session: 'cloude_third', pinned_theme: 'matrix', agent_type: 'claude' },
  ], refresh: mocks.refreshSessions },
  asleep: { refresh: mocks.refreshAsleep },
  sleepSession: mocks.sleepSession,
}));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => state.primary, openSession: mocks.openSession }));

function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  closeItemMenu();
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  state.primary = '';
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function stubIdentityBridge(map: Record<string, string>): void {
  vi.stubGlobal('SessionSidebarGroupMembership', {
    uuidOfName: (name: string) => map[name] ?? null,
  });
}

function setup(sessionId: string, width = 1200): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: `terminal:${sessionId}`, sessionId, width } }));
  flushSync();
  return target;
}

test('the sleep button is eligible for a row the sidebar identity bridge has matched to a uuid', () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  const target = setup('second');
  const button = target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement;
  expect(button).not.toBeNull();
  expect(button.disabled).toBe(false);
  expect(button.getAttribute('aria-label')).toBe('sleep this session');
});

test('the sleep button is disabled for a row this browser has not matched to a stored session', () => {
  stubIdentityBridge({});
  const target = setup('no-uuid');
  const button = target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement;
  expect(button.disabled).toBe(true);
});

test('the sleep button is disabled while the sidebar identity bridge has not loaded at all', () => {
  const target = setup('second');
  const button = target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement;
  expect(button.disabled).toBe(true);
});

test('a click calls the same sleepSession route, then refreshes both lists', async () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  sleepSession.mockResolvedValue({ status: 'asleep', session_uuid: 'u-second' });
  const target = setup('second');
  const button = target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement;
  button.click();
  await settle();
  expect(sleepSession).toHaveBeenCalledWith('u-second');
  expect(refreshSessions).toHaveBeenCalledWith(true);
  expect(refreshAsleep).toHaveBeenCalled();
});

test('a refusal leaves both lists untouched', async () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  sleepSession.mockResolvedValue({ status: 'refused', detail: 'restart in flight' });
  const target = setup('second');
  const button = target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement;
  button.click();
  await settle();
  expect(refreshSessions).not.toHaveBeenCalled();
  expect(refreshAsleep).not.toHaveBeenCalled();
});

test('sleeping the page\'s own primary pane dispatches the hand-off event; a secondary cell never does', async () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  sleepSession.mockResolvedValue({ status: 'asleep', session_uuid: 'u-second' });
  const heard = vi.fn();
  window.addEventListener('cloude:primary-session-gone', heard);
  try {
    const secondary = setup('second');
    (secondary.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement).click();
    await settle();
    expect(heard).not.toHaveBeenCalled();

    state.primary = 'second';
    const primary = setup('second');
    (primary.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement).click();
    await settle();
    expect(heard).toHaveBeenCalledOnce();
    expect((heard.mock.calls[0]![0] as CustomEvent).detail).toEqual({ sessionId: 'second' });
  } finally {
    window.removeEventListener('cloude:primary-session-gone', heard);
  }
});

test('sleeping the on-screen pane from the toolbar marks the close deliberate before asking the server, then lands on the session viewed before it (issue 2954)', async () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  localStorage.removeItem(RECENT_SESSIONS_KEY);
  noteViewedSession('ses_other', 'cloude_other');
  noteViewedSession('second', 'cloude_second');
  const tc: { sessionActive: boolean; _intentionalClose?: boolean; stopReconnecting: () => void; ws: { close: () => void } | null } = {
    sessionActive: true, stopReconnecting: vi.fn(), ws: { close: vi.fn() },
  };
  vi.stubGlobal('TerminalController', tc);
  vi.stubGlobal('SessionSidebar', {
    activeTmuxName: () => 'cloude_second',
    rows: () => [{ name: 'cloude_other', session_id: 'ses_other', status: 'idle' }, { name: 'cloude_second', session_id: 'second', status: 'idle' }],
  });
  let markedDuringCall: unknown = null;
  sleepSession.mockImplementation(async () => { markedDuringCall = tc._intentionalClose; return { status: 'asleep', session_uuid: 'u-second' }; });
  const heard = vi.fn();
  window.addEventListener('cloude:primary-session-gone', heard);
  try {
    state.primary = 'second';
    const target = setup('second');
    (target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement).click();
    await settle();
    expect(markedDuringCall).toBe(true);
    expect(mocks.openSession).toHaveBeenCalledWith('ses_other', 'cloude_other', { gesture: false });
    expect(heard).not.toHaveBeenCalled();
    expect(tc.sessionActive).toBe(false);
  } finally {
    window.removeEventListener('cloude:primary-session-gone', heard);
    localStorage.removeItem(RECENT_SESSIONS_KEY);
  }
});

test('a refused toolbar sleep of the on-screen pane clears the deliberate-close mark again (issue 2954)', async () => {
  stubIdentityBridge({ cloude_second: 'u-second' });
  const tc: { sessionActive: boolean; _intentionalClose?: boolean; stopReconnecting: () => void; ws: null } = { sessionActive: true, stopReconnecting: vi.fn(), ws: null };
  vi.stubGlobal('TerminalController', tc);
  vi.stubGlobal('SessionSidebar', { activeTmuxName: () => 'cloude_second', rows: () => [] });
  sleepSession.mockResolvedValue({ status: 'refused', detail: 'no' });
  state.primary = 'second';
  const target = setup('second');
  (target.querySelector('.cell-tools [data-tool="sleep"]') as HTMLButtonElement).click();
  await settle();
  expect(tc._intentionalClose).toBe(false);
  expect(tc.sessionActive).toBe(true);
});

test('the sleep item also renders, and works, from the folded kebab top icon row', async () => {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  stubIdentityBridge({ cloude_second: 'u-second' });
  sleepSession.mockResolvedValue({ status: 'asleep', session_uuid: 'u-second' });
  const target = setup('second', 200);
  expect(target.querySelector('.cell-tools [data-tool="sleep"]')).toBeNull();
  target.querySelector<HTMLButtonElement>('[data-tool="overflow"]')!.click();
  flushSync();
  const overflow = document.querySelector('[data-menu-icon-row] [data-tool="sleep"]') as HTMLButtonElement;
  expect(overflow).not.toBeNull();
  expect(overflow.getAttribute('aria-label')).toBe('sleep this session');
  overflow.click();
  await settle();
  expect(sleepSession).toHaveBeenCalledWith('u-second');
});
