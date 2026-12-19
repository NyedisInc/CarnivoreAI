/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, getContext, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import Cell from './Cell.svelte';
import PaneChatFace from '../../../plugins/sessionchat/pane/PaneChatFace.svelte';
import { setChatDeps } from '../../../plugins/sessionchat/registry.svelte';
import { FakeApi, FakeFeed } from '../../../plugins/sessionchat/fixtures/chat';
import { metaFor } from '../../engine/meta';
import type { SlotId } from '../../engine/types';
import { inputFocus } from '../../lib/input-focus.svelte';
import { coveredSessions } from '../../api/covered-sessions.svelte';
import { drafts } from '../../../plugins/sessionchat/drafts.svelte';
import { registerSessionFace, resetSessionFaces } from '../../../lib/session-faces/registry.svelte';
import { arriveAtPane, choosePaneFace, resetPaneFaces, setPaneFace } from '../../../lib/session-faces/pane-face.svelte';

interface FakeRow {
  session: { id: string }; session_row_id: number; tmux_session: string; label: string; agent_family: string; host_key: string;
  pinned_theme: null; activity_status: string; startup_gate: null; unread: boolean;
}

const gate = new SvelteMap<string, unknown>([['on', true], ['tabActive', true]]);
const listing = new SvelteMap<string, unknown>([['status', 'ok'], ['rows', [] as FakeRow[]]]);
const focusedBy: string[] = [];
const clients: Record<string, unknown> = {};

vi.mock('./client', () => ({
  startLiveTerminal: (host: HTMLElement, slot: string) => {
    const box = document.createElement('textarea');
    box.className = 'xterm-helper-textarea';
    box.dataset.slot = slot;
    host.appendChild(box);
    const term = { rows: 24, refresh: () => {}, focus: () => { focusedBy.push(slot); box.focus(); } };
    const client = new (class FakeClient { fake = true; term = term; })();
    clients[slot] = client;
    return { client, dispose(): void {} };
  },
}));
vi.mock('./actions', () => ({ registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('./theme', () => ({ bindTerminalTheme: () => () => {} }));
const TAB = Symbol.for('face-test-tab');
vi.mock('../../shell/frame-header.svelte', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../shell/frame-header.svelte')>()),
  useTabPane: () => getContext(TAB),
}));
vi.mock('../../lib/widget-offer', () => ({ isWidgetOffered: () => gate.get('on') === true }));
vi.mock('../../api/size-master.svelte', () => ({
  sizeMasterRole: () => 'none', sizeMasterRefused: () => false, releaseSizeMaster: async () => {}, claimSizeMaster: async () => {},
}));
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  sessions: { get data() { return listing.get('rows'); }, get status() { return listing.get('status'); }, refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} },
}));

const apps: ReturnType<typeof mount>[] = [];
const row = (id: string, rowId: number, extra: Partial<FakeRow> = {}): FakeRow => ({
  session: { id }, session_row_id: rowId, tmux_session: `carnivore_${id}`, label: id, agent_family: 'claude', host_key: 'local',
  pinned_theme: null, activity_status: 'idle', startup_gate: null, unread: false, ...extra,
});
const A = 'terminal:ses_a';
const B = 'terminal:ses_b';
const settle = async (): Promise<void> => { await tick(); for (let i = 0; i < 40; i += 1) await Promise.resolve(); flushSync(); };
const xterm = (slot: string): HTMLTextAreaElement => document.querySelector<HTMLTextAreaElement>(`textarea[data-slot="${slot}"]`)!;
const chatBox = (): HTMLElement | null => document.querySelector('[data-pane-chat-face] textarea');

function draw(instance: string, behind: string | null = instance): ReturnType<typeof mount> {
  const target = document.createElement('div');
  document.body.append(target);
  const pane = { get active() { return behind !== instance || gate.get('tabActive') === true; }, get visible() { return this.active ? 'shown' : 'hidden'; } };
  const app = mount(Cell, { target, props: { width: 900, height: 400, meta: metaFor(instance as SlotId), instance }, context: new Map([[TAB, pane]]) });
  apps.push(app);
  flushSync();
  return app;
}

