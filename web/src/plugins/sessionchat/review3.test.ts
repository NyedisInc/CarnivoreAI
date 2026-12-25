/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync, mount } from 'svelte';
import { ApiError } from '../sdk';
import ChatScreen from './ChatScreen.svelte';
import { Drafts, draftKey } from './drafts.svelte';
import { DRAFTS_KEY } from './stored-drafts';
import { NameMemory } from './name-memory';
import { SendLedger, sends } from './sends.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, cursorAt, ev, page, row } from './fixtures/chat';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 40; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 5));
  flushSync();
};
type Mem = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> & { map: Map<string, string> };
const memory = (): Mem => {
  const map = new Map<string, string>();
  return { map, getItem: (k) => map.get(k) ?? null, setItem: (k, v) => void map.set(k, v), removeItem: (k) => void map.delete(k) };
};
const known = [row('x', 'answered', { client_id: null })];
let n = 0;
const tab = (storage: Mem) => {
  const drafts = new Drafts(storage);
  return { drafts, l: new SendLedger({ drafts, newId: () => `id${(n += 1)}`, wait: async () => {}, jitter: () => 0 }) };
};
class Server {
  rows = new Map<string, ReturnType<typeof row>>();
  script: string[] = [];
  posts: string[] = [];
  api = new FakeApi();
  constructor() {
    this.api.send = async (_s, text, id) => {
      this.posts.push(id);
      const step = this.script.shift() ?? 'ok';
      if (step === 'never') throw new TypeError('x');
      if (!this.rows.has(id)) this.rows.set(id, row(`r${this.rows.size}`, 'queued', { body: text, client_id: id }));
      if (step === 'lose') throw new TypeError('x');
      return this.rows.get(id)!;
    };
  }
}
afterEach(() => { sends.reset(); document.body.innerHTML = ''; });

describe('two tabs of one browser', () => {
  test('a stalled send in tab 1: Enter in tab 2 takes the record over, and try again uses the SAME id', async () => {
    const st = memory(); const s = new Server(); const a = tab(st); const b = tab(st);
    a.l.noteRows('s', s.api, known); b.l.noteRows('s', s.api, known);
    a.drafts.set('s', 'deploy'); s.script = ['lose', 'never', 'never', 'never'];
    await a.l.submit('s', s.api, 'deploy');
    b.drafts.adopt(draftKey('s'), st.map.get(draftKey('s')) ?? null);
    const res = await b.l.submit('s', s.api, b.drafts.get('s'));
    expect(res.ok).toBe(false);
    expect(b.l.get('s')?.phase).toBe('stalled');
    expect(s.rows.size).toBe(1);
    expect(s.posts).toHaveLength(4);
    await b.l.retry('s', s.api);
    expect(s.rows.size).toBe(1);
    expect(new Set(s.posts)).toEqual(new Set([a.l.get('s')!.id]));
  });

  test('tab 1 merely in flight: tab 2 sends nothing either', async () => {
    const st = memory(); const s = new Server(); const a = tab(st); const b = tab(st);
    let open: () => void = () => {};
    const held = new Promise<void>((r) => { open = r; });
    const real = s.api.send.bind(s.api);
    s.api.send = async (x, t, id) => { await held; return real(x, t, id); };
    const first = a.l.submit('s', s.api, 'deploy');
    b.drafts.adopt(draftKey('s'), st.map.get(draftKey('s')) ?? null);
    expect((await b.l.submit('s', s.api, 'deploy')).ok).toBe(false);
    open(); await first;
    expect(s.rows.size).toBe(1);
  });

  test('a record tab 1 settled does not block tab 2', async () => {
    const st = memory(); const s = new Server(); const a = tab(st); const b = tab(st);
    await a.l.submit('s', s.api, 'one');
    b.drafts.adopt(draftKey('s'), st.map.get(draftKey('s')) ?? null);
    expect(await b.l.submit('s', s.api, 'two')).toEqual({ ok: true });
    expect(s.rows.size).toBe(2);
  });
});

