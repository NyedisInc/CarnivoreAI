/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';

type Call = { path: string; method: string; body: unknown };
const calls: Call[] = [];
let reply: { items: unknown[] } = { items: [] };
let refuse: string | null = null;

vi.mock('../../opscenter/api/auth.svelte', async (original) => {
  const real = await original<typeof import('../../opscenter/api/auth.svelte')>();
  return {
    ...real,
    authFetch: async (path: string, init?: { method?: string; body?: string }) => {
      calls.push({ path, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(init.body) : undefined });
      if (init?.method === 'POST' && refuse) throw new real.ApiError('conflict', 409, null, { detail: { reason: refuse } });
      return path === '/approvals' ? reply : { answered: true };
    },
  };
});
vi.mock('../../opscenter/api/events.svelte', () => ({ subscribe: () => () => {} }));
vi.mock('../../lib/resource-push/boot', () => ({ resourcePush: () => ({ isLive: () => false, pushOrPoll: () => {}, onChange: () => () => {} }) }));

import { flushSync, mount, tick, unmount } from 'svelte';
import ChatScreen from './ChatScreen.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, cursorAt, ev, page } from './fixtures/chat';
import { approvals, refreshApprovals } from '../../lib/approvals/approvals.svelte';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import { setLocale } from '../../lib/i18n/index.svelte';
import { readFileSync } from 'node:fs';
import { ASK_ACTIVATION_DELAY_MS } from './wait-card';

const askCss = readFileSync('src/plugins/sessionchat/ask.css', 'utf8');

setLocale('en');

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
};

const BASE = { source: 'dialog', host: 'local', session_id: 'ses_1', session_name: 'pizza', fingerprint: 'f1', created_at: 1_700_000_000 };
const SINGLE = {
  ...BASE, id: 'dlg:ses_1:a1', kind: 'ask_user_question', question: 'Which color should the button be?', questions_state: 'no_transcript',
  rows: [{ label: 'Red', role: 'option', description: 'warm and loud' }, { label: 'Blue', role: 'option', description: 'cool and calm' }],
};
const WHOLE = {
  ...BASE, id: 'dlg:ses_1:w1', kind: 'ask_user_question', question: 'Which color?', rows: [], questions_state: 'matched', questions_fingerprint: 'q'.repeat(64),
  questions: [
    { header: 'Color', question: 'Which color?', multi_select: false, options: [{ label: 'Red', description: 'warm' }, { label: 'Blue', description: 'cool' }] },
    { header: 'Toppings', question: 'Which toppings?', multi_select: true, options: [{ label: 'Cheese', description: 'melty' }, { label: 'Peppers', description: 'hot' }] },
  ],
};
const PERMISSION = {
  ...BASE, id: 'dlg:ses_1:p1', kind: 'permission', question: 'Do you want to proceed?', plain_yes: 'Yes', plain_no: 'No', summary: 'Bash: ls -la /tmp/demo',
  body: 'ls -la /tmp/demo', rows: [{ label: 'Yes', role: 'option' }, { label: 'No', role: 'option' }],
};
const PLAN = {
  ...BASE, id: 'dlg:ses_1:pl', kind: 'plan_approval', question: 'Ready to code?', body: 'PLAN STEP ONE: rename the demo file',
  rows: [{ label: 'Yes, proceed', role: 'option' }, { label: 'No, keep planning', role: 'option' }],
};
const TRUST = {
  ...BASE, id: 'dlg:ses_1:t1', kind: 'folder_trust', startup_kind: 'trust', question: 'Trust this folder?', body: 'Only trust folders you wrote.',
  rows: [{ label: 'Yes, I trust this folder', role: 'option' }, { label: 'No, exit', role: 'option' }],
};
const HELD = {
  ...BASE, id: 'dlg:ses_1:h1', kind: 'other', startup_kind: 'held_peer_message', question: 'A message from another session was held', body: 'hello from the demo peer',
  rows: [{ label: 'Deny', role: 'option' }, { label: 'Deliver this message to Claude', role: 'option' }],
};
const UNREADABLE = { ...BASE, id: 'dlg:ses_1:u1', kind: 'unreadable', question: '', rows: [] };