beforeEach(() => {
  setChatDeps({ api: new FakeApi(), feed: new FakeFeed() });
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  const g = globalThis as Record<string, unknown>;
  g.TerminalSizeVote = { setTabHidden: () => {} };
  g.TerminalViewerFocus = { setReading: () => {}, recompute: () => {} };
  resetSessionFaces();
  resetPaneFaces();
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: PaneChatFace as never,
    insertText: (id: string, text: string) => drafts.set(id, drafts.get(id) + text) });
  gate.set('on', true);
  gate.set('tabActive', true);
  listing.set('rows', [row('ses_a', 7), row('ses_b', 8)]);
  focusedBy.length = 0;
});
afterEach(async () => {
  setChatDeps(null);
  for (const app of apps.splice(0)) await unmount(app);
  document.body.replaceChildren();
  coveredSessions.clear();
  inputFocus.release(inputFocus.owner ?? '');
  inputFocus.forget(A);
  inputFocus.forget(B);
});

const Stub = ((anchor: Comment, props: { onTerminal: () => void }) => {
  const key = document.createElement('button');
  key.dataset.stubTerminal = '';
  key.addEventListener('click', () => props.onTerminal());
  anchor.parentNode?.insertBefore(key, anchor);
}) as never;

const CAUSES: Record<string, () => Promise<void>> = {
  'the feature is switched off elsewhere': async () => { gate.set('on', false); },
  'the session dies': async () => { listing.set('rows', [row('ses_a', 7, { activity_status: 'dead' }), row('ses_b', 8)]); },
  'the family changes (claude exits to a shell)': async () => { listing.set('rows', [row('ses_a', 7, { agent_family: 'shell' }), row('ses_b', 8)]); },
  'the row is missing for one listing': async () => { listing.set('rows', [row('ses_b', 8)]); },
  'the feature goes off while its tab is in the background': async () => { gate.set('tabActive', false); gate.set('on', false); },
};

for (const [cause, apply] of Object.entries(CAUSES)) {
  test(`one pane: when ${cause}, nothing is claimed and no key reaches a terminal`, async () => {
    draw(A);
    await choosePaneFace(7, 'chat');
    await settle();
    expect(document.activeElement).toBe(chatBox());
    expect(inputFocus.owner).toBeNull();
    focusedBy.length = 0;
    await apply();
    await settle();
    expect(focusedBy).toEqual([]);
    expect(inputFocus.owner).toBeNull();
    expect(document.activeElement?.classList.contains('xterm-helper-textarea')).toBe(false);
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(inputFocus.owner).toBeNull();
  });

  test(`split: when ${cause}, the pane in use keeps focus and ownership`, async () => {
    draw(A);
    draw(B, A);
    await settle();
    setPaneFace(7, 'chat');
    await settle();
    xterm(B).focus();
    inputFocus.claim(B);
    focusedBy.length = 0;
    await apply();
    await settle();
    expect(focusedBy).toEqual([]);
    expect(inputFocus.owner).toBe(B);
    expect(document.activeElement).toBe(xterm(B));
    expect(inputFocus.permits(B)).toBe(true);
  });
}

test('a cell rebuilt under a chat takes no focus and no ownership, and the chat is still over its pane', async () => {
  const first = draw(A);
  draw(B, A);
  setPaneFace(7, 'chat');
  await settle();
  xterm(B).focus();
  inputFocus.claim(B);
  await unmount(first);
  apps.shift();
  document.body.querySelector('[data-pane-face]')?.remove();
  draw(A);
  await settle();
  expect(inputFocus.owner).toBe(B);
  expect(document.activeElement).toBe(xterm(B));
  expect(focusedBy).toEqual([]);
});

test('the owner\'s own flip back to the terminal does claim input and focus its terminal', async () => {
  draw(A);
  await choosePaneFace(7, 'chat');
  await settle();
  await choosePaneFace(7, 'terminal');
  await settle();
  expect(inputFocus.owner).toBe(A);
  expect(document.activeElement).toBe(xterm(A));
});

test('the face\'s own "terminal" key is the owner\'s flip too: it claims input and focuses the terminal', async () => {
  registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'x', component: (() => {}) as never, paneComponent: Stub });
  draw(A);
  setPaneFace(7, 'chat');
  await settle();
  expect(inputFocus.owner).toBeNull();
  document.querySelector<HTMLButtonElement>('[data-stub-terminal]')?.click();
  await settle();
  expect(inputFocus.owner).toBe(A);
  expect(document.activeElement).toBe(xterm(A));
});

