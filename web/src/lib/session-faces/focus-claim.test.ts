/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { focusIsFree, keyboardMayLand, NAVIGATION_BEGIN_EVENT, noteKeyboardRequest, watchOwnerElsewhere } from './focus-claim';

afterEach(() => { vi.useRealTimers(); document.body.replaceChildren(); });

function place(html: string): [HTMLElement, Element] {
  const face = document.createElement('div');
  document.body.append(face);
  const holder = document.createElement('div');
  holder.innerHTML = html;
  document.body.append(holder);
  return [face, holder.firstElementChild as Element];
}

test('a session row or a tab is a free spot', () => {
  const [face, row] = place('<div class="session-sidebar-row" tabindex="0"></div>');
  expect(focusIsFree(row, face)).toBe(true);
  const [face2, tab] = place('<button role="tab"></button>');
  expect(focusIsFree(tab, face2)).toBe(true);
});

test('the rename field inside a session row or a tab is never free, nor any input, textarea, select or editable element', () => {
  for (const html of [
    '<div class="session-sidebar-row"><input type="text"></div>',
    '<div role="tab"><input></div>',
    '<div class="session-sidebar-row"><textarea></textarea></div>',
    '<div role="tab"><select></select></div>',
    '<div class="session-sidebar-row"><span contenteditable="true"></span></div>',
  ]) {
    const [face, wrapper] = place(html);
    const inner = wrapper.querySelector('input, textarea, select, [contenteditable]') as Element;
    expect(focusIsFree(inner, face), html).toBe(false);
  }
});

function press(target: Element, key = 'a'): void {
  target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

test('typing on the sidebar row the owner clicked does not cancel a waiting request; a key in a field, another pane or the page does', () => {
  const [face, row] = place('<div class="session-sidebar-row" tabindex="0"><input></div>');
  let cancelled = 0;
  const stop = watchOwnerElsewhere(face, () => { cancelled += 1; });
  press(row);
  expect(cancelled).toBe(0);
  press(row.querySelector('input') as Element);
  expect(cancelled).toBe(1);
  const other = document.createElement('button');
  document.body.append(other);
  press(other);
  expect(cancelled).toBe(2);
  stop();
});

function focusNew(html: string): HTMLElement {
  const holder = document.createElement('div');
  holder.innerHTML = html;
  document.body.append(holder);
  const el = holder.firstElementChild as HTMLElement;
  el.tabIndex = el.tabIndex < 0 ? 0 : el.tabIndex;
  el.focus();
  return el;
}

test('the landing rule: what held focus AT the owner\'s gesture never blocks it, unless it is inside a layer still open (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  for (const html of ['<input type="text">', '<button></button>', '<a href="#x">x</a>', '<div class="session-sidebar-row"></div>']) {
    const held = focusNew(html);
    noteKeyboardRequest(true);
    expect(keyboardMayLand(face), html).toBe(true);
    held.remove();
  }
});

test('a gesture from a control INSIDE an open window, menu or palette: the keys stay in that layer until it closes, then the session gets the keyboard (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  for (const html of ['<div role="dialog"><button></button></div>', '<div aria-modal="true"><button></button></div>', '<div class="modal-overlay"><button></button></div>']) {
    const layer = focusNew(html);
    const inner = (layer.querySelector('button, input') ?? layer) as HTMLElement;
    inner.focus();
    noteKeyboardRequest(true);
    expect(keyboardMayLand(face), html + ' still open').toBe(false);
    layer.remove();
    expect(keyboardMayLand(face), html + ' closed').toBe(true);
  }
});

test('a gesture from the search box while its results show (it is a combobox then) hands the keyboard over (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  const search = focusNew('<input type="text" role="combobox">');
  noteKeyboardRequest(true);
  expect(keyboardMayLand(face)).toBe(true);
  search.remove();
});

test('a gesture from a menu item he chose (the flip, a row menu) is the gesture\'s own spot: the menu closes on the choice and the keyboard lands (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  const item = focusNew('<div role="menu"><button role="menuitemcheckbox"></button></div>').querySelector('button') as HTMLElement;
  item.focus();
  noteKeyboardRequest(true);
  expect(keyboardMayLand(face)).toBe(true);
  noteKeyboardRequest(false);
  expect(keyboardMayLand(face), 'automatic: a menu is never free').toBe(false);
  item.closest('[role="menu"]')?.remove();
});

