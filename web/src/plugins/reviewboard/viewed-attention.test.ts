// @vitest-environment jsdom
import { afterEach, describe, expect, test } from 'vitest';
import { attentive, DRAFT_REVISION, followAttention, shouldMarkViewed } from './viewed-attention.svelte';

function setPage(visible: boolean, focused: boolean): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (visible ? 'visible' : 'hidden') });
  document.hasFocus = () => focused;
}

describe('viewed attention', () => {
  let stop: (() => void) | null = null;
  afterEach(() => { stop?.(); stop = null; });

  test('only a visible and focused page marks, and it marks again when seen', () => {
    setPage(false, false);
    stop = followAttention();
    expect(attentive.on).toBe(false);
    expect(shouldMarkViewed('r2')).toBe(false);
    setPage(true, false);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(shouldMarkViewed('r2')).toBe(false);
    setPage(true, true);
    window.dispatchEvent(new Event('focus'));
    expect(shouldMarkViewed('r2')).toBe(true);
  });

  test('a draft revision is never marked', () => {
    setPage(true, true);
    stop = followAttention();
    expect(shouldMarkViewed(DRAFT_REVISION)).toBe(false);
  });
});
