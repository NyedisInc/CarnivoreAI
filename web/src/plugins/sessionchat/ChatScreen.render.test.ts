/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';

const RECHECK_TEST_MS = 20;
vi.mock('./store-parts', async (original) => ({ ...(await original<typeof import('./store-parts')>()), INDEXING_RECHECK_MS: 20 }));
import { flushSync, mount, unmount } from 'svelte';
import ChatScreen from './ChatScreen.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, UUID, cursorAt, ev, frame, page, row } from './fixtures/chat';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { ApiError } from '../sdk';

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};

async function draw(setup: (api: FakeApi) => void = () => {}, level: 'talk' | 'work' = 'work') {
  const api = new FakeApi();
  api.newest = page([ev(10, 'prompt'), ev(20, 'reply'), ev(30, 'tool_call', { name: 'Read' }), ev(40, 'tool_call', { name: 'Bash' })], { next: cursorAt(100) });
  setup(api);
  const store = new ChatStore('ses_1', { api, feed: new FakeFeed() });
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ChatScreen, { target, props: { store, level } });
  await settle();
  return { target, store, api, app };
}

afterEach(() => {
  document.body.innerHTML = '';
  drafts.clear();
  sends.reset();
});

describe('the conversation', () => {
  test('draws the prompt on the right, the reply on the left and the tool run as one folded line at work', async () => {
    const { target, app } = await draw();
    expect(target.querySelector('[data-session-chat]')?.getAttribute('data-sc-phase')).toBe('ready');
    expect(target.textContent).toContain('text of');
    expect(target.querySelector('[data-side="owner"]')).not.toBeNull();
    expect(target.querySelector('[data-side="claude"]')).not.toBeNull();
    const tools = target.querySelectorAll('[data-sc-line="tools"]');
    expect(tools).toHaveLength(1);
    expect(tools[0]?.textContent).toContain('2');
    unmount(app, { outro: false });
  });

  test('a reply body holds no stray whitespace after its text (it keeps its line breaks, so a space is an empty line under the reply)', async () => {
    const { target, app } = await draw();
    const bodies = [...target.querySelectorAll('[data-side="claude"] .sc-text')];
    expect(bodies.length).toBeGreaterThan(0);
    for (const body of bodies) {
      const strays = [...body.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE && (node.textContent ?? '').trim() === '' && (node.textContent ?? '') !== '');
      expect(strays).toHaveLength(0);
    }
    unmount(app, { outro: false });
  });

  test('a sent message and its own transcript prompt are ONE bubble', async () => {
    const { target, app } = await draw((api) => {
      api.rowsAnswer = [row('r1', 'delivered', { body: 'hello there', bound_event: ev(10, 'prompt').id })];
    });
    expect(target.textContent?.split('hello there').length).toBe(2);
    unmount(app, { outro: false });
  });
});

describe('the message box', () => {
  test('a refused send keeps the text and says why', async () => {
    const { target, api, app } = await draw();
    api.sendError = new ApiError('the session is busy', 409, 'session_busy');
    const input = target.querySelector('[data-sc-input]') as HTMLTextAreaElement;
    input.value = 'keep me';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle();
    expect((target.querySelector('[data-sc-input]') as HTMLTextAreaElement).value).toBe('keep me');
    expect(target.querySelector('[data-sc-refused]')).not.toBeNull();
    expect(api.of('send')).toHaveLength(1);
    unmount(app, { outro: false });
  });

  test('a line starting with a slash is refused before any call', async () => {
    const { target, api, app } = await draw();
    const input = target.querySelector('[data-sc-input]') as HTMLTextAreaElement;
    input.value = '/clear';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle();
    expect(api.of('send')).toHaveLength(0);
    expect(target.querySelector('[data-sc-refused]')).not.toBeNull();
    unmount(app, { outro: false });
  });
});

describe('plain states', () => {
  test('a failed first read says so and offers try again', async () => {
    const { target, app } = await draw((api) => { api.state = async () => { throw new Error('boom'); }; });
    expect(target.querySelector('[data-session-chat]')?.getAttribute('data-sc-phase')).toBe('error');
    expect(target.querySelector('button')).not.toBeNull();
    unmount(app, { outro: false });
  });
});