const apps: ReturnType<typeof mount>[] = [];
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app, { outro: false });
  document.body.innerHTML = '';
  reply = { items: [] };
  refuse = null;
  calls.length = 0;
  approvals.items = [];
  approvals.notices = {};
  drafts.clear();
  sends.reset();
});

async function draw(items: unknown[], opts: { tool?: string | null; status?: string; session?: string } = {}) {
  reply = { items };
  await refreshApprovals();
  const api = new FakeApi();
  const call = opts.tool === null ? [] : [ev(30, 'tool_call', { name: opts.tool ?? 'AskUserQuestion' })];
  api.newest = page([ev(10, 'prompt'), ev(20, 'reply'), ...call], { next: cursorAt(100) });
  const store = new ChatStore(opts.session ?? 'ses_1', { api, feed: new FakeFeed(), row: () => ({ activity_status: opts.status ?? 'question' }) });
  store.start();
  const target = document.createElement('div');
  document.body.appendChild(target);
  apps.push(mount(ChatScreen, { target, props: { store, level: 'work' } }));
  await settle();
  return { target, store };
}

const posts = (): Call[] => calls.filter((c) => c.method === 'POST');
const q = (target: HTMLElement, sel: string): HTMLElement => target.querySelector<HTMLElement>(sel)!;
const click = async (target: HTMLElement, sel: string): Promise<void> => { q(target, sel).click(); await settle(); };

describe('one question', () => {
  test('is the last thing in the log, in one yellow frame, with its text, its options and their descriptions', async () => {
    const { target } = await draw([SINGLE]);
    const flow = q(target, '.sc-flow');
    expect(flow.lastElementChild?.matches('[data-sc-ask]')).toBe(true);
    expect(target.querySelectorAll('[data-sc-ask]')).toHaveLength(1);
    expect(q(target, '[data-sc-ask]').textContent).toContain('waiting on you');
    expect(q(target, '[data-sc-ask]').textContent).toContain('Which color should the button be?');
    expect(q(target, '[data-sc-ask]').textContent).toContain('warm and loud');
    expect(target.querySelectorAll('[data-ap-option]')).toHaveLength(2);
    expect(target.querySelector('[data-sc-wait]')).toBeNull();
  });

  test('nothing is preselected and nothing is sent until the owner clicks an option', async () => {
    const { target } = await draw([SINGLE]);
    await settle();
    expect(posts()).toEqual([]);
    expect(target.querySelectorAll('[aria-checked="true"], [aria-pressed="true"]')).toHaveLength(0);
    await click(target, '[data-ap-option]');
    expect(posts()).toHaveLength(1);
    expect(posts()[0]!.path).toBe('/sessions/ses_1/dialog/answer');
    expect(posts()[0]!.body).toEqual({ fingerprint: 'f1', choice: { option: 'Red' } });
  });

  test('a key in the message box never answers it', async () => {
    const { target } = await draw([SINGLE]);
    const input = q(target, '[data-sc-input]') as HTMLTextAreaElement;
    input.focus();
    for (const key of ['1', '2', 'Enter', 'y']) input.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '1', bubbles: true }));
    await settle();
    expect(posts()).toEqual([]);
  });

  test('free text goes through core\'s Other box', async () => {
    const { target } = await draw([{ ...SINGLE, has_other: true }]);
    const box = target.querySelector('.ap-other input') as HTMLInputElement;
    box.value = 'Green please';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    (target.querySelector('.ap-other button[type="submit"]') as HTMLElement).click();
    await settle();
    expect(posts()[0]!.body).toEqual({ fingerprint: 'f1', choice: { other: 'Green please' } });
  });
});

