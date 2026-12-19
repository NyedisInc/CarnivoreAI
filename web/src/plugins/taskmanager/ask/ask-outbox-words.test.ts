import { describe, expect, test } from 'vitest';
import { answerLines } from './ask-outbox-words';
import { payloadOf, type AskQuestion } from './ask-model';

const WORDS: Record<string, string> = {
  'cplug.taskmanager.ask.yes': 'yes', 'cplug.taskmanager.ask.no': 'no', 'cplug.taskmanager.ask.other': 'other',
  'cplug.taskmanager.ask.skipped': 'skipped', 'cplug.taskmanager.ask.dismissed': 'dismissed', 'cplug.taskmanager.ask.extra_label': 'anything else',
};
const t = (key: string, params?: Record<string, string | number>): string => (key === 'cplug.taskmanager.ask.note_line' ? `note: ${params?.['note']}` : WORDS[key] ?? key);

const FORM: AskQuestion[] = [
  { id: 'i54', type: 'yes_no', prompt: 'Close #54?', required: true },
  { id: 'i728', type: 'single', prompt: 'What about #728?', required: true, options: [{ id: 'fold', label: 'fold it' }, { id: 'link', label: 'cross-link' }] },
  { id: 'ord', type: 'rank', prompt: 'Order them', required: true, options: [{ id: 'x', label: 'X' }, { id: 'y', label: 'Y' }] },
];

describe('answerLines', () => {
  test('numbers each answer as its question and its labels, never ids or JSON', () => {
    const answers = { i54: { value: true }, i728: { choice: 'fold', note: 'one renderer' }, ord: { order: ['y', 'x'] }, _extra: { text: 'thanks' } };
    expect(answerLines(FORM, answers, t)).toBe('1. Close #54? yes\n2. What about #728? fold it; note: one renderer\n3. Order them Y > X\nanything else: thanks');
  });

  test('a question the form did not carry reads as its id, and a skip reads as skipped', () => {
    expect(answerLines(FORM, { gone: { text: 'hi' }, i54: { skipped: true } }, t)).toBe('1. Close #54? skipped\n2. gone hi');
  });

  test('the request body stays what payloadOf made it', () => {
    const body = payloadOf(FORM, { i54: { value: false } });
    expect(JSON.stringify(body)).toBe('{"i54":{"value":false}}');
  });
});
