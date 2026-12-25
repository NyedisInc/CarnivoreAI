/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync } from 'svelte';
import { ApiError } from '../sdk';
import { buildConversation } from './model';
import { draftKey, Drafts } from './drafts.svelte';
import { DRAFTS_KEY } from './stored-drafts';
import { AUTO_RETRY_MS, SendLedger, sends } from './sends.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, ev, page, row } from './fixtures/chat';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 40; i += 1) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 5));
  flushSync();
};
const gate = (): { p: Promise<void>; open: () => void } => {
  let open = (): void => {};
  const p = new Promise<void>((r) => { open = r; });
  return { p, open };
};

function mem() {
  const m = new Map<string, string>();
  return {
    m,
    getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k),
    key: (i: number) => [...m.keys()][i] ?? null,
    get length() { return m.size; },
  };
}

class Server {
  rows = new Map<string, ReturnType<typeof row>>();
  script: Array<'lose' | 'never' | number | 'ok'> = [];
  posts: string[] = [];
  api = new FakeApi();
  constructor() {
    this.api.send = async (_s, text, id) => {
      this.posts.push(id);
      const step = this.script.shift() ?? 'ok';
      if (step === 'never') throw new TypeError('Failed to fetch');
      if (typeof step === 'number') throw new ApiError('that session was not found.', step, 'session_not_found', null as never);
      if (!this.rows.has(id)) this.rows.set(id, row(`r${this.rows.size}`, 'queued', { body: text, client_id: id }));
      if (step === 'lose') throw new TypeError('Failed to fetch');
      return this.rows.get(id)!;
    };
  }
}

function ledger(storage = mem(), clock = { now: 1_800_000_000_000 }) {
  let n = 0;
  const drafts = new Drafts(storage, () => clock.now);
  const l = new SendLedger({ drafts, newId: () => `id${(n += 1)}-${storage.m.size}`, wait: async () => {}, jitter: () => 0, now: () => clock.now });
  return { drafts, l, storage, clock };
}

afterEach(() => { sends.reset(); localStorage.clear(); });

describe('must 1: a lost answer then a 4xx keeps the id', () => {
  test('a 404 after an unanswered attempt stops with try again, and the next try reuses the id (one row on the server)', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    l.noteRows('ses_1', s.api, [row('x', 'answered', { client_id: null })]);
    drafts.set('ses_1', 'deploy it');
    s.script = ['lose', 404];
    const first = await l.submit('ses_1', s.api, 'deploy it');
    expect(first.ok).toBe(false);
    expect(l.get('ses_1')?.phase).toBe('stalled');
    expect(drafts.get('ses_1')).toBe('deploy it');
    await l.retry('ses_1', s.api);
    expect(s.rows.size).toBe(1);
    expect(new Set(s.posts).size).toBe(1);
    expect(l.get('ses_1')).toBeUndefined();
  });

  test('a 4xx on the FIRST attempt is still a refusal: nothing was queued, the text stays and the id is forgotten', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    drafts.set('ses_1', 'hi');
    s.script = [422 as never];
    const r = await l.submit('ses_1', s.api, 'hi');
    expect(r.ok).toBe(false);
    expect(l.get('ses_1')).toBeUndefined();
    expect(drafts.sentOf('ses_1')).toBeNull();
  });

  test('a stopped send can be discarded by the owner: the id goes, the text stays in the box', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    drafts.set('ses_1', 'hi');
    s.script = ['never', 'never', 'never', 'never'];
    await l.submit('ses_1', s.api, 'hi');
    expect(l.get('ses_1')?.phase).toBe('stalled');
    l.discard('ses_1');
    expect(l.get('ses_1')).toBeUndefined();
    expect(drafts.sentOf('ses_1')).toBeNull();
    expect(drafts.get('ses_1')).toBe('hi');
  });
});