describe('a whole ask', () => {
  test('shows every question on tabs and sends all answers once, multi-select included', async () => {
    const { target } = await draw([WHOLE]);
    expect(target.querySelectorAll('.ak-tabs [role="tab"]')).toHaveLength(2);
    expect(target.querySelector('[data-jump], .ak-foot [data-ap-jump]')).toBeNull();
    await click(target, '[data-ask-option="Blue"]');
    await click(target, '.ak-tabs [data-tab="1"]');
    await click(target, '[data-ask-option="Cheese"]');
    await click(target, '[data-ask-option="Peppers"]');
    expect(posts()).toEqual([]);
    await click(target, '[data-ask-submit]');
    expect(posts()).toEqual([{
      method: 'POST', path: '/sessions/ses_1/dialog/answer-all',
      body: { questions_fingerprint: 'q'.repeat(64), answers: [{ option: 'Blue' }, { options: ['Cheese', 'Peppers'] }] },
    }]);
  });

  test('a 409 says so in plain words inside the card and keeps what was picked while the question is the same', async () => {
    const { target } = await draw([WHOLE]);
    await click(target, '[data-ask-option="Blue"]');
    refuse = 'dialog_changed';
    await click(target, '[data-ask-submit]');
    expect(q(target, '[data-sc-ask] [data-approval-notice]').textContent?.length).toBeGreaterThan(5);
    expect(q(target, '[data-ask-option="Blue"]').getAttribute('aria-checked')).toBe('true');
  });

  test('a changed ask starts clean', async () => {
    const { target } = await draw([WHOLE]);
    await click(target, '[data-ask-option="Blue"]');
    reply = { items: [{ ...WHOLE, id: 'dlg:ses_1:w2', questions_fingerprint: 'r'.repeat(64) }] };
    await refreshApprovals();
    await settle();
    expect(q(target, '[data-ask-option="Blue"]').getAttribute('aria-checked')).toBe('false');
  });
});

describe('the other kinds', () => {
  test('a permission prompt shows its command and answers with a plain yes only on the owner\'s click', async () => {
    const { target } = await draw([PERMISSION], { tool: 'Bash' });
    expect(q(target, '[data-sc-ask]').textContent).toContain('ls -la /tmp/demo');
    await click(target, '[data-approval-approve-go]');
    expect(posts()[0]!.body).toEqual({ fingerprint: 'f1', choice: { plain: 'yes' } });
  });

  test('a plan shows its whole body open, not folded under details', async () => {
    const { target } = await draw([PLAN], { tool: 'ExitPlanMode' });
    expect((target.querySelector('[data-qc-details]') as HTMLDetailsElement).open).toBe(true);
    expect(q(target, '[data-approval-body]').textContent).toContain('PLAN STEP ONE');
  });

  test('a trust screen shows its warning and keeps its yes for the owner\'s click', async () => {
    const { target } = await draw([TRUST], { tool: 'none' });
    expect(q(target, '[data-sc-ask]').textContent).toContain('Only trust folders you wrote.');
    expect(posts()).toEqual([]);
    expect(target.querySelectorAll('[data-ap-option]').length).toBe(2);
  });

  test('a held peer message shows its text and its Deliver and Deny rows', async () => {
    const { target } = await draw([HELD], { tool: 'none' });
    expect(q(target, '[data-sc-ask]').textContent).toContain('hello from the demo peer');
    expect(target.querySelectorAll('[data-ap-option]').length).toBe(2);
    expect(posts()).toEqual([]);
  });

  test('an unreadable dialog keeps today\'s words and the card is not drawn', async () => {
    const { target } = await draw([UNREADABLE]);
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
    expect(q(target, '[data-sc-wait]').textContent).toContain('waiting on you in the terminal');
  });

  test('no item at all (always deliver, a clipped screen) keeps today\'s words', async () => {
    const { target } = await draw([]);
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
    expect(q(target, '[data-sc-wait]').textContent).toContain('waiting on you in the terminal');
  });

  test('a paired computer\'s item is not this session\'s card', async () => {
    const { target } = await draw([{ ...SINGLE, host: 'peer-1', session_id: 'remote:peer-1:pizza' }]);
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
  });
});

