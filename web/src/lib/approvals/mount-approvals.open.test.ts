/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

type Reply = { items: unknown[] } | Error;
let reply: Reply = { items: [] };
let failFirst = 0;
let gate: Promise<void> | null = null;
let refuse = false;
let listReads = 0;
const posts: string[] = [];

vi.mock('../../opscenter/api/auth.svelte', () => ({
  auth: { state: 'signed-in' },
  initAuth: async () => {},
  ApiError: class ApiError extends Error {},
  authFetch: async (path: string) => {
    if (failFirst > 0) { failFirst -= 1; throw new Error('not signed in yet'); }
    if (path !== '/approvals') {
      posts.push(path);
      if (refuse) throw new Error('the dialog changed');
      return null;
    }
    listReads += 1;
    const seen = reply;
    if (gate) await gate;
    if (seen instanceof Error) throw seen;
    return seen;
  },
}));
vi.mock('../../opscenter/api/events.svelte', () => ({ subscribe: () => () => {} }));
vi.mock('../resource-push/boot', () => ({ resourcePush: () => ({ isLive: () => false, pushOrPoll: () => {}, onChange: () => () => {} }) }));

import { answerAll, answerDialog, approvals, decideAgentAction, inboxFocus, noticeKey, refreshApprovals } from './approvals.svelte';
import { closePanel, openApprovalFor, wireAskOpeners } from './mount-approvals.svelte';
import DrawerQuestions from '../drawer-tabs/DrawerQuestions.svelte';
import { setLocale } from '../i18n/index.svelte';

setLocale('en');

function item(id: string, session: string): Record<string, unknown> {
  return { id, source: 'dialog', session_id: session, session_name: `name_${session}`, kind: 'permission', question: `q ${id}`, fingerprint: 'f', rows: [{ label: 'yes', role: 'option' }] };
}

const win = window as unknown as { ToastNavigate?: unknown; ToastManager?: unknown; API?: unknown };
const go = vi.fn();
const add = vi.fn();
const dismiss = vi.fn();

function panelCards(): string[] {
  return [...document.querySelectorAll('[data-approval-card]')].map((el) => el.getAttribute('data-approval-card') ?? '');
}

async function settle(): Promise<void> {
  await refreshApprovals();
  await tick();
  await tick();
}

afterEach(async () => {
  if (document.querySelector('[data-approval-inbox]')) {
    reply = { items: [] };
    inboxFocus.session = null;
    closePanel();
  }
  document.body.innerHTML = '';
  reply = { items: [] };
  approvals.items = [];
  approvals.status = 'idle';
  inboxFocus.session = null;
  vi.useRealTimers();
  failFirst = 0;
  gate = null;
  refuse = false;
  vi.unstubAllGlobals();
  posts.length = 0;
  win.API = undefined;
  go.mockClear();
  add.mockClear();
  dismiss.mockClear();
});

function install(): void {
  win.ToastNavigate = { go };
  win.ToastManager = { add, dismiss };
}

