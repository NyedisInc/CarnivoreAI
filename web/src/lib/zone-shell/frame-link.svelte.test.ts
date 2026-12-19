/** @vitest-environment jsdom */
import { describe, expect, test } from 'vitest';
import { flushSync } from 'svelte';
import type { FrameHeader } from '../../opscenter/shell/frame-header.svelte';
import { linkZoneToFrame } from './frame-link.svelte';
import type { Zone } from './zone.svelte';

function header(): FrameHeader {
  const made = $state({ content: null, rowless: false, tools: null, status: null, groups: [], action: null, drawn: true, suppressed: false, takesBars: false, gridSlot: null });
  return made as unknown as FrameHeader;
}

describe('linkZoneToFrame', () => {
  test('the active tab\'s status mark (a widget\'s session name) reaches the frame\'s title row, and leaves with the tab', () => {
    const frame = header();
    const tab = header();
    const made = $state({ tabs: [{ key: 't1' }], toolbar: tab as FrameHeader | null, headerFor: () => tab });
    const zone = made as unknown as Zone;
    const mark = (() => {}) as never;
    const cleanup = $effect.root(() => linkZoneToFrame(zone, frame, (() => {}) as never));
    flushSync();
    expect(frame.status).toBeNull();
    tab.status = mark;
    flushSync();
    expect(frame.status).toBe(mark);
    made.toolbar = null;
    flushSync();
    expect(frame.status).toBeNull();
    cleanup();
  });
});
