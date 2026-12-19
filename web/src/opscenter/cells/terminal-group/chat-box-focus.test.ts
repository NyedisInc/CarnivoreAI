/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { noteKeyboardRequest } from '../../../lib/session-faces/focus-claim';
import { landChatBoxKeyboard } from './chat-box-focus';

const TAB = 'widget:core.sessionchat';

function chatPane(hidden = false): HTMLTextAreaElement {
  const pane = document.createElement('div');
  pane.dataset.tabPane = TAB;
  if (hidden) pane.classList.add('oc-tabpane-hidden');
  const box = document.createElement('textarea');
  box.setAttribute('data-sc-input', '');
  pane.append(box);
  document.body.append(pane);
  return box;
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); document.body.replaceChildren(); });

test('focuses the box that is already drawn, from the menu item or row the request left focus in', () => {
  const row = document.createElement('button');
  row.className = 'session-sidebar-row';
  document.body.append(row);
  row.focus();
  noteKeyboardRequest(true);
  const box = chatPane();
  landChatBoxKeyboard(TAB);
  expect(document.activeElement).toBe(box);
});

test('waits for a box that is drawn a moment later, and not for a pane that is hidden', async () => {
  noteKeyboardRequest(true);
  landChatBoxKeyboard(TAB);
  const hidden = chatPane(true);
  await vi.advanceTimersByTimeAsync(200);
  expect(document.activeElement).not.toBe(hidden);
  hidden.closest('[data-tab-pane]')!.classList.remove('oc-tabpane-hidden');
  await vi.advanceTimersByTimeAsync(100);
  expect(document.activeElement).toBe(hidden);
});

test('leaves the keyboard in a field the owner moved into after the request', () => {
  noteKeyboardRequest(true);
  const mine = document.createElement('input');
  document.body.append(mine);
  mine.focus();
  chatPane();
  landChatBoxKeyboard(TAB);
  expect(document.activeElement).toBe(mine);
});

test('stops waiting when asked', async () => {
  noteKeyboardRequest(true);
  const stop = landChatBoxKeyboard(TAB);
  stop();
  const box = chatPane();
  await vi.advanceTimersByTimeAsync(500);
  expect(document.activeElement).not.toBe(box);
});