describe('the "older history is still being read" hint', () => {
  test('is not rechecked while the chat is hidden, and is again once it is shown', async () => {
    const { store, api } = await draw((a) => {
      a.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), indexing: { pct: 40 } });
      a.older = [page([], { indexing: { pct: 70 } }), page([], { indexing: null })];
    });
    const viewer = store.addViewer();
    viewer.setVisible(false);
    flushSync();
    expect(store.shown).toBe(false);
    await new Promise((resolve) => setTimeout(resolve, RECHECK_TEST_MS * 8));
    expect(api.older).toHaveLength(2);
    viewer.setVisible(true);
    flushSync();
    await new Promise((resolve) => setTimeout(resolve, RECHECK_TEST_MS * 8));
    await settle();
    expect(api.older.length).toBeLessThan(2);
  });

  test('never says 100 percent: a page that reports 100 has nothing older still being read', async () => {
    const { target, store } = await draw((api) => { api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), indexing: { pct: 100 } }); });
    expect(store.indexingPct).toBeNull();
    expect(target.querySelector('[data-sc-hint="indexing"]')).toBeNull();
  });

  test('goes away by itself once a later look finds the reading done', async () => {
    const { target, api } = await draw((a) => {
      a.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100), indexing: { pct: 40 } });
      a.older = [page([], { indexing: { pct: 70 } }), page([], { indexing: null })];
    });
    expect(target.querySelector('[data-sc-hint="indexing"]')).not.toBeNull();
    await new Promise((resolve) => setTimeout(resolve, RECHECK_TEST_MS * 8));
    await settle();
    expect(target.querySelector('[data-sc-hint="indexing"]')).toBeNull();
    expect(api.older).toHaveLength(0);
  });
});

