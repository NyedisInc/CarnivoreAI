import { describe, expect, test } from 'vitest';
import type { ApprovalItem } from '../sdk';
import { buildConversation } from './model';
import { ev } from './fixtures/chat';
import { readFileSync } from 'node:fs';
import { cardKey, itemFor, pendingTool, reviewLines, waitKind } from './wait-card';

const item = (extra: Partial<ApprovalItem> = {}): ApprovalItem => ({ id: 'd1', source: 'dialog', host: 'local', session_id: 'ses_1', kind: 'ask_user_question', ...extra });

describe('itemFor', () => {
  test('finds the local dialog of the session by its key, its row id or its tmux name', () => {
    expect(itemFor([item()], { session: 'ses_1' })?.id).toBe('d1');
    expect(itemFor([item()], { session: 'carnivore_x', rowId: 'ses_1' })?.id).toBe('d1');
    expect(itemFor([item({ session_id: 'ses_9', tmux_session: 'carnivore_x' })], { session: 'ses_1', tmux: 'carnivore_x' })?.id).toBe('d1');
  });

  test('never another session\'s, a paired computer\'s, an agent action or a startup read-out', () => {
    expect(itemFor([item({ session_id: 'ses_2' })], { session: 'ses_1' })).toBeNull();
    expect(itemFor([item({ host: 'peer-1', session_id: 'remote:peer-1:x' })], { session: 'ses_1' })).toBeNull();
    expect(itemFor([item({ source: 'agent_action' })], { session: 'ses_1' })).toBeNull();
    expect(itemFor([item({ source: 'startup_prompt' })], { session: 'ses_1' })).toBeNull();
    expect(itemFor([], { session: 'ses_1' })).toBeNull();
  });

  test('an empty tmux name matches nothing (an item with no tmux name is not every session\'s)', () => {
    expect(itemFor([item({ session_id: 'ses_9', tmux_session: undefined })], { session: 'ses_1', tmux: '' })).toBeNull();
    expect(itemFor([item({ session_id: 'ses_9', tmux_session: '' })], { session: 'ses_1', tmux: '' })).toBeNull();
  });
});

describe('waitKind and cardKey', () => {
  const whole = item({ questions_state: 'matched', questions_fingerprint: 'q'.repeat(64), questions: [{ header: 'a', question: 'b', multi_select: false, options: [] }] });
  test('a matched ask is the whole ask form, an unreadable dialog is plain words, the rest is the standard card', () => {
    expect(waitKind(whole)).toBe('ask');
    expect(waitKind(item({ kind: 'unreadable' }))).toBe('words');
    expect(waitKind(item({ kind: 'permission' }))).toBe('card');
    expect(waitKind(item())).toBe('card');
  });

  test('the same ask keeps its key through a re-read, a changed ask gets a new one', () => {
    expect(cardKey(whole)).toBe(cardKey({ ...whole, id: 'd2' }));
    expect(cardKey(whole)).not.toBe(cardKey({ ...whole, questions_fingerprint: 'r'.repeat(64) }));
    expect(cardKey(item({ kind: 'permission' }))).not.toBe(cardKey(item({ kind: 'permission', id: 'd2' })));
  });
});

describe('pendingTool and the conversation', () => {
  test('names the tool call a question is', () => {
    expect(pendingTool(item())).toBe('AskUserQuestion');
    expect(pendingTool(item({ kind: 'plan_approval' }))).toBe('ExitPlanMode');
    expect(pendingTool(item({ kind: 'permission', summary: 'Bash: ls -la' }))).toBe('Bash');
    expect(pendingTool(item({ kind: 'folder_trust' }))).toBeNull();
  });

  test('the newest call of that tool is not drawn while the card shows it; older calls and other tools stay', () => {
    const events = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'AskUserQuestion' }), ev(30, 'tool_call', { name: 'Read' }), ev(40, 'tool_call', { name: 'AskUserQuestion' })];
    const run = (asking: string | null) => buildConversation(events, [], 'work', { asking }).items.filter((i) => i.kind === 'tools');
    expect(run(null)[0]).toMatchObject({ calls: 3 });
    expect(run('AskUserQuestion')[0]).toMatchObject({ calls: 2 });
  });

  test('an answered call followed by a reply in the same turn stays visible, and so does an earlier finished call of the same name', () => {
    const answered = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'AskUserQuestion' }), ev(30, 'reply', { text: 'thanks' })];
    const calls = (events: typeof answered) => buildConversation(events, [], 'work', { asking: 'AskUserQuestion' }).items.filter((i) => i.kind === 'tools');
    expect(calls(answered)[0]).toMatchObject({ calls: 1 });
    const bash = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' }), ev(30, 'reply', { text: 'ran it' }), ev(40, 'tool_call', { name: 'Bash' }), ev(50, 'reply', { text: 'next' })];
    expect(buildConversation(bash, [], 'work', { asking: 'Bash' }).items.filter((i) => i.kind === 'tools').reduce((n, i) => n + (i.kind === 'tools' ? i.calls : 0), 0)).toBe(2);
  });

  test('a call whose turn already ended is history, never the card\'s', () => {
    const events = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'AskUserQuestion' }), ev(30, 'turn_end')];
    const tools = buildConversation(events, [], 'work', { asking: 'AskUserQuestion' }).items.filter((i) => i.kind === 'tools');
    expect(tools[0]).toMatchObject({ calls: 1 });
  });
});