describe('must 2: a saved send retries by itself only while fresh', () => {
  async function reopenedAfter(later: number, setup?: (first: ReturnType<typeof ledger>) => void): Promise<{ posts: string[]; after: ReturnType<typeof ledger> }> {
    const st = mem();
    const first = ledger(st);
    first.drafts.set('ses_1', 'yes, go ahead');
    void first.l.submit('ses_1', { ...new FakeApi(), send: () => new Promise(() => {}) } as never, 'yes, go ahead');
    setup?.(first);
    const server = new Server();
    const after = ledger(st, { now: first.clock.now + later });
    after.l.restore('ses_1');
    after.l.noteRows('ses_1', server.api, [row('x', 'answered', { client_id: null })]);
    await settle();
    return { posts: server.posts, after };
  }

  test('within 60 seconds it retries once, with its own id', async () => {
    const { posts } = await reopenedAfter(AUTO_RETRY_MS - 1000);
    expect(posts).toHaveLength(1);
  });

  test('after 60 seconds nothing is sent, the text is shown stopped, and the owner can retry or discard', async () => {
    const { posts, after } = await reopenedAfter(AUTO_RETRY_MS + 1000);
    expect(posts).toHaveLength(0);
    expect(after.l.get('ses_1')).toMatchObject({ phase: 'stalled', text: 'yes, go ahead', restored: false });
    after.l.discard('ses_1');
    expect(after.l.get('ses_1')).toBeUndefined();
  });

  test('a send that had stopped for the owner decision is never retried by itself, even a moment later', async () => {
    const st = mem();
    const first = ledger(st);
    first.drafts.set('ses_1', 'hi');
    const api = new FakeApi();
    api.send = async () => { throw new TypeError('x'); };
    await first.l.submit('ses_1', api, 'hi');
    const server = new Server();
    const after = ledger(st, { now: first.clock.now + 1000 });
    after.l.restore('ses_1');
    after.l.noteRows('ses_1', server.api, [row('x', 'answered', { client_id: null })]);
    await settle();
    expect(server.posts).toHaveLength(0);
    expect(after.l.get('ses_1')?.phase).toBe('stalled');
  });

  test('a record with no time, or a time in the future, counts as old', async () => {
    for (const record of [{ id: 'i1', text: 't' }, { id: 'i1', text: 't', at: 1_800_000_000_000 + 10_000 }]) {
      const st = mem();
      st.m.set(draftKey('ses_1'), JSON.stringify({ text: 't', sent: record, touched: 1 }));
      const server = new Server();
      const l = ledger(st);
      l.l.restore('ses_1');
      l.l.noteRows('ses_1', server.api, [row('x', 'answered', { client_id: null })]);
      await settle();
      expect(server.posts).toHaveLength(0);
    }
  });
});

describe('must 3: a message sent during a reload stays on screen', () => {
  async function opened(setup: (a: FakeApi) => void = () => {}) {
    const api = new FakeApi();
    const feed = new FakeFeed();
    api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), next_before: 10 });
    setup(api);
    const store = new ChatStore('ses_1', { api, feed, jitterMs: () => 0, sends: new SendLedger({ drafts: new Drafts(null), newId: () => 'idm', wait: async () => {}, jitter: () => 0 }) });
    store.start();
    await settle();
    return { store, api, feed };
  }

  test('a row sent while load reads the rows is not overwritten by the older answer', async () => {
    const { store, api, feed } = await opened();
    const g = gate();
    api.rows = async () => { const snap = [...api.rowsAnswer]; await g.p; return snap; };
    const p = store.load();
    await settle();
    await store.send('hello');
    expect(store.rows).toHaveLength(1);
    api.rowsAnswer = [row('sent', 'queued', { body: 'hello' })];
    feed.moved([`cplug.sessionchat.rows:${UUID}`]);
    g.open();
    await p;
    await settle();
    expect(store.rows).toHaveLength(1);
  });

  test('a rows push that lands during a reload is read again afterwards', async () => {
    const { store, api, feed } = await opened((a) => { a.rowsAnswer = [row('r', 'queued')]; });
    const g = gate();
    api.rows = async () => { const snap = [...api.rowsAnswer]; await g.p; return snap; };
    const p = store.load();
    await settle();
    api.rowsAnswer = [row('r', 'delivered', { updated_at: 1_700_000_200 })];
    feed.moved([`cplug.sessionchat.rows:${UUID}`]);
    g.open();
    await p;
    await settle();
    expect(store.rows[0]?.state).toBe('delivered');
  });
});

describe('should 1: letters are cut only from an unchanged box', () => {
  test('a new text that starts with the sent one keeps its first letters', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    const g = gate();
    const send = s.api.send;
    s.api.send = async (...a) => { await g.p; return send(...a); };
    drafts.set('ses_1', 'go');
    const p = l.submit('ses_1', s.api, 'go');
    drafts.set('ses_1', '');
    drafts.set('ses_1', 'good, now run the tests');
    g.open();
    await p;
    expect(drafts.get('ses_1')).toBe('good, now run the tests');
  });

  test('text added after the sent words, with no clearing between, still stays', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    const g = gate();
    const send = s.api.send;
    s.api.send = async (...a) => { await g.p; return send(...a); };
    drafts.set('ses_1', 'go');
    const p = l.submit('ses_1', s.api, 'go');
    drafts.set('ses_1', 'go on, then more');
    g.open();
    await p;
    expect(drafts.get('ses_1')).toBe('on, then more');
  });
});

