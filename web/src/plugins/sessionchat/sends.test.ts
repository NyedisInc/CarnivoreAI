/* one message is sent once */
import { describe, expect, test } from 'vitest';
import { ApiError } from '../sdk';
import { Drafts, draftKey, MAX_DRAFTS } from './drafts.svelte';
import { MAX_ATTEMPTS, SendLedger } from './sends.svelte';
import { FakeApi, row } from './fixtures/chat';

function memory(): Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> & { map: Map<string, string> } {
  const map = new Map<string, string>();
  return { map, getItem: (k) => map.get(k) ?? null, setItem: (k, v) => void map.set(k, v), removeItem: (k) => void map.delete(k) };
}

function ledger(storage = memory()) {
  const drafts = new Drafts(storage);
  let n = 0;
  const waits: number[] = [];
  const sends = new SendLedger({ drafts, newId: () => `id-${(n += 1)}`, wait: async (ms) => void waits.push(ms), jitter: () => 0 });
  return { drafts, sends, waits, storage };
}
const lost = (): Error => new TypeError('Failed to fetch');
const flush = async (): Promise<void> => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };

describe('one message is sent once', () => {
  test('a second send while one is in flight is refused, and it carries one id', async () => {
    const { sends } = ledger();
    const api = new FakeApi();
    let release: () => void = () => {};
    const held = new Promise<void>((r) => { release = r; });
    const real = api.send.bind(api);
    api.send = async (s, t, id) => { await held; return real(s, t, id); };
    const first = sends.submit('ses_1', api, 'deploy it');
    expect(sends.get('ses_1')?.phase).toBe('sending');
    expect((await sends.submit('ses_1', api, 'deploy it')).ok).toBe(false);
    release();
    expect(await first).toEqual({ ok: true });
    expect(api.of('send')).toEqual(['send ses_1 deploy it']);
    expect(sends.get('ses_1')).toBeUndefined();
  });

  test('a lost answer is retried with the SAME id once the server is known to repeat ids, and queues one message', async () => {
    const { sends, waits } = ledger();
    const api = new FakeApi();
    sends.noteRows('ses_1', api, [row('x', 'queued', { client_id: null })]);
    let fails = 2;
    const real = api.send.bind(api);
    api.send = async (s, t, id) => { if (fails > 0) { fails -= 1; api.sendIds.push(id); throw lost(); } return real(s, t, id); };
    expect(await sends.submit('ses_1', api, 'hello')).toEqual({ ok: true });
    expect(new Set(api.sendIds)).toEqual(new Set(['id-1']));
    expect(api.sendIds).toHaveLength(3);
    expect(waits).toHaveLength(2);
    expect(waits[1]).toBeGreaterThan(waits[0]!);
  });

  test('when every attempt is lost it stalls with its id and a button retries that same id', async () => {
    const { sends } = ledger();
    const api = new FakeApi();
    sends.noteRows('ses_1', api, [row('x', 'queued', { client_id: null })]);
    const real = api.send.bind(api);
    let down = true;
    api.send = async (s, t, id) => { api.sendIds.push(id); if (down) throw lost(); return real(s, t, id); };
    const result = await sends.submit('ses_1', api, 'hello');
    expect(result.ok).toBe(false);
    expect(api.sendIds).toHaveLength(MAX_ATTEMPTS);
    expect(sends.get('ses_1')?.phase).toBe('stalled');
    down = false;
    expect(await sends.retry('ses_1', api)).toEqual({ ok: true });
    expect(new Set(api.sendIds)).toEqual(new Set(['id-1']));
    expect(sends.get('ses_1')).toBeUndefined();
  });

  test('a server that does not repeat ids is never retried by itself: it stops and says it is not sure', async () => {
    const { sends } = ledger();
    const api = new FakeApi();
    api.send = async (s, t, id) => { api.sendIds.push(id); throw lost(); };
    const result = await sends.submit('ses_1', api, 'hello');
    expect(api.sendIds).toHaveLength(1);
    expect(result.ok).toBe(false);
    expect(sends.get('ses_1')?.phase).toBe('stalled');
  });

  test('a rows read that holds the id settles a stalled send with no retry', async () => {
    const { sends, drafts } = ledger();
    const api = new FakeApi();
    api.send = async () => { throw lost(); };
    drafts.set('ses_1', 'hello');
    await sends.submit('ses_1', api, 'hello');
    const heard: string[] = [];
    sends.subscribe('ses_1', (r) => heard.push(r.id));
    sends.noteRows('ses_1', api, [row('r9', 'queued', { client_id: 'id-1' })]);
    expect(sends.get('ses_1')).toBeUndefined();
    expect(heard).toEqual(['r9']);
    expect(drafts.get('ses_1')).toBe('');
    expect(api.sendIds).toHaveLength(0);
  });

  test('a refusal means nothing was queued: the send is forgotten, the text stays, and the sentence comes back', async () => {
    const { sends, drafts } = ledger();
    const api = new FakeApi();
    api.sendError = new ApiError('use the terminal for commands.', 422, 'command_not_supported');
    drafts.set('ses_1', 'x');
    expect(await sends.submit('ses_1', api, 'x')).toEqual({ ok: false, message: 'use the terminal for commands.' });
    expect(sends.get('ses_1')).toBeUndefined();
    expect(drafts.get('ses_1')).toBe('x');
    expect(drafts.sentOf('ses_1')).toBeNull();
  });

  test('a send goes to the session it was pressed in, and each session has its own', async () => {
    const { sends } = ledger();
    const api = new FakeApi();
    await Promise.all([sends.submit('ses_a', api, 'one'), sends.submit('ses_b', api, 'two')]);
    expect(api.of('send').sort()).toEqual(['send ses_a one', 'send ses_b two']);
  });

  test('after a reload the recorded send is back as stalled, settles from the rows, and is retried once only on a server that repeats ids', async () => {
    const first = ledger();
    first.drafts.set('ses_1', 'deploy');
    void first.sends.submit('ses_1', { ...new FakeApi(), send: () => new Promise(() => {}) } as never, 'deploy');
    const after = ledger(first.storage);
    after.sends.restore('ses_1');
    expect(after.sends.get('ses_1')).toMatchObject({ id: 'id-1', phase: 'stalled', restored: true });
    const api2 = new FakeApi();
    after.sends.noteRows('ses_1', api2, [row('x', 'queued', { client_id: null })]);
    await flush();
    expect(api2.sendIds).toEqual(['id-1']);
    const old = ledger(first.storage);
    old.sends.restore('ses_1');
    const api3 = new FakeApi();
    old.sends.noteRows('ses_1', api3, [{ ...row('y', 'queued'), client_id: undefined }].map(({ client_id: _c, ...rest }) => rest as never));
    await flush();
    expect(api3.sendIds).toHaveLength(0);
  });
});

