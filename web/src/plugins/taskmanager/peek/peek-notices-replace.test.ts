import { describe, expect, test } from 'vitest';
import { clearPeekNotice, peekNoticeOf, replacePeekNotice } from './peek-notices.svelte';

describe('replacePeekNotice', () => {
  test('the newer sentence replaces the older one that quoted earlier words', () => {
    replacePeekNotice(9, 'refused. kept: earlier words');
    replacePeekNotice(9, 'refused. kept: newer words');
    expect(peekNoticeOf(9)).toBe('refused. kept: newer words');
    clearPeekNotice(9);
    expect(peekNoticeOf(9)).toBe('');
  });
});