describe('openApprovalFor', () => {
  test('opens on that session\'s item and never navigates', async () => {
    install();
    reply = { items: [item('dlg:ses_2:b', 'ses_2'), item('dlg:ses_1:a', 'ses_1')] };
    expect(await openApprovalFor('ses_1')).toBe('opened');
    await tick();
    expect(document.querySelector('[data-approval-inbox]')).not.toBeNull();
    expect(panelCards()).toEqual(['dlg:ses_1:a']);
    expect(go).not.toHaveBeenCalled();
    expect(add).not.toHaveBeenCalled();
  });

  test('closes itself immediately when no item is left anywhere, not when only that session is done', async () => {
    install();
    reply = { items: [item('dlg:ses_1:a', 'ses_1'), item('dlg:ses_2:b', 'ses_2')] };
    await openApprovalFor('ses_1');
    await tick();
    reply = { items: [item('dlg:ses_2:b', 'ses_2')] };
    await settle();
    expect(document.querySelector('[data-approval-inbox]')).not.toBeNull();
    expect(panelCards()).toEqual(['dlg:ses_2:b']);
    reply = { items: [] };
    await settle();
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
    expect(document.querySelector('[data-approval-empty]')).toBeNull();
  });

  test('stays open between the questions of one multi-question ask (item id changes, session does not)', async () => {
    install();
    reply = { items: [item('dlg:ses_1:q1', 'ses_1')] };
    await openApprovalFor('ses_1');
    await tick();
    reply = { items: [item('dlg:ses_1:q2', 'ses_1')] };
    await settle();
    expect(document.querySelector('[data-approval-inbox]')).not.toBeNull();
    expect(panelCards()).toEqual(['dlg:ses_1:q2']);
  });

  test('an ask already gone opens no popup and says already answered', async () => {
    install();
    reply = { items: [item('dlg:ses_2:b', 'ses_2')] };
    win.API = { listSessions: async () => [{ session: { id: 'ses_1' }, activity_status: 'idle', startup_gate: 'ready' }] };
    expect(await openApprovalFor('ses_1')).toBe('gone');
    await tick();
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
    expect(add).toHaveBeenCalledTimes(1);
    expect((add.mock.calls[0]![0] as { title: string }).title).toBe('already answered.');
  });

  test('a list that cannot be read opens nothing and answers unknown so the caller can fall back', async () => {
    install();
    reply = new Error('offline');
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
    expect(add).not.toHaveBeenCalled();
  });
});

describe('cold start and undecodable items', () => {
  test('a first failed read is retried once before the list is called unreadable', async () => {
    install();
    failFirst = 1;
    reply = { items: [item('dlg:ses_1:a', 'ses_1')] };
    expect(await openApprovalFor('ses_1')).toBe('opened');
  });

  test('?approvals=<id> on a cold start that cannot read the list opens the session instead of nothing', async () => {
    install();
    reply = new Error('offline');
    window.history.replaceState(null, '', '/?approvals=ses_9');
    wireAskOpeners();
    await vi.waitFor(() => expect(go).toHaveBeenCalledWith({ session_id: 'ses_9' }));
    expect(window.location.search).toBe('');
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
    (window as unknown as { __askOpenersWired?: boolean }).__askOpenersWired = false;
  });

  test('an idle row whose startup gate is ready and has no item is answered: gone, not the terminal', async () => {
    install();
    win.API = { listSessions: async () => [{ session: { id: 'ses_1' }, activity_status: 'idle', startup_gate: 'ready' }] };
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('gone');
    expect(add).toHaveBeenCalledTimes(1);
  });

  test('a listing that throws or is unreadable is unknown, not "already answered": the session opens', async () => {
    install();
    reply = { items: [] };
    win.API = { listSessions: async () => { throw new Error('offline'); } };
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    win.API = { listSessions: async () => ({ not: 'an array' }) };
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    win.API = {};
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    expect(add).not.toHaveBeenCalled();
  });

  test('a readable listing without the ask still says already answered', async () => {
    install();
    win.API = { listSessions: async () => [{ session: { id: 'ses_other' }, activity_status: 'question' }] };
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('gone');
    expect(add).toHaveBeenCalledTimes(1);
  });

  test('a row this browser saved last time knows no status: the session opens, not "already answered"', async () => {
    install();
    const row = { session: { id: 'ses_1' }, activity_status: 'unknown', startup_gate: null, provisional: true };
    win.API = { listSessions: async () => [row] };
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    expect(add).not.toHaveBeenCalled();
  });

  test('a session on a startup screen with no item opens the session', async () => {
    install();
    win.API = { listSessions: async () => [{ session: { id: 'ses_1' }, activity_status: 'idle', startup_gate: 'awaiting_startup_prompt' }] };
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('unknown');
  });

  test('an item the server could not decode while the session still waits opens the session, not "already answered"', async () => {
    install();
    win.API = { listSessions: async () => [{ session: { id: 'ses_1' }, activity_status: 'question' }] };
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('unknown');
    expect(add).not.toHaveBeenCalled();
  });
});

