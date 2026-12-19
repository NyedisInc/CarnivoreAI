/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import Cell from './Cell.svelte';
import PaneChatFace from '../../../plugins/sessionchat/pane/PaneChatFace.svelte';
import { setChatDeps } from '../../../plugins/sessionchat/registry.svelte';
import { FakeApi, FakeFeed } from '../../../plugins/sessionchat/fixtures/chat';
import { metaFor } from '../../engine/meta';
import type { SlotId } from '../../engine/types';
import { inputFocus } from '../../lib/input-focus.svelte';
import { coveredSessions } from '../../api/covered-sessions.svelte';
import { registerSessionFace, resetSessionFaces } from '../../../lib/session-faces/registry.svelte';
import { resetPaneFaces, setPaneFace, choosePaneFace } from '../../../lib/session-faces/pane-face.svelte';

interface FakeRow {
  session: { id: string };
  session_row_id: number;
  tmux_session: string;
  label: string;
  agent_family: string;
  host_key: string;
  pinned_theme: null;
  activity_status: string;
  startup_gate: null;
  unread: boolean;
}

const listing = new SvelteMap<string, unknown>([['status', 'ok'], ['rows', [] as FakeRow[]]]);
const built: string[] = [];
let disposed = 0;
const terminal = { refreshed: 0, focused: 0 };
const crown = { role: 'master' as 'none' | 'master' | 'watcher', released: [] as string[], claimed: [] as string[] };
const votes: Array<{ client: unknown; hidden: boolean }> = [];
const reading: boolean[] = [];

vi.mock('./client', () => ({
  startLiveTerminal: (host: HTMLElement, _slot: string, session: unknown) => {
    built.push((session as FakeRow).session.id);
    const box = document.createElement('textarea');
    box.className = 'xterm-helper-textarea';
    host.appendChild(box);
    const term = { rows: 24, refresh: () => { terminal.refreshed += 1; }, focus: () => { terminal.focused += 1; } };
    return { client: { fake: true, term }, dispose(): void { disposed += 1; } };
  },
}));
vi.mock('./actions', () => ({ registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('./theme', () => ({ bindTerminalTheme: () => () => {} }));
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => true }));
vi.mock('../../api/size-master.svelte', () => ({
  sizeMasterRole: () => crown.role,
  sizeMasterRefused: () => false,
  releaseSizeMaster: async (id: string) => { crown.released.push(id); crown.role = 'none'; },
  claimSizeMaster: async (id: string) => { crown.claimed.push(id); crown.role = 'master'; },
}));
vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>();
  return {
    ...actual,
    sessions: {
      get data() { return listing.get('rows'); },
      get status() { return listing.get('status'); },
      refresh: vi.fn(), fetchedAt: 1, error: null, stop() {},
    },
  };
});

const mounted: ReturnType<typeof mount>[] = [];

beforeEach(() => {
  setChatDeps({ api: new FakeApi(), feed: new FakeFeed() });
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  resetSessionFaces();
  resetPaneFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: PaneChatFace as never });
  crown.role = 'master';
  const g = globalThis as Record<string, unknown>;
  g.TerminalSizeVote = { setTabHidden: (client: unknown, hidden: boolean) => votes.push({ client, hidden }) };
  g.TerminalViewerFocus = { setReading: (_client: unknown, on: boolean) => reading.push(on), recompute: () => {} };
});

afterEach(async () => {
  setChatDeps(null);
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  built.length = 0;
  disposed = 0;
  Object.assign(terminal, { refreshed: 0, focused: 0 });
  Object.assign(crown, { released: [], claimed: [] });
  votes.length = 0;
  reading.length = 0;
  coveredSessions.clear();
  inputFocus.release(inputFocus.owner ?? '');
  listing.set('rows', []);
});

const row = (id = 'ses_a', extra: Partial<FakeRow> = {}): FakeRow => ({
  session: { id }, session_row_id: 7, tmux_session: `carnivore_${id}`, label: 'a session', agent_family: 'claude', host_key: 'local',
  pinned_theme: null, activity_status: 'idle', startup_gate: null, unread: false, ...extra,
});

function render(instance = 'terminal:ses_a'): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(Cell, { target, props: { width: 900, height: 400, meta: metaFor(instance as SlotId), instance } }));
  flushSync();
  return target;
}
const face = (): HTMLElement | null => document.querySelector('[data-pane-face]');
const chatBox = (): Element | null => document.querySelector('[data-pane-chat-face] textarea');
const body = (): HTMLElement => document.querySelector<HTMLElement>('[data-terminal-role="primary"]')!;
const settle = async (): Promise<void> => { await tick(); for (let i = 0; i < 40; i += 1) await Promise.resolve(); flushSync(); };