describe('a chat opened during a restart', () => {
  test('the first read failed; the session then appears in the listing and the chat loads by itself', async () => {
    const api = new FakeApi(); const real = api.state.bind(api); let up = false;
    api.newest = page([ev(10, 'prompt')], { next: cursorAt(100) });
    api.state = async (...a: Parameters<typeof real>) => { if (!up) throw new ApiError('gone', 404, 'session_not_found', null as never); return real(...a); };
    const s = new ChatStore('ses_1', { api, feed: new FakeFeed(), jitterMs: () => 0 });
    s.start(); s.noteListingConversation(undefined); await settle();
    expect(s.phase).toBe('error');
    up = true; s.noteListingConversation('conv-1'); await settle();
    expect(s.phase).toBe('ready');
  });
});

describe('a chat whose first read is still out when the session appears in the listing', () => {
  test('that read then fails: the chat loads once more by itself, and only once', async () => {
    const api = new FakeApi(); const real = api.state.bind(api);
    api.newest = page([ev(10, 'prompt')], { next: cursorAt(100) });
    let calls = 0; let release: () => void = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    api.state = async (...a: Parameters<typeof real>) => {
      calls += 1;
      if (calls === 1) { await held; throw new ApiError('gone', 404, 'session_not_found', null as never); }
      return real(...a);
    };
    const s = new ChatStore('ses_1', { api, feed: new FakeFeed(), jitterMs: () => 0 });
    s.start(); s.noteListingConversation(undefined); await settle();
    s.noteListingConversation('conv-1');
    release(); await settle();
    expect(s.phase).toBe('ready');
    expect(calls).toBe(2);
  });

  test('a second failure is not retried again: no loop', async () => {
    const api = new FakeApi(); let calls = 0;
    api.state = async () => { calls += 1; throw new ApiError('gone', 404, 'session_not_found', null as never); };
    const s = new ChatStore('ses_1', { api, feed: new FakeFeed(), jitterMs: () => 0 });
    s.start(); s.noteListingConversation(undefined); await settle();
    s.noteListingConversation('conv-1'); await settle();
    expect(s.phase).toBe('error');
    expect(calls).toBeLessThanOrEqual(3);
    const seen = calls; await settle();
    expect(calls).toBe(seen);
  });
});

describe('the old drafts key', () => {
  test('a full storage keeps the old key so nothing is lost', () => {
    const st = memory(); st.map.set(DRAFTS_KEY, JSON.stringify([['s', { text: 'old text', sent: null }]]));
    st.setItem = () => { throw new Error('quota'); };
    new Drafts(st).get('s');
    expect(st.map.has(DRAFTS_KEY)).toBe(true);
  });
  test('when every save worked the old key is removed', () => {
    const st = memory(); st.map.set(DRAFTS_KEY, JSON.stringify([['s', { text: 'old text', sent: null }]]));
    expect(new Drafts(st).get('s')).toBe('old text');
    expect(st.map.has(DRAFTS_KEY)).toBe(false);
  });
});

describe('discard', () => {
  test('a stalled send says discarding does not unsend it', async () => {
    const st = memory(); const d = new Drafts(st); void d;
    const { drafts } = await import('./drafts.svelte');
    drafts.setSent('ses_1', { id: 'i', text: 'hi', at: 0, stopped: true });
    sends.restore('ses_1');
    const store = new ChatStore('ses_1', { api: new FakeApi(), feed: new FakeFeed() }); store.start(); await settle();
    const target = document.createElement('div'); document.body.appendChild(target);
    mount(ChatScreen, { target, props: { store, level: 'work' as const } }); await settle();
    expect(target.querySelector('[data-sc-discard-note]')?.textContent).toContain('may already be queued');
    drafts.clear();
  });
});

describe('the session name', () => {
  test('survives a gap in the listing for the same session, never for another', () => {
    const m = new NameMemory();
    expect(m.resolve('a', 'work')).toBe('work');
    expect(m.resolve('a', '')).toBe('work');
    expect(m.resolve('b', '')).toBe('');
    expect(m.resolve(null, '')).toBe('');
  });
});