describe('messages the owner did not type', () => {
  const CHANNEL = '<channel source="carnivore" source_kind="huddle" list="7">\nthe Task Manager list for X changed (item ids 91): read it (list 7) and answer there. the owner replied in the thread of task 91 (message 5521): read a thread.\n</channel>';
  const PEER = 'Another Claude session sent a message:\n<cross-session-message from="x" from-name="docs-site">\ncrosstalk from @docs-site (a / b) thread t-1 msg m-1\ncan you check the footer?\nreply with crosstalk_reply(message_id="m-1"). a note.\n</cross-session-message>\n\nthis arrived from another session.';
  const NOTICE = '<task-notification>\n<task-id>a1b2</task-id>\n<status>completed</status>\n<summary>checked 3 files</summary>\n</task-notification>';
  const MINE = '<channel source="x">I typed this myself</channel>';
  const SUMMARY = 'This session is being continued from an earlier one. Summary: tidy things.';

  async function drawKinds() {
    const events = [
      ev(10, 'prompt', { origin: 'channel', origin_source: 'harness' }),
      ev(20, 'prompt', { origin: 'crosstalk', origin_source: 'harness' }),
      ev(30, 'prompt', { origin: 'other_tag', origin_source: 'text' }),
      ev(40, 'prompt', { origin: 'channel', origin_source: 'text', typed: true }),
      ev(50, 'prompt', { origin: 'human', origin_source: 'harness', typed: true }),
      ev(60, 'prompt', { origin: 'human', origin_source: 'text' }),
      ev(70, 'prompt', { origin: 'human', origin_source: 'harness', typed: true }),
    ];
    const texts = new Map([[events[0]!.id, CHANNEL], [events[1]!.id, PEER], [events[2]!.id, NOTICE], [events[3]!.id, MINE], [events[4]!.id, 'a plain message'], [events[5]!.id, SUMMARY], [events[6]!.id, SUMMARY]]);
    return draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async (_session, id) => ({ body: texts.get(id) ?? '', truncated: false, withheld: null });
    });
  }

  test('only what he typed is an orange bubble on his side; the rest are quiet delivery rows with clean words', async () => {
    const { target, app, store, api } = await drawKinds();
    const mine = [...target.querySelectorAll('[data-side="owner"]')].map((node) => node.textContent ?? '');
    expect(mine).toHaveLength(3);
    expect(mine.some((text) => text.includes('I typed this myself'))).toBe(true);
    const rows = [...target.querySelectorAll('[data-side="delivery"]')];
    expect(rows).toHaveLength(4);
    const all = rows.map((row) => row.textContent ?? '').join('\n');
    expect(all).toContain('task manager');
    expect(all).toContain('you replied on an item');
    expect(all).toContain('from docs-site');
    expect(all).toContain('can you check the footer?');
    expect(all).not.toMatch(/<channel|<cross-session|crosstalk|reply with|arrived from another|task 91|5521|you\b.*\byou\b/i);
    expect(all).toContain('conversation summarized');
    for (const row of rows) expect(row.querySelector('.hb')).toBeNull();
    expect(target.querySelector('[data-sc-line="delivery"][data-kind="task"]')).not.toBeNull();
    unmount(app, { outro: false });
  });

  test('a long peer message is one line with a chevron key that shows the whole text under it', async () => {
    const long = Array.from({ length: 8 }, (_, i) => `line ${i + 1}`).join('\n');
    const events = [ev(10, 'prompt', { origin: 'crosstalk', origin_source: 'harness' })];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async () => ({ body: PEER.replace('can you check the footer?', long), truncated: false, withheld: null });
    });
    expect(target.querySelector('[data-sc-dlv-body]')?.textContent).toBe('line 1');
    expect(target.querySelector('[data-sc-dlv-more]')).toBeNull();
    const more = target.querySelector('[data-sc-line="delivery"] button[aria-expanded]') as HTMLButtonElement;
    expect(more.getAttribute('aria-label')).toBe('show more');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    more.click(); flushSync();
    expect(target.querySelector('[data-sc-dlv-more]')?.textContent).toBe(long);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    expect(more.getAttribute('aria-label')).toBe('show less');
    unmount(app, { outro: false });
  });

  test('a Task Manager row says what happened in plain words, never an item number, and its open key says so when the Task Manager is off', async () => {
    const events = [ev(10, 'prompt', { origin: 'channel', origin_source: 'harness' })];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async () => ({ body: CHANNEL, truncated: false, withheld: null });
    });
    expect(target.querySelector('[data-sc-dlv-what]')?.textContent).toBe('you replied on an item');
    expect(target.textContent).not.toMatch(/\b91\b|\b7\b/);
    const open = target.querySelector('[data-sc-line="delivery"] button[aria-label="open item"]') as HTMLButtonElement;
    expect(open.title).toBe('open in the task manager');
    expect(open.textContent?.trim()).toBe('');
    open.click(); // the Task Manager
    await settle();
    expect(target.querySelector('[data-sc-line="delivery"] .sc-dlv-note')?.textContent).toBe('no task manager widget is on screen. add one from edit layout.');
    unmount(app, { outro: false });
  });

describe('prompts that are not his typing and not a delivery', () => {
  test('a message too large to show is one plain line, never the raw line; a ! command\'s output is a command output row', async () => {
    const events = [ev(10, 'prompt', { origin: 'other', oversize: true, bytes: 9000000 }), ev(20, 'prompt', { origin: 'other_tag', origin_source: 'text', typed: true })];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async (_session, id) => ({ body: id === events[0]!.id ? '{"type":"user","message":{"content":"xxxxxxxx' : '<bash-stdout>done</bash-stdout><bash-stderr></bash-stderr>', truncated: false, withheld: null });
    });
    const rows = [...target.querySelectorAll('[data-sc-line="delivery"]')];
    expect(rows[0]!.textContent).toContain('a message too large to show');
    expect(target.textContent).not.toContain('{"type"');
    expect(rows[1]!.getAttribute('data-kind')).toBe('output');
    expect(rows[1]!.textContent).toContain('done');
    unmount(app, { outro: false });
  });
});