describe('text typed during a send is never deleted', () => {
  test('an unchanged box empties, text added after the sent words stays, and a different box is left alone', async () => {
    const same = ledger();
    same.drafts.set('s', 'hello');
    await same.sends.submit('s', new FakeApi(), 'hello');
    expect(same.drafts.get('s')).toBe('');

    const grown = ledger();
    const api = new FakeApi();
    let release: () => void = () => {};
    const held = new Promise<void>((r) => { release = r; });
    const real = api.send.bind(api);
    api.send = async (s, t, id) => { await held; return real(s, t, id); };
    grown.drafts.set('s', 'hello');
    const sending = grown.sends.submit('s', api, 'hello');
    grown.drafts.set('s', 'hello and then more');
    release();
    await sending;
    expect(grown.drafts.get('s')).toBe('and then more');

    const other = ledger();
    other.drafts.set('s', 'hello');
    const api2 = new FakeApi();
    const real2 = api2.send.bind(api2);
    api2.send = async (s, t, id) => { other.drafts.set('s', 'something else entirely'); return real2(s, t, id); };
    await other.sends.submit('s', api2, 'hello');
    expect(other.drafts.get('s')).toBe('something else entirely');
  });
});

describe('drafts', () => {
  test('are kept per session, survive a reload, and a second view of one session reads the same text', () => {
    const storage = memory();
    const a = new Drafts(storage);
    a.set('ses_1', 'half a thought');
    expect(a.get('ses_2')).toBe('');
    expect(new Drafts(storage).get('ses_1')).toBe('half a thought');
    expect(a.get('ses_1')).toBe(a.get('ses_1'));
  });

  test('are bounded: the least recently touched go first', () => {
    const d = new Drafts(memory());
    d.set('first', 'x');
    for (let i = 0; i < MAX_DRAFTS + 3; i += 1) d.set(`s${i}`, 'x');
    expect(d.get('first')).toBe('');
    expect(d.get(`s${MAX_DRAFTS + 2}`)).toBe('x');
  });

  test('an empty draft is forgotten, and an unreadable store reads as none', () => {
    const storage = memory();
    storage.map.set(draftKey('a'), '{not json');
    const d = new Drafts(storage);
    expect(d.get('a')).toBe('');
    d.set('a', 'x');
    expect(storage.map.has(draftKey('a'))).toBe(true);
    d.set('a', '');
    expect(storage.map.has(draftKey('a'))).toBe(false);
  });

  test('clear forgets everything, in memory and in storage (sign-out)', () => {
    const storage = memory();
    const d = new Drafts(storage);
    d.set('a', 'x');
    d.clear();
    expect(d.get('a')).toBe('');
    expect([...storage.map.keys()]).toEqual([]);
  });
});
