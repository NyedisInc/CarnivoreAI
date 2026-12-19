/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import PaneChatFace from './PaneChatFace.svelte';
import { setChatDeps, acquireChat, releaseChat } from '../registry.svelte';
import { FakeApi, FakeFeed } from '../fixtures/chat';
import { setPhoneChatLevel } from '../phone/level.svelte';

vi.mock('../../../opscenter/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../opscenter/api')>()),
  sessions: { data: [], status: 'ok', refresh: vi.fn(), fetchedAt: 1, error: null, stop() {} },
}));

const apps: Array<ReturnType<typeof mount>> = [];
const settle = async (): Promise<void> => { for (let i = 0; i < 24; i += 1) await Promise.resolve(); flushSync(); };

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class { observe(): void {} unobserve(): void {} disconnect(): void {} };
  setChatDeps({ api: new FakeApi(), feed: new FakeFeed() });
  setPhoneChatLevel('work');
});
afterEach(async () => {
  for (const app of apps.splice(0)) await unmount(app);
  setChatDeps(null);
  document.body.replaceChildren();
});

function draw(props: { sessionId: string; shown: boolean; focusRequest?: number; onTerminal?: () => void }): { root: HTMLElement; props: typeof props } {
  const target = document.createElement('div');
  document.body.appendChild(target);
  const reactive = $state({ onTerminal: () => {}, focusRequest: 0, ...props });
  apps.push(mount(PaneChatFace, { target, props: reactive }));
  flushSync();
  return { root: target, props: reactive };
}

test('a shown face is the chat screen with the slim switch row, not inert', async () => {
  const { root } = draw({ sessionId: 'ses_a', shown: true });
  await settle();
  const face = root.querySelector<HTMLElement>('[data-pane-chat-face]');
  expect(face?.getAttribute('data-sc-shown')).toBe('true');
  expect(face?.hasAttribute('inert')).toBe(false);
  expect(root.querySelector('[data-pane-chat-bar]')).not.toBeNull();
  expect(root.querySelector('.sc-level, [role="radiogroup"], [data-level]')).not.toBeNull();
});

test('a hidden face is inert and reports hidden, so no key or focus reaches it', async () => {
  const { root } = draw({ sessionId: 'ses_a', shown: false });
  await settle();
  const face = root.querySelector<HTMLElement>('[data-pane-chat-face]');
  expect(face?.getAttribute('data-sc-shown')).toBe('false');
  expect(face?.hasAttribute('inert')).toBe(true);
});

test('it takes the shared store of its session as one viewer, and gives it back when it goes', async () => {
  const mine = acquireChat('ses_a');
  const { root } = draw({ sessionId: 'ses_a', shown: true });
  await settle();
  expect(root.querySelector('[data-pane-chat-face]')).not.toBeNull();
  expect(acquireChat('ses_a')).toBe(mine);
  releaseChat('ses_a');
  releaseChat('ses_a');
});

test('the owner\'s flip (one more focus request) puts the keyboard in the message box, once', async () => {
  const live = draw({ sessionId: 'ses_a', shown: false });
  await settle();
  live.props.shown = true;
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  const box = live.root.querySelector<HTMLElement>('textarea, input[type="text"]');
  expect(box).not.toBeNull();
  expect(document.activeElement).toBe(box);
});

test('coming on screen by itself (no flip) takes no focus: a tab change or a zoom closing leaves the keyboard where it was', async () => {
  const other = document.createElement('textarea');
  document.body.append(other);
  const live = draw({ sessionId: 'ses_a', shown: false });
  await settle();
  other.focus();
  live.props.shown = true;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(other);
});

test('a flip takes focus only from the page body or the switch, never from a file editor, and a later status change never steals it', async () => {
  const editor = document.createElement('div');
  editor.setAttribute('contenteditable', 'true');
  editor.tabIndex = 0;
  document.body.append(editor);
  const live = draw({ sessionId: 'ses_a', shown: true });
  await settle();
  editor.focus();
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(editor);
  live.root.querySelector('[data-pane-chat-face]')?.dispatchEvent(new Event('x'));
  await settle();
  expect(document.activeElement).toBe(editor);
  const sw = document.createElement('button');
  sw.setAttribute('data-tool', 'face');
  document.body.append(sw);
  sw.focus();
  live.props.focusRequest = 2;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(live.root.querySelector('textarea'));
});


function drawInStage(props: { sessionId: string; shown: boolean; focusRequest?: number }): { stage: HTMLElement; under: HTMLTextAreaElement; live: ReturnType<typeof draw> } {
  const stage = document.createElement('div');
  const under = document.createElement('textarea');
  under.className = 'xterm-helper-textarea';
  stage.append(under);
  const layer = document.createElement('div');
  layer.setAttribute('data-pane-face', 'chat');
  stage.append(layer);
  document.body.append(stage);
  const live = draw(props);
  layer.append(live.root);
  return { stage, under, live };
}