describe('the timeline and the box', () => {
  test('the timeline\'s own call for the question is not drawn twice, and draws again once the card is gone', async () => {
    const { target } = await draw([SINGLE]);
    expect(target.querySelector('[data-sc-line="tools"]')).toBeNull();
    reply = { items: [] };
    await refreshApprovals();
    await settle();
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
    expect(target.querySelector('[data-sc-line="tools"]')).not.toBeNull();
  });

  test('the text claude wrote just before the question is above the card', async () => {
    const { target } = await draw([SINGLE]);
    const kids = [...q(target, '.sc-flow').children];
    const reply = kids.findIndex((el) => el.matches('[data-side="claude"]'));
    expect(reply).toBeGreaterThanOrEqual(0);
    expect(reply).toBeLessThan(kids.findIndex((el) => el.matches('[data-sc-ask]')));
  });

  test('a message box line says a message sent now waits until the question is answered', async () => {
    const { target } = await draw([SINGLE]);
    expect(q(target, '[data-sc-held-note]').textContent).toContain('waits until it is answered');
  });

  test('answered somewhere else: the card goes, the conversation goes on, and focus goes to the log (never the box) only if it was in the card', async () => {
    const { target } = await draw([SINGLE]);
    const input = q(target, '[data-sc-input]') as HTMLTextAreaElement;
    const option = q(target, '[data-ap-option]');
    option.focus();
    expect(document.activeElement).toBe(option);
    reply = { items: [] };
    await refreshApprovals();
    await settle();
    await tick();
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
    expect(document.activeElement).toBe(q(target, '[data-sc-log]'));
    expect(document.activeElement).not.toBe(input);
  });

  test('typing in the card\'s own field when the question is answered elsewhere never reaches the message box', async () => {
    const { target } = await draw([{ ...SINGLE, has_other: true }]);
    const field = target.querySelector('.ap-other input') as HTMLInputElement;
    field.focus();
    reply = { items: [] };
    await refreshApprovals();
    await settle();
    await tick();
    expect(document.activeElement).not.toBe(q(target, '[data-sc-input]'));
  });

  test('a card that goes while focus was elsewhere leaves focus where it was', async () => {
    const { target } = await draw([SINGLE]);
    const other = document.createElement('button');
    document.body.appendChild(other);
    other.focus();
    reply = { items: [] };
    await refreshApprovals();
    await settle();
    expect(document.activeElement).toBe(other);
    expect(target.querySelector('[data-sc-ask]')).toBeNull();
  });

  test('arriving does not take focus from the box', async () => {
    const { target } = await draw([]);
    const input = q(target, '[data-sc-input]') as HTMLTextAreaElement;
    input.focus();
    reply = { items: [SINGLE] };
    await refreshApprovals();
    await settle();
    expect(target.querySelector('[data-sc-ask]')).not.toBeNull();
    expect(document.activeElement).toBe(input);
  });

  test('the caption is the one announcement; the card body is not a live region', async () => {
    const { target } = await draw([SINGLE]);
    expect(target.querySelectorAll('[data-sc-ask] [role="status"]')).toHaveLength(1);
    expect(q(target, '.sc-ask-body').getAttribute('aria-live')).toBe('off');
  });
});

const REVIEW = {
  ...BASE, id: 'dlg:ses_1:r1', kind: 'ask_user_question', question: 'Color:  Red Sizes:  Small, Large Name:   Ada', questions_state: 'no_transcript',
  body: '  Ask  Color ✔   Sizes ✔   Name ✔   Submit\n  Color:  Red\n  Sizes:  Small, Large\n  Name:   Ada\n  ❯ 1. Submit answers\n    2. Cancel',
  tabs: [{ title: 'Color', answered: true }, { title: 'Sizes', answered: true }, { title: 'Name', answered: true }], question_index: 3,
  rows: [{ label: 'Submit answers', role: 'option' }, { label: 'Cancel', role: 'option' }],
};

describe('the final review screen of a multi-question ask', () => {
  test('shows one line per answer, then the two buttons', async () => {
    const { target } = await draw([REVIEW]);
    const lines = [...target.querySelectorAll('[data-sc-review] li')].map((li) => li.textContent?.replace(/\s+/g, ' ').trim());
    expect(lines).toEqual(['Color: Red', 'Sizes: Small, Large', 'Name: Ada']);
    expect(q(target, '[data-sc-ask]').textContent).not.toContain('Red Sizes');
    expect([...target.querySelectorAll('[data-ap-option]')].map((b) => b.textContent?.trim())).toEqual(['Submit answers', 'Cancel']);
  });

  test('a review the pane cannot split keeps core\'s own text', async () => {
    const { target } = await draw([{ ...REVIEW, body: 'something else' }]);
    expect(target.querySelector('[data-sc-review]')).toBeNull();
    expect(q(target, '[data-sc-ask]').textContent).toContain('Color:');
  });
});

