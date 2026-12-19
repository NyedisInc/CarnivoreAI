import { describe, expect, test } from 'vitest';
import { atBottom, followAfterScroll, holdLine, isOwnScroll, nearTop } from './scroll';

const at = (top: number, height = 1000, view = 400) => ({ height, top, view });

describe('followAfterScroll', () => {
  test('the echo of our own write never changes the answer (late text made the content taller after we scrolled to its end)', () => {
    expect(followAfterScroll(at(560, 3000), 0, true, true, false)).toBe(true);
    expect(followAfterScroll(at(560, 3000), 0, true, false, false)).toBe(false);
  });

  test('the owner at the very end follows', () => {
    expect(followAfterScroll(at(600), 590, false, false, false)).toBe(true);
  });

  test('a move up of any size away from the end stops following, even inside the slack', () => {
    expect(followAfterScroll(at(580), 600, false, true, true)).toBe(false);
  });

  test('a move down into the slack follows again', () => {
    expect(followAfterScroll(at(570), 500, false, false, true)).toBe(true);
  });

  test('far from the end with his hand on it does not follow', () => {
    expect(followAfterScroll(at(100), 90, false, true, true)).toBe(false);
  });

  test('an upward scroll no hand made (the browser clamped the view after a re-draw) never stops following', () => {
    expect(followAfterScroll(at(574, 1034), 600, false, true, false)).toBe(true);
    expect(followAfterScroll(at(100), 90, false, true, false)).toBe(true);
    expect(followAfterScroll(at(100), 90, false, false, false)).toBe(false);
  });
});

describe('holdLine', () => {
  test('moves the scroll by what the line moved', () => {
    expect(holdLine(630, 40, 240)).toBe(830);
    expect(holdLine(830, 40, 40)).toBe(830);
  });
});

test('isOwnScroll knows what we wrote, within a rounding pixel, and nothing when we wrote nothing', () => {
  expect(isOwnScroll(1000.4, 1000)).toBe(true);
  expect(isOwnScroll(1010, 1000)).toBe(false);
  expect(isOwnScroll(1000, null)).toBe(false);
});

test('atBottom and nearTop keep their slack', () => {
  expect(atBottom(at(560))).toBe(true);
  expect(atBottom(at(500))).toBe(false);
  expect(nearTop(at(80))).toBe(true);
  expect(nearTop(at(81))).toBe(false);
});
