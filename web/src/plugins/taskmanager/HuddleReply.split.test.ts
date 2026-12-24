/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

const calls = vi.hoisted(() => ({ sent: [] as Array<{ text: string; quiet: boolean }>, hold: false, ok: true as boolean, release: null as null | (() => void), answer: { item: { id: 5 } } as unknown }));
vi.mock('./huddle.svelte', async (importOriginal) => {
  const real = await importOriginal<typeof import('./huddle.svelte')>();
  return {
    ...real,
    reply: async (_item: unknown, text: string, _ids: unknown, _tell: unknown, quiet: boolean, onAnswer?: (answer: unknown) => void) => {
      calls.sent.push({ text, quiet: !!quiet });
      if (calls.hold) await new Promise<void>((done) => { calls.release = done; });
      if (calls.ok) onAnswer?.(calls.answer);
      return calls.ok;
    },
  };
});

vi.mock('./task-submit', async (importOriginal) => ({ ...(await importOriginal<typeof import('./task-submit')>()), submitNow: async (_list: string, save: () => Promise<unknown>) => { await save(); } }));

import HuddleReply from './HuddleReply.svelte';
import { BODY_OPTIONS, DEFAULT_BODY_OPTIONS, type BodyOptions } from './task-manager-body-options';
import type { HuddleItem } from './huddle-model';

import { PEEK_CONTEXT, type PeekContext } from './peek/peek-context';
import { readDraft, saveDraft } from './peek/reply-drafts';
import { clearPeekNotice, peekNoticeOf, replacePeekNotice } from './peek/peek-notices.svelte';

const SPLIT: BodyOptions = { ...DEFAULT_BODY_OPTIONS, tabbedDetail: true, replySplit: true };
const item = { id: 5, list: 'all', thread: [], unread: true } as unknown as HuddleItem;
const apps: object[] = [];

afterEach(() => {
  while (apps.length) unmount(apps.pop()!, { outro: false });
  document.body.replaceChildren();
  calls.sent.length = 0;
  calls.hold = false;
  calls.ok = true;
  saveDraft(5, '');
});

function draw(options?: BodyOptions, props: { item: typeof item } = { item }): HTMLElement {
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(HuddleReply, { target, props, context: new Map(options ? [[BODY_OPTIONS, options]] : []) }));
  flushSync();
  return target;
}

const field = (box: HTMLElement): HTMLTextAreaElement => box.querySelector('[data-huddle-reply]') as HTMLTextAreaElement;

async function type(box: HTMLElement, text: string): Promise<void> {
  const input = field(box);
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
  await tick();
}

const main = (box: HTMLElement) => box.querySelector('.oc-split > [data-btn]') as HTMLButtonElement;
const picker = (box: HTMLElement) => box.querySelector('.oc-split__select') as HTMLSelectElement;

describe('split reply box', () => {
  test('one split button replaces the reply, comment and mark read keys', () => {
    const box = draw(SPLIT);
    expect(main(box).textContent).toBe('reply');
    expect(box.querySelector('[data-task-manager-comment]')).toBeNull();
    expect(box.querySelector('[data-task-manager-mark-read]')).toBeNull();
    expect([...picker(box).options].map((o) => o.value)).toEqual(['reply', 'comment']);
  });

  test('reply sends a reply; the caret switches to comment, which sends a quiet comment; after a send it is reply again', async () => {
    const box = draw(SPLIT);
    await type(box, 'first');
    main(box).click();
    await vi.waitFor(() => expect(calls.sent).toEqual([{ text: 'first', quiet: false }]));
    await new Promise((done) => setTimeout(done, 0));

    picker(box).value = 'comment';
    picker(box).dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    expect(main(box).textContent).toBe('comment');
    await type(box, 'a note');
    main(box).click();
    await vi.waitFor(() => expect(calls.sent.at(-1)).toEqual({ text: 'a note', quiet: true }));
    flushSync();
    expect(main(box).textContent).not.toBe('comment');
    expect(picker(box).value).toBe('reply');
  });

  test('Enter sends what the split says: a comment while comment is picked', async () => {
    const box = draw(SPLIT);
    picker(box).value = 'comment';
    picker(box).dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    await type(box, 'quiet one');
    field(box).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(calls.sent).toEqual([{ text: 'quiet one', quiet: true }]));
  });

  test('the box grows to three lines and then scrolls, only in the split host', () => {
    const sheet = readFileSync(resolve(process.cwd(), 'src/plugins/taskmanager/HuddleReply.svelte'), 'utf8');
    expect(sheet).toMatch(/\.hdt-input--rows3 \{[^}]*max-height: calc\(3lh \+ 2 \* var\(--oc-space-0-5\)\);[^}]*overflow-y: auto/);
    expect(field(draw(SPLIT)).classList.contains('hdt-input--rows3')).toBe(true);
    expect(field(draw()).classList.contains('hdt-input--rows3')).toBe(false);
  });

  test('every other host keeps its reply and comment keys, and its mark read', () => {
    const box = draw();
    expect(box.querySelector('.oc-split')).toBeNull();
    expect(box.querySelector('[data-task-manager-comment="5"]')).not.toBeNull();
    expect(box.querySelector('[data-task-manager-mark-read="5"]')).not.toBeNull();
  });
});