test('a chat chosen before the page loaded takes no focus; the owner\'s flip to it does, once', async () => {
  setPaneFace(7, 'chat');
  draw(A);
  await settle();
  expect(chatBox()).not.toBeNull();
  expect(document.activeElement).not.toBe(chatBox());
  await choosePaneFace(7, 'terminal');
  await settle();
  await choosePaneFace(7, 'chat');
  await settle();
  expect(document.activeElement).toBe(chatBox());
});

test('a press inside the chat makes its pane the selected terminal and the read one, without taking input', async () => {
  draw(A);
  draw(B, A);
  await settle();
  setPaneFace(7, 'chat');
  await settle();
  const reads: boolean[] = [];
  (globalThis as unknown as { TerminalViewerFocus: { setReading: (c: unknown, on: boolean) => void } }).TerminalViewerFocus.setReading = (_c, on) => reads.push(on);
  xterm(B).focus();
  inputFocus.claim(B);
  inputFocus.release(B);
  reads.length = 0;
  document.querySelector('[data-pane-face]')?.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  expect(inputFocus.selected).toBe(A);
  expect(inputFocus.owner).toBeNull();
  expect(reads).toEqual([true]);
});

test('text inserted at a covered terminal goes to the chat box draft, and is given back to the terminal when the chat goes', async () => {
  draw(A);
  await choosePaneFace(7, 'chat');
  await settle();
  const client = clients[A] as { _faceText?: ((text: string) => boolean) | null };
  expect(client._faceText?.('/compact ')).toBe(true);
  expect(drafts.get('ses_a')).toBe('/compact ');
  await choosePaneFace(7, 'terminal');
  await settle();
  expect(client._faceText ?? null).toBeNull();
});

function focusedStandIn(tag: string, attrs: Record<string, string> = {}): HTMLElement {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
  document.body.append(el);
  el.focus();
  return el;
}

test('flipping to the chat from the tab icon\'s menu (a menuitemcheckbox) focuses the message box (review 2026-12-12, item 5)', async () => {
  draw(A);
  await settle();
  focusedStandIn('button', { role: 'menuitemcheckbox', 'aria-checked': 'false' });
  await choosePaneFace(7, 'chat');
  await settle();
  expect(document.activeElement).toBe(chatBox());
});

test('a tab change onto a pane that is on the chat focuses its message box from the tab, and never from a dialog or an editor (item 2)', async () => {
  setPaneFace(7, 'chat');
  draw(A);
  await settle();
  focusedStandIn('button', { role: 'tab' });
  expect(arriveAtPane(listing.get('rows') ? (listing.get('rows') as Array<Record<string, unknown>>)[0] as never : null)).toBe(true);
  await settle();
  expect(document.activeElement).toBe(chatBox());
  const hiddenTab = document.createElement('div');
  hiddenTab.setAttribute('data-tab-pane', 'old');
  hiddenTab.className = 'oc-tabpane-hidden';
  document.body.append(hiddenTab);
  const hiddenInput = document.createElement('textarea');
  hiddenInput.className = 'xterm-helper-textarea';
  hiddenTab.append(hiddenInput);
  hiddenInput.focus();
  arriveAtPane((listing.get('rows') as Array<Record<string, unknown>>)[0] as never);
  await settle();
  expect(document.activeElement).toBe(chatBox());
  const visibleOther = focusedStandIn('textarea', { class: 'xterm-helper-textarea' });
  arriveAtPane((listing.get('rows') as Array<Record<string, unknown>>)[0] as never);
  await settle();
  expect(document.activeElement).toBe(visibleOther);
  const editor = focusedStandIn('textarea', { 'data-editor': '' });
  arriveAtPane((listing.get('rows') as Array<Record<string, unknown>>)[0] as never);
  await settle();
  expect(document.activeElement).toBe(editor);
});

test('a chat that comes back by itself (the feature off, then on) takes no focus (item 6)', async () => {
  draw(A);
  await settle();
  await choosePaneFace(7, 'chat');
  await settle();
  expect(document.activeElement).toBe(chatBox());
  (document.activeElement as HTMLElement).blur();
  gate.set('on', false);
  await settle();
  expect(chatBox()).toBeNull();
  gate.set('on', true);
  await settle();
  expect(chatBox()).not.toBeNull();
  expect(document.activeElement).not.toBe(chatBox());
});
