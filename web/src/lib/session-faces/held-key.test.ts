/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { muteHeldKeys, resetHeldKeys } from './held-key';
import { choosePaneFace, resetPaneFaces } from './pane-face.svelte';

let seen: string[] = [];
let box: HTMLTextAreaElement;

beforeEach(() => {
  seen = [];
  resetHeldKeys();
  resetPaneFaces();
  box = document.createElement('textarea');
  document.body.append(box);
  for (const type of ['keydown', 'keypress', 'keyup', 'beforeinput']) {
    box.addEventListener(type, (event) => seen.push(`${type}:${(event as KeyboardEvent).key ?? ''}${(event as KeyboardEvent).repeat ? ':repeat' : ''}`));
  }
});
afterEach(() => {
  document.body.replaceChildren();
  window.dispatchEvent(new Event('blur'));
});

function key(type: 'keydown' | 'keypress' | 'keyup', k: string, repeat = false, metaKey = false): KeyboardEvent {
  const event = new KeyboardEvent(type, { key: k, repeat, metaKey, bubbles: true, cancelable: true });
  box.dispatchEvent(event);
  return event;
}

describe('a held Enter or Space that flipped the pane', () => {
  for (const k of ['Enter', ' ']) {
    test(`${JSON.stringify(k)}: the repeats after the flip reach no face, a fresh press afterwards works at once`, async () => {
      key('keydown', k);
      await choosePaneFace(7, 'chat');
      seen = [];
      const first = key('keydown', k, true);
      key('keypress', k, true);
      key('keydown', k, true);
      expect(seen).toEqual([]);
      expect(first.defaultPrevented).toBe(true);
      key('keyup', k);
      expect(seen).toEqual([]);
      key('keydown', k);
      key('keyup', k);
      expect(seen).toEqual([`keydown:${k}`, `keyup:${k}`]);
    });
  }

  test('the same holds on the way back to the terminal', async () => {
    key('keydown', 'Enter');
    await choosePaneFace(7, 'terminal');
    seen = [];
    key('keydown', 'Enter', true);
    expect(seen).toEqual([]);
  });

  test('the window losing focus ends the mute (the release may never be seen)', async () => {
    key('keydown', 'Enter');
    await choosePaneFace(7, 'chat');
    window.dispatchEvent(new Event('blur'));
    seen = [];
    key('keydown', 'Enter', true);
    expect(seen).toEqual(['keydown:Enter:repeat']);
  });

  test('a fresh press ends a mute whose keyup was missed', () => {
    key('keydown', 'Enter');
    muteHeldKeys();
    seen = [];
    key('keydown', 'Enter');
    expect(seen).toEqual(['keydown:Enter']);
  });

  test('a key that was not down at the flip mutes nothing, and other keys are never touched', async () => {
    key('keydown', 'Enter');
    key('keyup', 'Enter');
    await choosePaneFace(7, 'chat');
    seen = [];
    key('keydown', 'Enter');
    key('keydown', 'a');
    expect(seen).toEqual(['keydown:Enter', 'keydown:a']);
    key('keyup', 'Enter');
    seen = [];
    key('keydown', 'Enter');
    muteHeldKeys();
    key('keydown', 'b');
    expect(seen).toEqual(['keydown:Enter', 'keydown:b']);
  });
});

function insertion(inputType: string, data: string | null): InputEvent {
  const event = new InputEvent('beforeinput', { inputType, data, bubbles: true, cancelable: true });
  box.dispatchEvent(event);
  return event;
}

describe('review round 5: a key chord with Cmd, and typing while a key is muted', () => {
  test('Cmd+Enter leaves no Enter held (macOS sends no keyup for it), so a later flip mutes nothing and typing arrives', async () => {
    key('keydown', 'Meta');
    key('keydown', 'Enter', false, true);
    key('keyup', 'Meta');
    await choosePaneFace(7, 'chat');
    seen = [];
    const typed = insertion('insertText', 'h');
    key('keydown', 'Enter');
    expect(typed.defaultPrevented).toBe(false);
    expect(seen).toEqual(['beforeinput:', 'keydown:Enter']);
  });

  test('Cmd+Space the same', async () => {
    key('keydown', ' ', false, true);
    await choosePaneFace(7, 'chat');
    expect(insertion('insertText', 'x').defaultPrevented).toBe(false);
    expect(key('keydown', ' ').defaultPrevented).toBe(false);
  });

  test('an Enter pressed before Cmd and still held when Cmd is released is forgotten on the Meta keyup', async () => {
    key('keydown', 'Enter');
    key('keydown', 'Meta');
    key('keyup', 'Meta');
    await choosePaneFace(7, 'chat');
    expect(insertion('insertLineBreak', null).defaultPrevented).toBe(false);
  });

  test('a Cmd tap while Enter is muted forgets what is down but the muted Enter stays muted until its own release', async () => {
    key('keydown', 'Enter');
    await choosePaneFace(7, 'chat');
    key('keydown', 'Meta');
    key('keyup', 'Meta');
    expect(insertion('insertLineBreak', null).defaultPrevented).toBe(true);
    expect(key('keydown', 'Enter', true).defaultPrevented).toBe(true);
  });

  test('a muted Enter swallows only the line break it would make; other typing is never swallowed', async () => {
    key('keydown', 'Enter');
    await choosePaneFace(7, 'chat');
    expect(insertion('insertText', 'a').defaultPrevented).toBe(false);
    expect(insertion('insertFromPaste', 'pasted').defaultPrevented).toBe(false);
    expect(insertion('insertLineBreak', null).defaultPrevented).toBe(true);
    expect(insertion('insertParagraph', null).defaultPrevented).toBe(true);
    expect(insertion('insertText', ' ').defaultPrevented).toBe(false);
  });

  test('a muted Space swallows only a single space', async () => {
    key('keydown', ' ');
    await choosePaneFace(7, 'chat');
    expect(insertion('insertText', ' ').defaultPrevented).toBe(true);
    expect(insertion('insertText', 'b').defaultPrevented).toBe(false);
    expect(insertion('insertLineBreak', null).defaultPrevented).toBe(false);
  });

  test('a key whose release was never seen (an iframe, another capture listener) stops counting as held after a while', async () => {
    const now = vi.spyOn(performance, 'now');
    now.mockReturnValue(1000);
    key('keydown', 'Enter');
    now.mockReturnValue(1000 + 10_000);
    await choosePaneFace(7, 'chat');
    expect(insertion('insertLineBreak', null).defaultPrevented).toBe(false);
    now.mockRestore();
  });

  test('a key that is truly held and repeating still counts', async () => {
    const now = vi.spyOn(performance, 'now');
    now.mockReturnValue(1000);
    key('keydown', 'Enter');
    now.mockReturnValue(4000);
    key('keydown', 'Enter', true);
    now.mockReturnValue(4200);
    await choosePaneFace(7, 'chat');
    expect(key('keydown', 'Enter', true).defaultPrevented).toBe(true);
    now.mockRestore();
  });
});