function drawKept(peek?: PeekContext): { host: HTMLElement; app: object } {
  const host = document.body.appendChild(document.createElement('div'));
  const app = mount(HuddleReply, { target: host, props: { item, keepDraft: true }, context: new Map(peek ? [[PEEK_CONTEXT, peek]] : []) });
  apps.push(app);
  flushSync();
  return { host, app };
}

function enter(host: HTMLElement): void {
  field(host).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
}

async function answerHeld(): Promise<void> {
  await vi.waitFor(() => expect(calls.release).not.toBeNull());
  calls.release?.();
  calls.release = null;
  await new Promise((done) => setTimeout(done, 0));
  await tick();
}

describe('the reply box inside the Task Manager pop-over (keepDraft)', () => {
  test('a refused reply puts the words back in the box and keeps them as the draft', async () => {
    calls.ok = false;
    const { host } = drawKept();
    await type(host, 'my words');
    enter(host);
    await tick();
    expect(field(host).value).toBe('');
    await new Promise((done) => setTimeout(done, 0));
    await tick();
    expect(field(host).value).toBe('my words');
    expect(readDraft(5)).toBe('my words');
  });

  test('a refusal that arrives after the box was closed restores the text as the task\'s draft, and the next box opens with it', async () => {
    calls.ok = false;
    calls.hold = true;
    const { host, app } = drawKept();
    await type(host, 'lost words');
    enter(host);
    await tick();
    expect(readDraft(5)).toBe('');
    unmount(app, { outro: false });
    apps.splice(apps.indexOf(app), 1);
    await answerHeld();
    expect(readDraft(5)).toBe('lost words');
    expect(field(drawKept().host).value).toBe('lost words');
  });

  test('a refusal that arrives after the box was closed replaces the task\'s older kept notice', async () => {
    calls.ok = false;
    calls.hold = true;
    replacePeekNotice(5, 'refused. kept: earlier words');
    const { host, app } = drawKept();
    await type(host, 'later words');
    enter(host);
    await tick();
    unmount(app, { outro: false });
    apps.splice(apps.indexOf(app), 1);
    await answerHeld();
    expect(peekNoticeOf(5)).toContain('later words');
    expect(peekNoticeOf(5)).not.toContain('earlier words');
    clearPeekNotice(5);
  });

  test('a box opened again while the send was out takes the restored text', async () => {
    calls.ok = false;
    calls.hold = true;
    const first = drawKept();
    await type(first.host, 'words in flight');
    enter(first.host);
    await tick();
    unmount(first.app, { outro: false });
    apps.splice(apps.indexOf(first.app), 1);
    const second = drawKept();
    await answerHeld();
    expect(field(second.host).value).toBe('words in flight');
  });

  test('the server\'s answer of a send goes to the pop-over, so the reply shows at once', async () => {
    const landed = vi.fn();
    const { host } = drawKept({ landed, reread: vi.fn() });
    await type(host, 'sent words');
    enter(host);
    await vi.waitFor(() => expect(landed).toHaveBeenCalledWith(calls.answer));
  });

  test('keyboard focus returns to the box after the send key was pressed (the key disables itself)', async () => {
    calls.hold = true;
    const { host } = drawKept();
    await type(host, 'sent words');
    const key = host.querySelector('[data-task-manager-submit-look]') as HTMLButtonElement;
    key.focus();
    key.click();
    await tick();
    await answerHeld();
    expect(document.activeElement).toBe(field(host));
  });
});