test('an AUTOMATIC request (a restart finishing, the open session ending) never takes the keyboard from a field or a layer, and takes it when focus is free (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  for (const html of ['<input type="text">', '<textarea></textarea>', '<div role="dialog"><button></button></div>', '<input role="combobox">']) {
    const el = focusNew(html);
    const inner = (el.querySelector('button') ?? el) as HTMLElement;
    inner.focus();
    noteKeyboardRequest(false);
    expect(keyboardMayLand(face), html).toBe(false);
    el.remove();
  }
  for (const html of ['<button></button>', '<div class="session-sidebar-row"></div>', '<a href="#x">x</a>']) {
    const el = focusNew(html);
    noteKeyboardRequest(false);
    expect(keyboardMayLand(face), html).toBe(true);
    el.remove();
  }
  const box = document.createElement('div');
  box.innerHTML = '<div data-pane-chat-face><textarea></textarea></div>';
  face.append(box);
  (box.querySelector('textarea') as HTMLElement).focus();
  noteKeyboardRequest(false);
  expect(keyboardMayLand(face), 'the chat box of the pane that just ended').toBe(true);
  box.remove();
});

test('the navigation door: an event with no detail, or gesture false, is automatic; only gesture true records the held spot (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  const field = focusNew('<input type="text">');
  window.dispatchEvent(new CustomEvent(NAVIGATION_BEGIN_EVENT));
  expect(keyboardMayLand(face), 'no detail').toBe(false);
  window.dispatchEvent(new CustomEvent(NAVIGATION_BEGIN_EVENT, { detail: { gesture: false } }));
  expect(keyboardMayLand(face), 'gesture false').toBe(false);
  window.dispatchEvent(new CustomEvent(NAVIGATION_BEGIN_EVENT, { detail: { gesture: true } }));
  expect(keyboardMayLand(face), 'gesture true').toBe(true);
  field.remove();
});

test('search, Enter, then a press or a Tab back into the same field is his own move; typing on without one still hands over (#3515, item 3)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  const field = focusNew('<input type="text">') as HTMLInputElement;
  noteKeyboardRequest(true);
  expect(keyboardMayLand(face), 'typing on, no press').toBe(true);
  field.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  expect(keyboardMayLand(face), 'pressed back into the field').toBe(false);
  noteKeyboardRequest(true);
  expect(keyboardMayLand(face)).toBe(true);
  const other = focusNew('<button></button>');
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
  field.focus();
  expect(keyboardMayLand(face), 'tabbed back into the field').toBe(false);
  field.remove();
  other.remove();
});

test('the landing rule: a field, a menu, a dialog, the palette or another pane the owner moved into AFTER the request keeps the keyboard (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  for (const html of ['<input type="text">', '<textarea></textarea>', '<div role="menu"><button></button></div>', '<div role="dialog"><button></button></div>', '<input role="combobox">', '<div aria-modal="true"><button></button></div>']) {
    noteKeyboardRequest(true);
    const el = focusNew(html);
    const target = el.matches('input, textarea') ? el : (el.querySelector('button') ?? el);
    (target as HTMLElement).focus();
    expect(keyboardMayLand(face), html).toBe(false);
    el.remove();
  }
});

test('the landing rule: a page that dropped focus (the held element removed) is not the owner moving, and a request older than the bound falls back to the old rule (#3515)', () => {
  const face = document.createElement('div');
  document.body.append(face);
  const held = focusNew('<button></button>');
  noteKeyboardRequest(true);
  held.remove();
  expect(keyboardMayLand(face)).toBe(true);
  const field = focusNew('<input type="text">');
  const later = Date.now() + 26_000;
  const real = Date.now;
  Date.now = () => later;
  try { expect(keyboardMayLand(face)).toBe(false); } finally { Date.now = real; }
  field.remove();
});

test('a focus change to the element the request came from (a toast button, the search box) never cancels a waiting request, a new field does (#3515)', () => {
  const [face] = place('<div></div>');
  const search = focusNew('<input type="text">');
  noteKeyboardRequest(true);
  let cancelled = 0;
  const stop = watchOwnerElsewhere(face, () => { cancelled += 1; }, false);
  search.blur();
  search.focus();
  expect(cancelled).toBe(0);
  focusNew('<input type="text">');
  expect(cancelled).toBe(1);
  stop();
});

test('a request older than its fresh window still lands on the "+" key, and the owner\'s own later move still wins however old it is', () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-16T10:00:00Z'));
  const [face, plus] = place('<button type="button" data-tool="new-agent"></button>');
  const [, field] = place('<textarea></textarea>');
  noteKeyboardRequest(true);
  vi.setSystemTime(new Date('2026-12-16T10:01:00Z'));
  (plus as HTMLElement).focus();
  expect(keyboardMayLand(face)).toBe(true);
  (field as HTMLElement).focus();
  expect(keyboardMayLand(face)).toBe(false);
});
