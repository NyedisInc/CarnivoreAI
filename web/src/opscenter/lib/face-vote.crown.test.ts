/** @vitest-environment jsdom */
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { coveredSessions } from '../api/covered-sessions.svelte';

const crown = { role: 'none' as 'none' | 'master' | 'watcher', released: [] as string[], claimed: [] as string[], hold: null as Promise<void> | null };
vi.mock('../api/size-master.svelte', () => ({
  sizeMasterRole: () => crown.role,
  releaseSizeMaster: async (id: string) => { crown.released.push(id); if (crown.hold) await crown.hold; crown.role = 'none'; },
  claimSizeMaster: async (id: string) => { crown.claimed.push(id); crown.role = 'master'; },
}));
vi.mock('../cells/terminal-group/tab-vote', () => ({ followTab: vi.fn(), rejoinTab: vi.fn() }));

import { coverCrown, withdrawPagePane } from './face-vote';
import { markTabClosed } from './closed-tabs';

describe('a crown owed by a CLOSED tab is forgotten, and one owed across a rebuild is kept (review 2026-12-12, item 7)', () => {
  test('the tab closed before its cell was torn down: a later cover of that session never claims a crown the closed tab owed', async () => {
    const first = coverCrown('ses_a', 'terminal:row:7');
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    markTabClosed('terminal:row:7');
    first.suspend();
    crown.role = 'none';
    const later = coverCrown('ses_a', 'terminal:row:9');
    later.restore();
    await settle();
    expect(crown.claimed).toEqual([]);
  });

  test('a rebuild (the tab still open) keeps the debt, even after an unrelated tab was closed', async () => {
    markTabClosed('terminal:row:3');
    const first = coverCrown('ses_a', 'terminal:row:7');
    await settle();
    first.suspend();
    crown.role = 'none';
    const rebuilt = coverCrown('ses_a', 'terminal:row:7');
    rebuilt.restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
  });

  test('a tab closed and opened again is a rebuild-capable tab again', async () => {
    markTabClosed('terminal:row:7');
    const first = coverCrown('ses_a', 'terminal:row:7');
    await settle();
    first.suspend();
    crown.role = 'none';
    coverCrown('ses_a', 'terminal:row:7').restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
  });
});

const settle = async (): Promise<void> => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };

beforeEach(() => {
  crown.role = 'master';
  crown.released = [];
  crown.claimed = [];
  crown.hold = null;
  coveredSessions.clear();
});

describe('the crown across faces', () => {
  test('chat then terminal gives the crown back and takes it again once the release answered', async () => {
    const cover = withdrawPagePane({}, 'ses_a');
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    cover.restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
    expect(coveredSessions.has('ses_a')).toBe(false);
  });

  test('a flip back to the chat before the late claim runs leaves the crown given back and the session covered', async () => {
    const first = withdrawPagePane({}, 'ses_a');
    await settle();
    first.restore();
    const second = withdrawPagePane({}, 'ses_a');
    await settle();
    expect(crown.claimed).toEqual([]);
    expect(coveredSessions.has('ses_a')).toBe(true);
    second.restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
    expect(coveredSessions.has('ses_a')).toBe(false);
  });

  test('a flip back while the release is still in flight neither claims nor forgets the crown it owes', async () => {
    let answer: () => void = () => {};
    crown.hold = new Promise<void>((resolve) => { answer = resolve; });
    const first = withdrawPagePane({}, 'ses_a');
    first.restore();
    const second = withdrawPagePane({}, 'ses_a');
    answer();
    await settle();
    expect(crown.claimed).toEqual([]);
    expect(coveredSessions.has('ses_a')).toBe(true);
    second.restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
  });

  test('a window that never held the crown never claims one', async () => {
    crown.role = 'none';
    const cover = withdrawPagePane({}, 'ses_a');
    cover.restore();
    await settle();
    expect(crown.released).toEqual([]);
    expect(crown.claimed).toEqual([]);
  });
});

describe('a cell rebuilt under the chat keeps the crown debt', () => {
  test('suspend (the cell torn down) then a new cover: the terminal returning takes the crown back', async () => {
    const first = coverCrown('ses_a');
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    first.suspend();
    expect(coveredSessions.has('ses_a')).toBe(false);
    const rebuilt = coverCrown('ses_a');
    await settle();
    expect(crown.released).toEqual(['ses_a']);
    rebuilt.restore();
    await settle();
    expect(crown.claimed).toEqual(['ses_a']);
  });

  test('the debt is dropped when another window holds the crown by then, and a plain abandon leaves none', async () => {
    const first = coverCrown('ses_a');
    await settle();
    first.suspend();
    crown.role = 'watcher';
    const rebuilt = coverCrown('ses_a');
    rebuilt.restore();
    await settle();
    expect(crown.claimed).toEqual([]);
    crown.role = 'master';
    const left = coverCrown('ses_b');
    await settle();
    left.abandon();
    crown.role = 'none';
    const again = coverCrown('ses_b');
    again.restore();
    await settle();
    expect(crown.claimed).toEqual([]);
  });
});