describe('the box gives the keyboard back after a send only while the owner is still in the form', () => {
  async function sendHeld(): Promise<{ host: HTMLElement; input: HTMLTextAreaElement }> {
    calls.hold = true;
    const host = draw();
    const input = field(host);
    input.focus();
    await type(host, 'hello');
    input.form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    for (let i = 0; i < 5; i += 1) { await Promise.resolve(); await tick(); }
    return { host, input };
  }

  test('a click into a terminal while the server thinks keeps the keyboard there (RED before: the answer pulled it back)', async () => {
    const { input } = await sendHeld();
    const terminal = document.body.appendChild(document.createElement('textarea'));
    terminal.focus();
    calls.release?.();
    for (let i = 0; i < 5; i += 1) { await Promise.resolve(); await tick(); }
    expect(document.activeElement).toBe(terminal);
    expect(document.activeElement).not.toBe(input);
  });

  test('with the owner still in the form, the box has the keyboard after the answer', async () => {
    const { input } = await sendHeld();
    calls.release?.();
    for (let i = 0; i < 5; i += 1) { await Promise.resolve(); await tick(); }
    expect(document.activeElement).toBe(input);
  });
});

describe('the draft survives what the server sends (#3587 fix 1, Joe (ccsliinc), 2026-12-18: a background update cleared what he was typing)', () => {
  const other = { ...item, id: 41 };
  afterEach(() => { saveDraft(41, ''); saveDraft(42, ''); });

  test('a remount of the same task (its row drawn again) keeps the typed words, with no keepDraft', async () => {
    const first = draw(undefined, { item: other });
    await type(first, 'half a thought');
    unmount(apps.pop()!, { outro: false });
    first.remove();
    expect(field(draw(undefined, { item: { ...other, thread: [] } })).value).toBe('half a thought');
  });

  test('a push that replaces the item object never touches the box', async () => {
    const cell = new SvelteMap<'item', typeof item>([['item', other]]);
    const box = draw(undefined, { get item() { return cell.get('item') as typeof item; } });
    await type(box, 'typing while it updates');
    cell.set('item', { ...other, unread: false });
    flushSync();
    await tick();
    expect(field(box).value).toBe('typing while it updates');
  });

  test('each task has its own draft, and a successful send forgets only the sent one', async () => {
    const a = draw(undefined, { item: other });
    await type(a, 'for forty-one');
    const b = draw(undefined, { item: { ...item, id: 42 } });
    expect(field(b).value).toBe('');
    await type(b, 'for forty-two');
    (b.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() => expect(calls.sent).toEqual([{ text: 'for forty-two', quiet: false }]));
    await tick();
    expect(field(draw(undefined, { item: { ...item, id: 42 } })).value).toBe('');
    expect(field(a).value).toBe('for forty-one');
  });
});

describe('a sent reply leaves every box of the task (item 2935, Joe (ccsliinc), 2026-12-19: a sent reply came back into the box)', () => {
  test('two boxes for one task: a successful send in one empties the other and the stored draft', async () => {
    const row = draw(undefined);
    await type(row, 'sent words');
    const popover = draw(undefined);
    expect(field(popover).value).toBe('sent words');
    enter(row);
    await vi.waitFor(() => expect(calls.sent).toEqual([{ text: 'sent words', quiet: false }]));
    await new Promise((done) => setTimeout(done, 0));
    flushSync();
    await tick();
    expect(field(row).value).toBe('');
    expect(field(popover).value).toBe('');
    expect(readDraft(5)).toBe('');
  });

  test('a refused send still gives the words back to every box', async () => {
    calls.ok = false;
    const row = draw(undefined);
    await type(row, 'refused words');
    const popover = draw(undefined);
    enter(row);
    await vi.waitFor(() => expect(calls.sent.length).toBe(1));
    await new Promise((done) => setTimeout(done, 0));
    flushSync();
    await tick();
    expect(field(row).value).toBe('refused words');
    expect(field(popover).value).toBe('refused words');
  });
});