describe('the held list (#3636)', () => {
  function hold(): () => void {
    let open!: () => void;
    gate = new Promise<void>((done) => { open = done; });
    return () => { gate = null; open(); };
  }

  async function heldList(...items: Record<string, unknown>[]): Promise<void> {
    install();
    reply = { items };
    await refreshApprovals();
  }

  test('opens on a held item without waiting for the read', async () => {
    await heldList(item('dlg:ses_1:a', 'ses_1'));
    hold();
    expect(await openApprovalFor('ses_1')).toBe('opened');
    await tick();
    expect(panelCards()).toEqual(['dlg:ses_1:a']);
  });

  test('a held card answered elsewhere closes and says so instead of showing another agent\'s', async () => {
    await heldList(item('dlg:ses_1:a', 'ses_1'), item('dlg:ses_2:b', 'ses_2'));
    reply = { items: [item('dlg:ses_2:b', 'ses_2')] };
    expect(await openApprovalFor('ses_1')).toBe('opened');
    await vi.waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    await tick();
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
  });

  test('a held card answered elsewhere moves to that agent\'s next ask, never to another agent\'s card', async () => {
    await heldList(action(), item('dlg:ses_2:b', 'ses_2'));
    reply = { items: [item('dlg:ses_2:b', 'ses_2'), { ...item('act_2', 'ses_1'), source: 'agent_action' }] };
    await openApprovalFor('ses_1');
    await settle();
    expect(panelCards()).toEqual(['act_2']);
  });

  test('the re-read leaves a second card of the same agent, reached by paging, on screen', async () => {
    const both = [item('dlg:ses_1:a', 'ses_1'), { ...item('act_1', 'ses_1'), source: 'agent_action' }];
    await heldList(...both);
    const release = hold();
    await openApprovalFor('ses_1');
    await tick();
    [...document.querySelectorAll<HTMLElement>('[data-approval-pager] button')].at(-1)!.click();
    await tick();
    release();
    await settle();
    expect(panelCards()).toEqual(['act_1']);
  });

  const action = (): Record<string, unknown> => ({ ...item('act_1', 'ses_1'), source: 'agent_action' });

  test('an accepted agent action drops the card at once, and a read begun before it cannot put it back', async () => {
    await heldList(action(), item('dlg:ses_2:b', 'ses_2'));
    const release = hold();
    const stale = refreshApprovals();
    reply = { items: [item('dlg:ses_2:b', 'ses_2')] };
    expect(await decideAgentAction(approvals.items[0]!, true)).toBe(true);
    expect(approvals.items.map((i) => i.id)).toEqual(['dlg:ses_2:b']);
    release();
    await stale;
    expect(approvals.items.map((i) => i.id)).toEqual(['dlg:ses_2:b']);
  });

  test('a refused answer keeps the card and its reason', async () => {
    await heldList(item('dlg:ses_1:a', 'ses_1'));
    refuse = true;
    const card = approvals.items[0]!;
    expect(await answerDialog(card, { option: 'yes' })).toBe(false);
    expect(approvals.items.map((i) => i.id)).toEqual(['dlg:ses_1:a']);
    expect(approvals.notices[noticeKey(card)]).toBeTruthy();
  });

  const a = (): Record<string, unknown> => item('dlg:ses_1:a', 'ses_1');
  const b = (): Record<string, unknown> => item('dlg:ses_2:b', 'ses_2');

  test('a linked computer\'s card waits for the read, so a stale one never turns into another agent\'s', async () => {
    await heldList(item('remote:peer-a:dlg:1', 'remote:peer-a:ses_9'), b());
    reply = { items: [b()] };
    const release = hold();
    const opened = openApprovalFor('remote:peer-a:ses_9');
    await tick();
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
    release();
    expect(await opened).toBe('unknown');
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
  });

  test.each(['remote:peer-a:ses_9', 'ses_9'])('an older click that had to read (%s) never takes the place of a newer click\'s card', async (older) => {
    await heldList(b());
    reply = { items: [item('dlg:older', older), b()] };
    const release = hold();
    const first = openApprovalFor(older);
    expect(await openApprovalFor('ses_2')).toBe('opened');
    release();
    const outcome = await first;
    await settle();
    expect(panelCards()).toEqual(['dlg:ses_2:b']);
    expect(outcome).toBe('superseded');
  });

  test('an older click that finds nothing says nothing once a newer click opened a card', async () => {
    await heldList(b());
    let answerListing: ((rows: unknown[]) => void) | undefined;
    win.API = { listSessions: () => new Promise((done) => { answerListing = done; }) };
    const first = openApprovalFor('ses_9');
    await vi.waitFor(() => expect(answerListing).toBeDefined());
    await openApprovalFor('ses_2');
    answerListing!([]);
    expect(await first).toBe('superseded');
    expect(add).not.toHaveBeenCalled();
  });

  test('answering the open card while a clicked one is being read does not lose the clicked one', async () => {
    await heldList(action(), b());
    await openApprovalFor('ses_1');
    await settle();
    reply = { items: [b(), item('dlg:ses_9:c', 'ses_9')] };
    const release = hold();
    const clicked = openApprovalFor('ses_9');
    hold();
    expect(await decideAgentAction(approvals.items[0]!, true)).toBe(true);
    release();
    expect(await clicked).toBe('opened');
    await tick();
    expect(panelCards()).toEqual(['dlg:ses_9:c']);
  });

  test('paging to another card before the read lands keeps that card up', async () => {
    await heldList(a(), b());
    reply = { items: [b()] };
    const release = hold();
    await openApprovalFor('ses_1');
    await tick();
    [...document.querySelectorAll<HTMLElement>('[data-approval-pager] button')].at(-1)!.click();
    await tick();
    release();
    await settle();
    expect(panelCards()).toEqual(['dlg:ses_2:b']);
    expect(add).not.toHaveBeenCalled();
  });

  test('a lone held card already answered says so instead of just vanishing', async () => {
    await heldList(a());
    reply = { items: [] };
    expect(await openApprovalFor('ses_1')).toBe('opened');
    await vi.waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    expect(document.querySelector('[data-approval-inbox]')).toBeNull();
  });

  test('a click whose slow read is overtaken by a pushed one opens from that newer list, with no third read', async () => {
    await heldList(b());
    reply = { items: [b(), item('remote:peer-a:dlg:1', 'remote:peer-a:ses_9')] };
    const release = hold();
    const clicked = openApprovalFor('remote:peer-a:ses_9');
    gate = null;
    await refreshApprovals();
    const before = listReads;
    release();
    expect(await clicked).toBe('opened');
    expect(listReads).toBe(before);
  });

  const press = (label: string): void => [...document.querySelectorAll<HTMLButtonElement>('[data-approval-inbox] button, [data-approval-foot] button')]
    .find((button) => button.textContent?.includes(label))!.click();

  test.each([['alone', []], ['with another agent waiting', [b()]]])('two prompts in a row from one agent, %s: the second shows in place and gets the second yes', async (_name, others) => {
    await heldList(a(), ...others);
    await openApprovalFor('ses_1');
    await settle();
    reply = { items: [...others, item('dlg:ses_1:next', 'ses_1')] };
    const release = hold();
    press('yes');
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(panelCards()).toEqual(['dlg:ses_1:a']);
    release();
    await vi.waitFor(() => expect(panelCards()).toEqual(['dlg:ses_1:next']));
    press('yes');
    await vi.waitFor(() => expect(posts).toEqual(Array(2).fill('/sessions/ses_1/dialog/answer')));
  });

  test.each([
    ['a dismissed dialog', () => answerDialog(approvals.items[0]!, { dismiss: true })],
    ['a submitted ask', () => answerAll(approvals.items[0]!, [])],
  ])('%s stays until the re-read', async (_name, answer) => {
    await heldList(a(), b());
    const release = hold();
    const done = answer();
    await new Promise((r) => setTimeout(r, 0));
    expect(approvals.items.map((i) => i.id)).toEqual(['dlg:ses_1:a', 'dlg:ses_2:b']);
    release();
    await done;
  });

  test('the second click of a double click presses nothing on the card that took its place', async () => {
    await heldList(a());
    await openApprovalFor('ses_1');
    await tick();
    const yes = [...document.querySelectorAll<HTMLElement>('[data-approval-inbox] button, [data-approval-foot] button')]
      .find((button) => button.textContent?.includes('yes'))!;
    const click = (target: Element, detail: number) => target.dispatchEvent(new MouseEvent('click', { bubbles: true, detail }));
    click(yes, 2);
    click(document.querySelector('[data-approval-card]')!, 1);
    click(document.body, 1);
    click(yes, 2);
    await settle();
    expect(posts).toEqual([]);
    yes.click();
    await vi.waitFor(() => expect(posts).toHaveLength(1));
  });

  function fast(root: ParentNode, selector: string, detail: number): void {
    root.querySelector(selector)!.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail }));
    flushSync();
  }

  test('fast clicks inside one ask all count: next moves a question each time, and a box ticks and unticks', async () => {
    const options = [{ label: 'Red', description: '' }, { label: 'Blue', description: '' }];
    await heldList({
      ...a(), kind: 'ask_user_question', questions_state: 'matched', questions_fingerprint: 'q'.repeat(64),
      questions: ['one', 'two', 'three', 'four'].map((header) => ({ header, question: `${header}?`, multi_select: true, options })),
    });
    await openApprovalFor('ses_1');
    await tick();
    const ticked = () => document.querySelector('[data-ask-option="Red"]')?.getAttribute('aria-checked');
    fast(document, '[data-ask-option="Red"]', 1);
    expect(ticked()).toBe('true');
    fast(document, '[data-ask-option="Red"]', 2);
    expect(ticked()).toBe('false');
    for (const [detail, panel] of [[1, '1'], [2, '2'], [3, '3']] as const) {
      fast(document, '[data-ask-next]', detail);
      expect(document.querySelector('[data-ask-panel]')?.getAttribute('data-ask-panel')).toBe(panel);
    }
  });

  test.each(['window', 'drawer'])('a double click on approve in the %s answers one agent action, never the next one', async (host) => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: true, media: query }));
    await heldList(action(), { ...action(), id: 'act_2', session_id: 'ses_2' });
    let root: ParentNode = document;
    let drawer: Record<string, unknown> | null = null;
    if (host === 'window') {
      await openApprovalFor('ses_1');
    } else {
      root = document.body.appendChild(document.createElement('div'));
      drawer = mount(DrawerQuestions, { target: root as HTMLElement });
    }
    await tick();
    flushSync();
    reply = { items: [{ ...action(), id: 'act_2', session_id: 'ses_2' }] };
    fast(root, '[data-approval-card="act_1"] [data-approval-approve-action], [data-approval-foot] [data-approval-approve-action]', 1);
    await vi.waitFor(() => expect(approvals.items.map((i) => i.id)).toEqual(['act_2']));
    await tick();
    flushSync();
    const next = '[data-approval-card="act_2"] [data-approval-approve-action], [data-approval-foot] [data-approval-approve-action]';
    fast(root, next, 2);
    fast(root, next, 3);
    await new Promise((r) => setTimeout(r, 0));
    expect(posts).toEqual(['/agent-actions/act_1/approve']);
    fast(root, next, 1);
    await vi.waitFor(() => expect(posts).toEqual(['/agent-actions/act_1/approve', '/agent-actions/act_2/approve']));
    if (drawer) unmount(drawer);
  });
});