describe('should 2: one storage key per session', () => {
  test('a second tab does not wipe the first tab draft', () => {
    const st = mem();
    const a = new Drafts(st);
    const b = new Drafts(st);
    a.get('x');
    b.get('x');
    a.set('ses_1', 'a long draft');
    b.set('ses_2', 'k');
    expect(new Drafts(st).get('ses_1')).toBe('a long draft');
    expect(new Drafts(st).get('ses_2')).toBe('k');
  });

  test('a second tab does not wipe the record of a send in flight', () => {
    const st = mem();
    const a = new Drafts(st);
    const b = new Drafts(st);
    a.get('x');
    b.get('x');
    a.setSent('ses_1', { id: 'i1', text: 't' });
    b.set('ses_2', 'k');
    expect(new Drafts(st).sentOf('ses_1')).not.toBeNull();
  });

  test('what the old single key holds is moved over to per-session keys, once', () => {
    const st = mem();
    st.m.set(DRAFTS_KEY, JSON.stringify([['ses_1', { text: 'old draft', sent: { id: 'i1', text: 'old draft' } }], ['ses_2', { text: 'two', sent: null }]]));
    const d = new Drafts(st);
    expect(d.get('ses_1')).toBe('old draft');
    expect(d.sentOf('ses_1')?.id).toBe('i1');
    expect(d.get('ses_2')).toBe('two');
    expect(st.m.has(DRAFTS_KEY)).toBe(false);
    expect(JSON.parse(st.m.get(draftKey('ses_2'))!).text).toBe('two');
    expect(new Drafts(st).get('ses_1')).toBe('old draft');
  });

  test('a newer per-session entry wins over the old single key', () => {
    const st = mem();
    st.m.set(draftKey('ses_1'), JSON.stringify({ text: 'newer', sent: null, touched: 5 }));
    st.m.set(DRAFTS_KEY, JSON.stringify([['ses_1', { text: 'older', sent: null }]]));
    expect(new Drafts(st).get('ses_1')).toBe('newer');
  });

  test('a change another tab made arrives by the storage event', () => {
    const st = mem();
    const d = new Drafts(st);
    expect(d.get('ses_1')).toBe('');
    d.adopt(draftKey('ses_1'), JSON.stringify({ text: 'typed elsewhere', sent: null, touched: 9 }));
    expect(d.get('ses_1')).toBe('typed elsewhere');
  });
});

describe('should 4: later messages do not pile up under old history', () => {
  const events = Array.from({ length: 30 }, (_, i) => ev(1000 + i * 10, i % 2 ? 'reply' : 'prompt'));
  const rows = Array.from({ length: 20 }, (_, i) => row(`late${i}`, 'answered', { bound_event: `conv-1:main:${900000 + i * 1000}:0:abcdefgh`, created_at: 1_700_900_000 + i }));
  const stray = (capped: boolean): number => buildConversation(events, rows, 'talk', { order: ['conv-1'], capped }).items.filter((i) => 'row' in i && i.row).length;

  test('while capped, rows bound past the window are not drawn', () => expect(stray(true)).toBe(0));
  test('uncapped, they are drawn (the chat has not caught up yet)', () => expect(stray(false)).toBe(20));
});

describe('should 5 and nit 1: sign-out ends a send, and drop checks the record is its own', () => {
  test('logged-out drops the pending send and writes nothing back', async () => {
    const s = new Server();
    const g = gate();
    s.api.send = async () => { await g.p; throw new TypeError('x'); };
    void sends.submit('ses_1', s.api, 'secret plan');
    globalThis.dispatchEvent(new Event('logged-out'));
    g.open();
    await settle();
    expect(sends.get('ses_1')).toBeUndefined();
    expect(Object.keys(localStorage).filter((k) => localStorage.getItem(k)?.includes('secret plan'))).toEqual([]);
  });

  test('settling an old send does not clear the record of a newer one', async () => {
    const s = new Server();
    const { l, drafts } = ledger();
    s.script = ['never', 'never', 'never', 'never'];
    await l.submit('ses_1', s.api, 'one');
    const old = l.get('ses_1')!;
    drafts.setSent('ses_1', { id: 'someone-elses', text: 'two', at: 1 });
    l.noteRows('ses_1', s.api, [row('r', 'queued', { client_id: old.id })]);
    expect(drafts.sentOf('ses_1')?.id).toBe('someone-elses');
  });
});