describe('a card taller than the chat', () => {
  test('the log tells the card how tall the chat is, and again when the chat is resized', async () => {
    const watchers: Array<() => void> = [];
    vi.stubGlobal('ResizeObserver', class { constructor(cb: () => void) { watchers.push(cb); } observe(): void {} disconnect(): void {} });
    let height = 320;
    const proto = Object.getOwnPropertyDescriptor(Element.prototype, 'clientHeight');
    Object.defineProperty(HTMLElement.prototype, 'clientHeight', { get: () => height, configurable: true });
    try {
      const { target } = await draw([PLAN]);
      const log = q(target, '[data-sc-log]');
      for (const w of watchers) w();
      expect(log.style.getPropertyValue('--sc-log-h')).toBe('320px');
      height = 180;
      for (const w of watchers) w();
      expect(log.style.getPropertyValue('--sc-log-h')).toBe('180px');
    } finally {
      if (proto) Object.defineProperty(Element.prototype, 'clientHeight', proto);
      vi.unstubAllGlobals();
    }
  });

  test('the card\'s body scrolls inside the frame and the buttons stay pinned at its foot', () => {
    const css = askCss.replace(/\s+/g, ' ');
    expect(css).toMatch(/\.sc-ask \{[^}]*max-height: calc\(var\(--sc-log-h\)/);
    expect(css).toMatch(/\.sc-ask-body \{[^}]*overflow-y: auto/);
    expect(css).toMatch(/\.sc-ask-body \.ap-foot[^{]*\{[^}]*position: sticky; bottom: 0/);
    expect(css).toMatch(/\.sc-ask-body \.ak-foot/);
    expect(css).toMatch(/\.ap-foot[^{]*\{[^}]*max-height: calc\(var\(--sc-log-h\) \* var\(--sc-ask-foot-share\)\)[^}]*overflow-y: auto/);
  });
});

describe('a replaced question ignores a click aimed at the old one', () => {
  const NEXT = { ...SINGLE, id: 'dlg:ses_1:a2', fingerprint: 'f2', question: 'Which size?', rows: [{ label: 'Small', role: 'option' }, { label: 'Large', role: 'option' }] };
  const wait = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

  async function replaced(): Promise<HTMLElement> {
    const { target } = await draw([SINGLE]);
    reply = { items: [NEXT] };
    await refreshApprovals();
    await settle();
    expect(q(target, '[data-sc-ask]').textContent).toContain('Which size?');
    return target;
  }

  test('a click right after the swap, with no press inside the new card, sends nothing', async () => {
    const target = await replaced();
    await click(target, '[data-ap-option]');
    expect(posts()).toEqual([]);
  });

  test('a press inside the new card, too soon, still sends nothing; after the delay the same press answers', async () => {
    const target = await replaced();
    q(target, '[data-ap-option]').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    await click(target, '[data-ap-option]');
    expect(posts()).toEqual([]);
    await wait(ASK_ACTIVATION_DELAY_MS + 50);
    q(target, '[data-ap-option]').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    await click(target, '[data-ap-option]');
    expect(posts()).toHaveLength(1);
    expect(posts()[0]!.body).toEqual({ fingerprint: 'f2', choice: { option: 'Small' } });
  });

  test('a keyboard user can answer: a key inside the card, then Enter after the delay', async () => {
    const target = await replaced();
    await wait(ASK_ACTIVATION_DELAY_MS + 50);
    const button = q(target, '[data-ap-option]');
    button.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await click(target, '[data-ap-option]');
    expect(posts()).toHaveLength(1);
  });
});

describe('a real claude leaves no call on disk while the dialog is open', () => {
  test('a finished earlier call of the same tool stays a step while the new question is open', async () => {
    const { target } = await draw([PERMISSION], { tool: null });
    expect(q(target, '[data-sc-ask]').textContent).toContain('ls -la /tmp/demo');
    expect(target.querySelectorAll('.sc-flow [data-side="claude"]').length).toBeGreaterThan(0);
  });
});

describe('inside the chat the card shows one frame and only the question', () => {
  const MANY = { ...WHOLE, questions: [...WHOLE.questions, { header: 'Size', question: 'Which size?', multi_select: false, options: [{ label: 'Small', description: 'Small' }, { label: 'Large', description: 'big one' }] }] };

  test('one frame: core draws without its own stripe, frame or session row (a whole ask and a single question)', async () => {
    const whole = await draw([MANY]);
    expect(whole.target.querySelector('.ak')?.classList.contains('ak--bare')).toBe(true);
    expect(whole.target.querySelector('.ak-meta')).toBeNull();
    for (const app of apps.splice(0)) unmount(app, { outro: false });
    document.body.innerHTML = '';
    const one = await draw([SINGLE]);
    expect(one.target.querySelector('[data-qc-bare]')).not.toBeNull();
    expect(one.target.querySelector('.ap-card--bare')).not.toBeNull();
  });

  test('no repeated chrome: no session or project row, no "needs n answers", no "pick one" or choices count, no always-waits chip', async () => {
    const whole = await draw([{ ...MANY, project: 'demo-scratch', session_name: 'ask-live-check' }]);
    const text = q(whole.target, '[data-sc-ask]').textContent ?? '';
    for (const gone of ['ask-live-check', 'demo-scratch', 'needs 3 answers', 'pick one', 'options']) expect(text).not.toContain(gone);
    expect(text).toContain('question 1 of 3');
    expect(text).toContain('Which color?');
    for (const app of apps.splice(0)) unmount(app, { outro: false });
    document.body.innerHTML = '';
    const one = await draw([{ ...SINGLE, project: 'demo-scratch' }]);
    const single = q(one.target, '[data-sc-ask]');
    for (const gone of ['pizza', 'demo-scratch', 'needs', 'choices', 'always waits']) expect(single.textContent).not.toContain(gone);
    expect(single.querySelector('[data-qc-chip]')).toBeNull();
    expect(single.querySelector('[data-qc-headline]')).toBeNull();
    expect(single.textContent).toContain('Which color should the button be?');
  });

  test('a permission card keeps its headline and facts (only a question card drops them) and drops only the always-waits chip', async () => {
    const { target } = await draw([PERMISSION], { tool: 'Bash' });
    expect(target.querySelector('[data-qc-headline]')).not.toBeNull();
    expect(target.querySelector('[data-qc-facts]')).not.toBeNull();
    expect(target.querySelector('[data-qc-badge]')).toBeNull();
  });

  test('a description equal to its label is left out, and a different one sits under its label in the muted token', async () => {
    const same = { ...SINGLE, rows: [{ label: 'Red', role: 'option', description: ' red ' }, { label: 'Blue', role: 'option', description: 'cool and calm' }] };
    const { target } = await draw([same]);
    const notes = [...target.querySelectorAll('.ap-note')].map((n) => n.textContent?.trim());
    expect(notes).toEqual(['Blue cool and calm']);
    const titles = [...target.querySelectorAll('[data-ap-option]')].map((b) => b.getAttribute('title'));
    expect(titles).toEqual(['Red', 'Blue: cool and calm']);
    expect(askCss + readFileSync('src/lib/approvals/ApprovalCard.svelte', 'utf8')).toMatch(/\.ap-card--bare \.ap-note__desc \{ color: var\(--oc-text-muted\)/);
  });

  test('in the whole ask an equal description is not drawn either', async () => {
    const { target } = await draw([MANY]);
    await click(target, '.ak-tabs [data-tab="2"]');
    expect(q(target, '[data-ask-option="Small"]').querySelector('.oc-choice__desc')).toBeNull();
    expect(q(target, '[data-ask-option="Large"]').querySelector('.oc-choice__desc')?.textContent).toBe('big one');
  });
});