describe('the lead-in and the call a real claude writes only after the answer', () => {
  const early = (offset: number, at: number) => ({ t: new Date(1_700_000_000_000 + at * 1000).toISOString() });
  const events = [
    ev(10, 'prompt', { text: 'first question' }), ev(20, 'reply', { text: 'an earlier reply' }),
    ev(30, 'reply', { text: 'lead-in before the ask' }, early(30, 21)), ev(40, 'tool_call', { name: 'AskUserQuestion' }, early(40, 21)),
    ev(60, 'reply', { text: 'got it' }, early(60, 91)),
  ];

  const textAt = (id: string | null): string | null => (events.find((one) => one.id === id)?.data['text'] as string | undefined) ?? null;

  test('the lead-in sits once, after the earlier messages and before the answer and the closing reply', () => {
    const items = buildConversation(events, [], 'work', { asking: null }).items;
    const order = items.map((item) => (item.kind === 'message' ? textAt(item.eventId) : item.kind));
    expect(order).toEqual(['first question', 'an earlier reply', 'lead-in before the ask', 'tools', 'got it']);
    expect(order.indexOf('an earlier reply')).toBeLessThan(order.indexOf('lead-in before the ask'));
    expect(order.indexOf('lead-in before the ask')).toBeLessThan(order.indexOf('got it'));
    expect(order.indexOf('lead-in before the ask')).toBeLessThan(order.indexOf('tools'));
  });

  test('arriving in two passes (text and call first, then the answer) draws the same lines, never a second lead-in', () => {
    const first = buildConversation(events.slice(0, 4), [], 'work', { asking: 'AskUserQuestion' }).items;
    const all = buildConversation(events, [], 'work', { asking: null }).items;
    const lead = (items: typeof all) => items.filter((item) => item.kind === 'message' && textAt(item.eventId) === 'lead-in before the ask').length;
    expect([lead(first), lead(all)]).toEqual([1, 1]);
  });
});

describe('reviewLines', () => {
  const pane = (name: string): string => readFileSync(`../tests/fixtures/approvals/claude_341/${name}`, 'utf8');
  const review = (body: string, titles: string[]): ApprovalItem => item({
    body, tabs: titles.map((title) => ({ title, answered: true })), rows: [{ label: 'Submit answers', role: 'option' }, { label: 'Cancel', role: 'option' }],
  });
  const TITLES = ['Delete', 'Toppings', 'Fruit'];

  test.each(['2.1.339-submit-40.txt', '2.1.339-submit-46.txt'])('the real pane %s splits into one line per tab', (name) => {
    expect(reviewLines(review(pane(name), TITLES))).toEqual(['Delete: Yes', 'Toppings: Cream', 'Fruit: Apple']);
  });

  test('a prose line with two spaces after a colon above the question does not show', () => {
    const body = `  Note:   foo\n${pane('2.1.339-submit-46.txt')}`;
    expect(reviewLines(review(body, TITLES))).toEqual(['Delete: Yes', 'Toppings: Cream', 'Fruit: Apple']);
  });

  test('a wrapped answer is joined from its indented continuation line', () => {
    const body = '  Delete:    Yes\n  Toppings:  Cream, Nuts,\n             Honey\n  Fruit:     Apple\n\n  \u276f 1. Submit answers\n    2. Cancel';
    expect(reviewLines(review(body, TITLES))).toEqual(['Delete: Yes', 'Toppings: Cream, Nuts, Honey', 'Fruit: Apple']);
  });

  test('a missing or doubled tab keeps core\'s own text (nothing is guessed)', () => {
    expect(reviewLines(review('  Delete:    Yes\n  Toppings:  Cream', TITLES))).toEqual([]);
    expect(reviewLines(review('  Delete:  Yes\n  Delete:  No\n  Toppings:  Cream\n  Fruit:  Apple', TITLES))).toEqual([]);
    expect(reviewLines(item({ body: '  Delete:  Yes', rows: [{ label: 'Submit answers', role: 'option' }] }))).toEqual([]);
  });
});
