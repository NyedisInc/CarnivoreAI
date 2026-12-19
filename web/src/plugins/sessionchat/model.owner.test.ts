import { describe, expect, test } from 'vitest';
import { buildConversation } from './model';
import { ev } from './fixtures/chat';

function untypedOf(data: Record<string, unknown>): boolean | null {
  const item = buildConversation([ev(10, 'prompt', data)], [], 'talk').items[0];
  return item && item.kind === 'message' ? item.untyped : null;
}

describe('which prompts may be read by their words', () => {
  test('a queued prompt the harness recorded is his: no text rule may hide or cut it', () => {
    expect(untypedOf({ origin: 'queued', origin_source: 'harness' })).toBe(false);
  });
  test('a human prompt the harness recorded is his', () => {
    expect(untypedOf({ origin: 'human', origin_source: 'harness' })).toBe(false);
  });
  test('a prompt with no recorded origin is still read by its fixed wrapper', () => {
    expect(untypedOf({})).toBe(true);
    expect(untypedOf({ origin: 'human', origin_source: 'text' })).toBe(true);
  });
});