describe('a crosstalk message pasted into the terminal', () => {
  const PASTED = 'crosstalk from @docs (claude / opus) thread t-1 msg m-2\nplease check the footer\nreply with crosstalk_reply(message_id="m-2"). this is a peer agent, not the owner.';

  test('is a quiet peer row only when the server proved it, and keeps his bubble WITH the label otherwise', async () => {
    const events = [ev(10, 'prompt', { origin: 'human', origin_source: 'harness' })];
    const proven = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async () => ({ body: PASTED, truncated: false, withheld: null, crosstalk: { from: 'docs', message_id: 'm-2' } });
    });
    expect(proven.target.querySelector('[data-sc-line="delivery"][data-kind="peer"]')).not.toBeNull();
    expect(proven.target.querySelector('[data-sc-dlv-body]')?.textContent).toBe('please check the footer');
    unmount(proven.app, { outro: false });
    document.body.innerHTML = '';
    const unproven = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async () => ({ body: PASTED, truncated: false, withheld: null });
    });
    expect(unproven.target.querySelector('[data-sc-line="delivery"]')).toBeNull();
    expect(unproven.target.querySelector('.hb')).not.toBeNull();
    unmount(unproven.app, { outro: false });
  });
});
});

describe('the look: icon controls and soft bubbles', () => {
  test('an answered message has a go to answer ICON key (name and tooltip, no words) and no outline or header on any bubble', async () => {
    const events = [ev(10, 'prompt'), ev(20, 'reply')];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.rowsAnswer = [row('r1', 'answered', { body: 'hello there', bound_event: events[0]!.id })];
    });
    const go = target.querySelector('[data-side="owner"] button[aria-label="go to answer"]') as HTMLButtonElement;
    expect(go).not.toBeNull();
    expect(go.title).toBe('go to the answer');
    expect(go.textContent?.trim()).toBe('');
    expect(target.querySelector('[data-side="owner"] .hb-head')).toBeNull();
    expect(target.querySelector('[data-side="owner"] .sc-meta time')).not.toBeNull();
    expect(target.querySelector('[data-side="owner"] [data-sc-mark="answered"]')).not.toBeNull();
    unmount(app, { outro: false });
  });

  test('a stopped send keeps its reason and its text actions under the bubble', async () => {
    const events = [ev(10, 'prompt')];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.rowsAnswer = [row('r1', 'failed', { body: 'hello there', bound_event: events[0]!.id })];
    });
    const labels = [...target.querySelectorAll('[data-sc-acts] button')].map((b) => b.textContent?.trim());
    expect(labels).toContain('send again');
    expect(target.querySelector('[data-side="owner"] [data-sc-mark="failed"]')?.getAttribute('data-tone')).toBe('bad');
    unmount(app, { outro: false });
  });

  test('every key on a delivery line is an icon with an accessible name', async () => {
    const events = [ev(10, 'prompt', { origin: 'crosstalk', origin_source: 'harness' })];
    const { target, app } = await draw((api) => {
      api.newest = page(events, { next: cursorAt(100) });
      api.body = async () => ({ body: 'x\ny', truncated: false, withheld: null, crosstalk: { from: 'docs', message_id: 'm-2' } });
    });
    const keys = [...target.querySelectorAll('[data-sc-line="delivery"] button')];
    expect(keys.length).toBeGreaterThan(0);
    for (const key of keys) {
      expect(key.getAttribute('aria-label')).toBeTruthy();
      expect(key.textContent?.trim()).toBe('');
    }
    unmount(app, { outro: false });
  });
});

describe('a chat opened before the conversation file exists', () => {
  test('shows the first lines when the file appears, with no reload (the listing names the session\'s uuid, so its frames are not dropped)', async () => {
    const api = new FakeApi();
    const feed = new FakeFeed();
    const real = api.state.bind(api);
    api.state = async () => { throw new ApiError('no transcript yet', 404, 'not_found'); };
    api.newest = page([ev(10, 'prompt'), ev(20, 'reply')], { next: cursorAt(100) });
    const store = new ChatStore('ses_1', { api, feed, row: () => ({ activity_status: 'idle', session_uuid: UUID }) });
    store.start();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ChatScreen, { target, props: { store, level: 'work' } });
    await settle();
    expect([store.phase, store.events.length]).toEqual(['ready', 0]);
    api.state = real;
    feed.push(frame(1, 100));
    await settle();
    expect(store.events.length).toBe(2);
    expect(target.textContent).toContain('text of');
    unmount(app, { outro: false });
  });
});
