import { describe, expect, test } from 'vitest';
import { Hand, HAND_MS } from './scroll';

describe('Hand', () => {
  test('every scroll event of one gesture is the owner\'s, not only the first', () => {
    const h = new Hand();
    h.touch(0);
    expect(h.scrolled(10)).toBe(true);
    expect(h.scrolled(200)).toBe(true);
    expect(h.scrolled(200 + HAND_MS - 1)).toBe(true);
  });

  test('a scroll long after the last input and event is no hand (a browser clamp)', () => {
    const h = new Hand();
    h.touch(0);
    h.drawn(16);
    expect(h.scrolled(16 + HAND_MS + 50)).toBe(false);
    expect(new Hand().scrolled(5)).toBe(false);
  });

  test('a frame that comes late does not cost him his scroll, and starts the time only once', () => {
    const h = new Hand();
    h.touch(0);
    expect(h.scrolled(HAND_MS + 600)).toBe(true);
    const late = new Hand();
    late.touch(0);
    late.drawn(1000);
    expect(late.scrolled(1000 + HAND_MS - 1)).toBe(true);
    late.drawn(3000);
    expect(late.scrolled(3000)).toBe(false);
  });

  test('the chat\'s own jump ends the gesture at once', () => {
    const h = new Hand();
    h.touch(0);
    h.clear();
    expect(h.scrolled(1)).toBe(false);
  });
});
