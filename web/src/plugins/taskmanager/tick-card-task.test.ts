import { describe, expect, test } from 'vitest';
import { cardTaskEnded, holdAfter, NO_HOLD, type CardHold } from './tick-card-task';

const H: CardHold = { inStore: true, wasOpen: true };

describe('cardTaskEnded', () => {
  test('a task closed elsewhere ends a close question', () => {
    expect(cardTaskEnded({ state: 'done' }, H, 'tick')).toBe(true);
    expect(cardTaskEnded({ state: 'done' }, H, 'checks')).toBe(true);
  });
  test('a task deleted elsewhere ends every question, a vanished one only when the store held it', () => {
    expect(cardTaskEnded({ state: 'open', deleted: true }, H, 'delete')).toBe(true);
    expect(cardTaskEnded(null, H, 'tick')).toBe(true);
    expect(cardTaskEnded(null, NO_HOLD, 'tick')).toBe(false);
  });
  test('an open task keeps its question, and a closed task can still be deleted', () => {
    expect(cardTaskEnded({ state: 'open' }, H, 'tick')).toBe(false);
    expect(cardTaskEnded({ state: 'done' }, H, 'delete')).toBe(false);
  });
  test('a card for a task already done stays, and a fresh hold never inherits the last card', () => {
    const done = holdAfter(NO_HOLD, { state: 'done' });
    expect(cardTaskEnded({ state: 'done' }, done, 'tick')).toBe(false);
    const open = holdAfter(NO_HOLD, { state: 'open' });
    expect(cardTaskEnded({ state: 'done' }, open, 'tick')).toBe(true);
    expect(holdAfter(NO_HOLD, { state: 'done' }).wasOpen).toBe(false);
  });
  test('a done task deleted elsewhere still ends the card, flagged or vanished', () => {
    const done = holdAfter(NO_HOLD, { state: 'done' });
    expect(cardTaskEnded({ state: 'done', deleted: true }, done, 'tick')).toBe(true);
    expect(cardTaskEnded(null, done, 'tick')).toBe(true);
  });
});
