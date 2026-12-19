import { describe, expect, test } from 'vitest';
import { KNOWN_STATES, actionLabelKey, deliveryMark, isAsking, reasonWords, rowActions } from './delivery';
import { draftRefusal } from './composer';
import { row } from './fixtures/chat';
import type { RowState } from './types';

const SERVER_STATES: RowState[] = ['queued', 'sending', 'submitted', 'held_by_claude', 'delivered', 'read', 'answered', 'returned_to_box', 'uncertain', 'failed', 'superseded'];

describe('marks', () => {
  test('the screen knows a mark for exactly the states the server has', () => {
    expect([...KNOWN_STATES].sort()).toEqual([...SERVER_STATES].sort());
  });

  test.each([
    ['queued', 'clock', 'plain'], ['sending', 'clock', 'plain'], ['submitted', 'tick', 'plain'], ['held_by_claude', 'tick', 'plain'],
    ['delivered', 'ticks', 'plain'], ['read', 'ticks', 'ok'], ['answered', 'ticks', 'ok'], ['returned_to_box', 'warn', 'bad'],
    ['uncertain', 'warn', 'bad'], ['failed', 'warn', 'bad'],
  ] as const)('%s is a %s in the %s tone', (state, glyph, tone) => {
    expect(deliveryMark({ state })).toMatchObject({ glyph, tone });
  });

  test('a queued message that asks the owner wears the warning in the failure token, a plain wait stays a quiet clock', () => {
    expect(deliveryMark({ state: 'queued', reason: 'waiting_for_your_ok' })).toMatchObject({ glyph: 'warn', tone: 'bad', showsReason: false });
    expect(deliveryMark({ state: 'queued', reason: 'input_box_busy' })).toMatchObject({ glyph: 'clock', tone: 'plain', showsReason: true });
    expect(isAsking({ state: 'sending', reason: 'waiting_for_your_ok' })).toBe(false);
  });

  test('a state this build does not know is a quiet clock, never a crash', () => {
    expect(deliveryMark({ state: 'brand_new' as RowState })).toMatchObject({ glyph: 'clock', tone: 'plain' });
  });
});

describe('actions follow the server', () => {
  test.each([
    ['queued', null, null, []],
    ['queued', null, 'input_box_busy', ['drop']],
    ['queued', null, 'waiting_on_terminal_input', ['leave-it', 'drop']],
    ['queued', null, 'waiting_for_your_ok', ['send-now', 'drop']],
    ['queued', null, 'behind_waiting_message', ['drop']],
    ['sending', null, null, []],
    ['submitted', null, null, ['leave-it']],
    ['held_by_claude', null, null, ['leave-it']],
    ['delivered', null, null, []],
    ['read', null, null, []],
    ['answered', null, null, []],
    ['returned_to_box', null, 'pane_dialog_open', []],
    ['uncertain', 'send_it', 'delivery_uncertain', ['send-it', 'leave-it', 'send-again']],
    ['uncertain', null, 'delivery_uncertain', ['leave-it', 'send-again']],
    ['uncertain', null, 'left_alone', ['send-again']],
    ['failed', null, 'session_deleted', ['send-again']],
  ] as const)('%s (offer %s, reason %s) offers %j', (state, offer, reason, expected) => {
    expect(rowActions({ state, offer, reason })).toEqual(expected);
  });

  test('every action has words', () => {
    expect(['send-it', 'leave-it', 'send-again'].map((a) => actionLabelKey(a as 'send-it'))).toEqual([
      'cplug.sessionchat.action.send_it', 'cplug.sessionchat.action.leave_it', 'cplug.sessionchat.action.send_again']);
  });
});

describe('reasons', () => {
  const catalog: Record<string, string> = { 'session_chat.reason.pane_dialog_open': 'a dialog is open in the terminal', 'api.error.codex_read_only': 'codex is read only' };
  const translate = (key: string): string => catalog[key] ?? key;

  test('a plain code, an adapter qualified one and a refusal code all read as sentences; an unknown one reads as nothing', () => {
    expect(reasonWords('pane_dialog_open', translate)).toBe('a dialog is open in the terminal');
    expect(reasonWords('tmux.pane_dialog_open', translate)).toBe('a dialog is open in the terminal');
    expect(reasonWords('codex_read_only', translate)).toBe('codex is read only');
    expect(reasonWords('nothing_like_it', translate)).toBeNull();
    expect(reasonWords(null, translate)).toBeNull();
  });

  test('a row carries its own text in the fixture', () => {
    expect(row('x', 'queued').body).toBe('message x');
  });
});

describe('the message box', () => {
  test.each([['/compact', 'command'], ['  !ls', 'command'], ['#note', 'command'], ['', 'empty'], ['   ', 'empty'], ['fix the /orders bug', null], ['use @src/a.py', null]] as const)('%j is %s', (text, expected) => {
    expect(draftRefusal(text)).toBe(expected);
  });
});