test('the default is the terminal: a pane never switched draws no face and owns its input', () => {
  listing.set('rows', [row()]);
  render();
  expect(face()).toBeNull();
  expect(body().hasAttribute('inert')).toBe(false);
  expect(inputFocus.permits('terminal:ses_a')).toBe(true);
});

test('choosing the chat covers the pane: the face shows, the terminal stays built, deaf and withdrawn', async () => {
  listing.set('rows', [row()]);
  render();
  setPaneFace(7, 'chat');
  await settle();
  expect(face()?.getAttribute('data-shown')).toBe('true');
  expect(document.querySelector('[data-pane-chat-face][data-sc-shown="true"]')).not.toBeNull();
  expect(built).toEqual(['ses_a']);
  expect(disposed).toBe(0);
  expect(body().hasAttribute('inert')).toBe(true);
  expect(inputFocus.permits('terminal:ses_a')).toBe(false);
  expect(votes.at(-1)?.hidden).toBe(true);
  expect(reading.at(-1)).toBe(true);
  expect(coveredSessions.has('ses_a')).toBe(true);
  expect(crown.released).toEqual(['ses_a']);
});

test('a gesture that reaches the covered terminal claims nothing, and typing in the chat box owns the keyboard', async () => {
  listing.set('rows', [row()]);
  render();
  inputFocus.claim('terminal:ses_a');
  await choosePaneFace(7, 'chat');
  await settle();
  expect(inputFocus.owner).toBeNull();
  const head = document.querySelector<HTMLElement>('[data-terminal-header]');
  head?.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  body().dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true, capture: true } as KeyboardEventInit));
  expect(inputFocus.owner).toBeNull();
  expect(inputFocus.permits('terminal:ses_a')).toBe(false);
  expect(chatBox()).not.toBeNull();
  expect(document.activeElement).toBe(chatBox());
});

test('flipping back redraws and focuses the terminal, hands the keyboard back, and keeps the face mounted but hidden', async () => {
  listing.set('rows', [row()]);
  render();
  setPaneFace(7, 'chat');
  await settle();
  await choosePaneFace(7, 'terminal');
  await settle();
  expect(body().hasAttribute('inert')).toBe(false);
  expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  expect(inputFocus.owner).toBe('terminal:ses_a');
  expect(terminal.refreshed).toBeGreaterThan(0);
  expect(terminal.focused).toBeGreaterThan(0);
  expect(votes.at(-1)?.hidden).toBe(false);
  expect(reading.at(-1)).toBe(false);
  expect(face()?.getAttribute('data-shown')).toBe('false');
  expect(document.querySelector('[data-pane-chat-face][data-sc-shown="false"]')).not.toBeNull();
  expect(crown.claimed).toEqual(['ses_a']);
  expect(coveredSessions.has('ses_a')).toBe(false);
});

test('ten fast flips never rebuild the terminal and end consistent', async () => {
  listing.set('rows', [row()]);
  render();
  for (let i = 0; i < 10; i += 1) {
    void choosePaneFace(7, 'chat');
    flushSync();
    void choosePaneFace(7, 'terminal');
    flushSync();
  }
  await settle();
  expect(built).toEqual(['ses_a']);
  expect(disposed).toBe(0);
  expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  expect(body().hasAttribute('inert')).toBe(false);
  expect(coveredSessions.has('ses_a')).toBe(false);
  setPaneFace(7, 'chat');
  await settle();
  expect(inputFocus.permits('terminal:ses_a')).toBe(false);
  expect(body().hasAttribute('inert')).toBe(true);
  expect(crown.claimed.length).toBeLessThanOrEqual(10);
});

test('the choice follows the session row through a wake, and never shows for a session the chat cannot read', async () => {
  setPaneFace(7, 'chat');
  listing.set('rows', [row('ses_a')]);
  render();
  await settle();
  expect(face()?.getAttribute('data-shown')).toBe('true');
  listing.set('rows', [row('ses_a', { agent_family: 'shell' })]);
  await settle();
  expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  expect(body().hasAttribute('inert')).toBe(false);
});

test('destroying the cell under a chat unblocks its slot and sends no crown claim', async () => {
  listing.set('rows', [row()]);
  render();
  setPaneFace(7, 'chat');
  await settle();
  await unmount(mounted.pop()!);
  expect(inputFocus.permits('terminal:ses_a')).toBe(true);
  await settle();
  expect(crown.claimed).toEqual([]);
  expect(coveredSessions.has('ses_a')).toBe(false);
});
