/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { ApiError } from '../sdk';
import ChatScreen from './ChatScreen.svelte';
import { drafts } from './drafts.svelte';
import { SendLedger, sends } from './sends.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, cursorAt, ev, page, row } from './fixtures/chat';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 30; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 5));
  flushSync();
};
const gate = (): { p: Promise<void>; open: () => void } => {
  let open = (): void => {};
  const p = new Promise<void>((resolve) => { open = resolve; });
  return { p, open };
};

beforeEach(() => {
  drafts.clear();
  sends.reset();
});
afterEach(() => { document.body.innerHTML = ''; });

async function screen(api: FakeApi = new FakeApi(), name: string | null = null) {
  const feed = new FakeFeed();
  const a = new ChatStore('ses_1', { api, feed });
  const b = new ChatStore('ses_2', { api, feed });
  a.start();
  b.start();
  await settle();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const props = $state({ store: a, level: 'work' as const, sessionName: name });
  const sel = { set: (next: ChatStore): void => { props.store = next; flushSync(); } };
  const app = mount(ChatScreen, { target, props });
  await settle();
  const input = (): HTMLTextAreaElement => target.querySelector('[data-sc-input]') as HTMLTextAreaElement;
  const type = (value: string): void => { input().value = value; input().dispatchEvent(new Event('input', { bubbles: true })); flushSync(); };
  const enter = (): void => { input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); flushSync(); };
  return { a, b, sel, app, input, type, enter, target, feed };
}

describe('one message is sent once', () => {
  test('switching to another session and back mid send, then pressing Enter again, sends once', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    const g = gate();
    const real = api.send.bind(api);
    api.send = async (x, t, id) => { await g.p; return real(x, t, id); };
    s.type('deploy it');
    s.enter();
    s.sel.set(s.b);
    await settle();
    s.sel.set(s.a);
    await settle();
    s.enter();
    g.open();
    await settle();
    expect(api.of('send')).toEqual(['send ses_1 deploy it']);
    expect(s.input().value).toBe('');
  });

  test('a box mounted again mid send does not send it twice, and empties when the send succeeds', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    const g = gate();
    const real = api.send.bind(api);
    api.send = async (x, t, id) => { await g.p; return real(x, t, id); };
    s.type('deploy it');
    s.enter();
    unmount(s.app, { outro: false });
    const target = document.createElement('div');
    document.body.appendChild(target);
    mount(ChatScreen, { target, props: { store: s.a, level: 'work' } });
    await settle();
    (target.querySelector('[data-sc-input]') as HTMLTextAreaElement).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    g.open();
    await settle();
    expect(api.of('send')).toHaveLength(1);
    expect((target.querySelector('[data-sc-input]') as HTMLTextAreaElement).value).toBe('');
  });

  test('two views of one session show one draft and one send', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    const second = document.createElement('div');
    document.body.appendChild(second);
    mount(ChatScreen, { target: second, props: { store: s.a, level: 'work' } });
    await settle();
    s.type('same words');
    expect((second.querySelector('[data-sc-input]') as HTMLTextAreaElement).value).toBe('same words');
  });
});

describe('text is never deleted', () => {
  test('text typed while a send is in flight survives the send', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    const g = gate();
    const real = api.send.bind(api);
    api.send = async (x, t, id) => { await g.p; return real(x, t, id); };
    s.type('first');
    s.enter();
    s.type('first and a second thought');
    g.open();
    await settle();
    expect(s.input().value).toBe('and a second thought');
  });

  test('a refused send keeps the text', async () => {
    const api = new FakeApi();
    api.sendError = new ApiError('the session is busy', 409, 'session_busy');
    const s = await screen(api);
    s.type('keep me');
    s.enter();
    await settle();
    expect(s.input().value).toBe('keep me');
    expect(s.target.querySelector('[data-sc-refused]')).not.toBeNull();
  });

  test('a draft survives a reload: a new box over the same storage shows it', async () => {
    const s = await screen();
    s.type('half a thought');
    unmount(s.app, { outro: false });
    const target = document.createElement('div');
    document.body.appendChild(target);
    mount(ChatScreen, { target, props: { store: s.a, level: 'work' } });
    await settle();
    expect((target.querySelector('[data-sc-input]') as HTMLTextAreaElement).value).toBe('half a thought');
  });
});

