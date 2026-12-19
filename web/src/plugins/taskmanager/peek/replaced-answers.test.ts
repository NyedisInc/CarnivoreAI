import { describe, expect, test } from 'vitest';
import { replacedWords } from './replaced-answers';
import type { AskQuestion } from '../ask/ask-model';

const tr = (key: string): string => ({ 'cplug.taskmanager.ask.yes': 'yes', 'cplug.taskmanager.ask.no': 'no', 'cplug.taskmanager.ask.other': 'other', 'cplug.taskmanager.ask.extra_label': 'anything else' })[key] ?? key;
const FORM: AskQuestion[] = [
  { id: 'a', type: 'single', prompt: 'Which plan?', required: true, options: [{ id: 'x', label: 'plan x' }, { id: 'y', label: 'plan y' }] },
  { id: 'b', type: 'yes_no', prompt: 'Ship it?', required: false },
  { id: 'c', type: 'multi', prompt: 'Which parts?', required: false, options: [{ id: 'p', label: 'part p' }, { id: 'q', label: 'part q' }] },
  { id: 'd', type: 'long_text', prompt: 'Why?', required: false },
];

describe('replacedWords', () => {
  test('one line per answered question, in labels, with the anything else box last', () => {
    const words = replacedWords(FORM, { values: { a: { choice: 'y' }, b: { value: false }, c: { choices: ['p', 'q'] }, d: { text: ' because ' } }, extra: 'also' }, tr);
    expect(words).toBe('Which plan?: plan y\nShip it?: no\nWhich parts?: part p, part q\nWhy?: because\nanything else: also');
  });

  test('an untouched question and an empty draft read as nothing', () => {
    expect(replacedWords(FORM, { values: { a: {} }, extra: '' }, tr)).toBe('');
  });
});
