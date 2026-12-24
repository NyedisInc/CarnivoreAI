import { describe, expect, it } from 'vitest';
import { isReadLine, unreadFrom } from './mk2-thread-unread';

const msg = { system: false, event: false };

describe('unreadFrom', () => {
  it('counts the real messages from the boundary on and skips status lines and events', () => {
    const thread = [msg, { system: true }, msg, { event: true }, msg];
    expect(unreadFrom(thread, 2)).toBe(2);
    expect(unreadFrom(thread, 0)).toBe(3);
  });

  it('is zero with no boundary', () => {
    expect(unreadFrom([msg, msg], -1)).toBe(0);
  });
});

describe('isReadLine', () => {
  it('dims what lies before the first unread line only', () => {
    expect(isReadLine(1, 2)).toBe(true);
    expect(isReadLine(2, 2)).toBe(false);
    expect(isReadLine(0, -1)).toBe(false);
  });
});