describe('the session in front of the box', () => {
  test('a change of session drops focus, keeps each draft with its own session, and the keystrokes after it go nowhere', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    s.input().focus();
    s.type('delete the st');
    expect(document.activeElement).toBe(s.input());
    s.sel.set(s.b);
    await settle();
    expect(document.activeElement).not.toBe(s.input());
    expect(s.input().value).toBe('');
    expect(drafts.get('ses_1')).toBe('delete the st');
    s.sel.set(s.a);
    await settle();
    expect(s.input().value).toBe('delete the st');
    expect(api.of('send')).toHaveLength(0);
  });

  test('the placeholder names the session', async () => {
    const s = await screen(new FakeApi(), 'billing api');
    expect(s.input().getAttribute('placeholder')).toBe('message billing api');
  });
});

describe('states', () => {
  test('a new session with no transcript still has a message box', async () => {
    const api = new FakeApi();
    api.state = async () => { throw new ApiError('no transcript yet', 409, 'transcript_unavailable'); };
    const s = await screen(api);
    expect(s.input()).not.toBeNull();
    expect(s.target.querySelector('[data-sc-phase]')?.getAttribute('data-sc-phase')).toBe('ready');
  });

  test('a prompt whose text is ready but empty says so, never "reading this message"', async () => {
    const api = new FakeApi();
    api.newest = page([ev(10, 'prompt', { origin: 'queued' })], { next: cursorAt(100) });
    api.body = async () => ({ body: '', truncated: false, withheld: null });
    const s = await screen(api);
    const log = s.target.querySelector('[data-sc-log]')?.textContent ?? '';
    expect(log).not.toContain('reading this message');
    expect(log).toContain('no text to show');
  });

  test('an ended session says so under the box, and a stalled send offers try again', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const own = new SendLedger({ drafts, newId: () => 'id-1', wait: async () => {}, jitter: () => 0 });
    const store = new ChatStore('ses_1', { api, feed, row: () => ({ activity_status: 'dead' }), sends: own });
    store.start();
    await settle();
    const target = document.createElement('div');
    document.body.appendChild(target);
    mount(ChatScreen, { target, props: { store, level: 'work' } });
    await settle();
    expect(target.querySelector('[data-sc-ended]')).not.toBeNull();
    api.send = async () => { throw new TypeError('Failed to fetch'); };
    own.noteRows('ses_1', api, [row('x', 'queued', { client_id: null })]);
    drafts.set('ses_1', 'hello');
    await store.send('hello');
    await settle();
    expect(target.querySelector('[data-sc-refused] button')).not.toBeNull();
  });

  test('sign-out clears the drafts', async () => {
    drafts.set('ses_1', 'secret plan');
    globalThis.dispatchEvent(new Event('logged-out'));
    expect(drafts.get('ses_1')).toBe('');
  });
});

describe('Enter sends only on a real press', () => {
  const key = (s: Awaited<ReturnType<typeof screen>>, init: KeyboardEventInit): boolean => {
    const allowed = s.input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...init }));
    flushSync();
    return allowed;
  };

  test('a held Enter (key repeat) never sends a saved draft: the repeats that follow a switch pressed with Enter land here', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    s.type('saved draft');
    expect(key(s, { repeat: true })).toBe(false);
    expect(key(s, { repeat: true })).toBe(false);
    await settle();
    expect(api.of('send')).toEqual([]);
    expect(s.input().value).toBe('saved draft');
    key(s, {});
    await settle();
    expect(api.of('send')).toEqual(['send ses_1 saved draft']);
  });

  test('an IME composition never sends: Enter that picks a word (composing, or keyCode 229 after the engine ended it) is not a send', async () => {
    const api = new FakeApi();
    const s = await screen(api);
    s.type('ni');
    s.input().dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
    key(s, { isComposing: true });
    s.input().dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: 'ni' }));
    key(s, { keyCode: 229 });
    await settle();
    expect(api.of('send')).toEqual([]);
    key(s, {});
    await settle();
    expect(api.of('send')).toEqual(['send ses_1 ni']);
  });
});