function otherTerminal(hiddenTab = false): HTMLTextAreaElement {
  const host = document.createElement('div');
  if (hiddenTab) { host.setAttribute('data-tab-pane', 'x'); host.className = 'oc-tabpane-hidden'; host.setAttribute('inert', ''); }
  const input = document.createElement('textarea');
  input.className = 'xterm-helper-textarea';
  host.append(input);
  document.body.append(host);
  return input;
}

test('a flip with another pane\'s terminal focused leaves it there (its input is not free)', async () => {
  const live = drawInStage({ sessionId: 'ses_a', shown: false }).live;
  await settle();
  const other = otherTerminal();
  other.focus();
  live.props.shown = true;
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(other);
});

test('the terminal under the face, and one in a hidden tab, are free: the flip takes the keyboard from them', async () => {
  const a = drawInStage({ sessionId: 'ses_a', shown: false });
  await settle();
  a.under.focus();
  a.live.props.shown = true;
  a.live.props.focusRequest = 1;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(a.live.root.querySelector('textarea:not(.xterm-helper-textarea)'));
  document.body.replaceChildren();
  const b = drawInStage({ sessionId: 'ses_a', shown: false });
  await settle();
  otherTerminal(true).focus();
  b.live.props.shown = true;
  b.live.props.focusRequest = 1;
  flushSync();
  await settle();
  expect(document.activeElement).toBe(b.live.root.querySelector('textarea:not(.xterm-helper-textarea)'));
});

for (const action of ['pointerdown', 'keydown', 'focus'] as const) {
  test(`slow first load: the owner's ${action} in another pane's terminal cancels the waiting request, and the arriving chat never takes the keyboard`, async () => {
    const api = new FakeApi();
    let release = (): void => {};
    api.gates.push(new Promise<void>((resolve) => { release = resolve; }));
    setChatDeps({ api, feed: new FakeFeed() });
    const live = drawInStage({ sessionId: 'ses_a', shown: false }).live;
    await settle();
    live.props.shown = true;
    live.props.focusRequest = 1;
    flushSync();
    await settle();
    const other = otherTerminal();
    if (action === 'pointerdown') other.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    if (action === 'keydown') other.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    other.focus();
    release();
    await settle();
    expect(live.root.querySelector('textarea:not(.xterm-helper-textarea)')).not.toBeNull();
    expect(document.activeElement).toBe(other);
  });
}

test('slow first load and the owner does nothing: the chat takes the keyboard when it arrives', async () => {
  const api = new FakeApi();
  let release = (): void => {};
  api.gates.push(new Promise<void>((resolve) => { release = resolve; }));
  setChatDeps({ api, feed: new FakeFeed() });
  const live = drawInStage({ sessionId: 'ses_a', shown: false }).live;
  await settle();
  live.props.shown = true;
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  release();
  await settle();
  expect(document.activeElement).toBe(live.root.querySelector('textarea:not(.xterm-helper-textarea)'));
});

test('a reload right after the arrival rebuilds the box: the new box takes the keyboard back, unless the owner acted elsewhere meanwhile', async () => {
  const live = drawInStage({ sessionId: 'ses_a', shown: false }).live;
  await settle();
  live.props.shown = true;
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  const first = live.root.querySelector<HTMLElement>('textarea:not(.xterm-helper-textarea)');
  expect(document.activeElement).toBe(first);
  const store = acquireChat('ses_a');
  store.win.phase = 'loading';
  flushSync();
  await settle();
  expect(first?.isConnected).toBe(false);
  store.win.phase = 'ready';
  flushSync();
  await settle();
  expect(document.activeElement).toBe(live.root.querySelector('textarea:not(.xterm-helper-textarea)'));
  releaseChat('ses_a');
});

test('...and a reload after the owner clicked elsewhere takes nothing', async () => {
  const live = drawInStage({ sessionId: 'ses_a', shown: false }).live;
  await settle();
  live.props.shown = true;
  live.props.focusRequest = 1;
  flushSync();
  await settle();
  const store = acquireChat('ses_a');
  store.win.phase = 'loading';
  flushSync();
  await settle();
  const other = otherTerminal();
  other.dispatchEvent(new Event('pointerdown', { bubbles: true }));
  other.focus();
  store.win.phase = 'ready';
  flushSync();
  await settle();
  expect(document.activeElement).toBe(other);
  releaseChat('ses_a');
});
