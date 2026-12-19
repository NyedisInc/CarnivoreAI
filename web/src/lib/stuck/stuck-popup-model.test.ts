import { describe, expect, it } from 'vitest';
import { ApiError } from '../../opscenter/api/auth.svelte';
import type { SessionStuck, StuckItem } from '../../opscenter/api/types';
import type { StuckApi } from './stuck-api';
import { createStuckPopup, failureText, isRemoteSession, sinceText, type StuckPopupState } from './stuck-popup-model';

const ITEM: StuckItem = { id: 'k1', kind: 'long_shell', since: null, detail: 'make build', pids: [] };
const ANSWER: SessionStuck = { measured: true, items: [ITEM], expected: [] };

function harness(api: Partial<StuckApi>) {
    const seen: StuckPopupState[] = [];
    const full = { read: async () => ANSWER, mark: async () => ANSWER, undo: async () => ANSWER, ...api } as StuckApi;
    return { seen, popup: createStuckPopup('ses_1', full, (s) => seen.push(s)) };
}

describe('createStuckPopup', () => {
    it('starts loading, then holds exactly what the server answered', async () => {
        const { popup, seen } = harness({});
        expect(popup.state.loading).toBe(true);
        await popup.load();
        expect(popup.state).toMatchObject({ loading: false, busy: null, error: '', items: [ITEM], expected: [] });
        expect(seen[0]?.busy).toBe('');
    });

    it('one call at a time: a second click while one runs is not a second request', async () => {
        let calls = 0;
        let release: () => void = () => undefined;
        const { popup } = harness({ mark: () => { calls += 1; return new Promise((resolve) => { release = () => resolve({ measured: true, items: [], expected: [ITEM] }); }); } });
        const first = popup.markExpected(ITEM);
        await popup.markExpected(ITEM);
        release();
        await first;
        expect(calls).toBe(1);
        expect(popup.state.expected).toEqual([ITEM]);
    });

    it('a refused call keeps the lists, frees the buttons and says why', async () => {
        const { popup } = harness({ mark: async () => { throw new ApiError('The expected mark could not be saved.', 503); } });
        await popup.load();
        await popup.markExpected(ITEM);
        expect(popup.state.items).toEqual([ITEM]);
        expect(popup.state.busy).toBeNull();
        expect(popup.state.error).toBe('could not do that: The expected mark could not be saved.');
    });

    it('a later success clears the error', async () => {
        let fail = true;
        const { popup } = harness({ undo: async () => { if (fail) throw new Error('down'); return ANSWER; } });
        await popup.undo(ITEM);
        expect(popup.state.error).not.toBe('');
        fail = false;
        await popup.undo(ITEM);
        expect(popup.state.error).toBe('');
    });
});

describe('words', () => {
    it('failureText falls back to the catalog when the error has no message', () => {
        expect(failureText('weird')).toContain('could not read this session');
    });

    it('sinceText names how long ago, and says nothing without a start', () => {
        const now = Date.parse('2026-12-12T12:00:00Z');
        expect(sinceText('2026-12-12T09:00:00Z', now)).toBe('since 3h ago');
        expect(sinceText(null, now)).toBe('');
        expect(sinceText('not a date', now)).toBe('');
    });
});

describe('the item ended meanwhile, and the list moved while the popup was open', () => {
    it('a 404 on a mark reads the list again and says the item ended', async () => {
        const gone: SessionStuck = { measured: true, items: [], expected: [] };
        let reads = 0;
        const { popup } = harness({
            read: async () => { reads += 1; return reads === 1 ? ANSWER : gone; },
            mark: async () => { throw new ApiError('That item is not stuck now.', 404); },
        });
        await popup.load();
        await popup.markExpected(ITEM);
        expect(reads).toBe(2);
        expect(popup.state.items).toEqual([]);
        expect(popup.state.error).toBe('that one has ended, so the list was read again');
    });

    it('another failure leaves the lists and does not re-read', async () => {
        let reads = 0;
        const { popup } = harness({ read: async () => { reads += 1; return ANSWER; }, mark: async () => { throw new ApiError('boom', 503); } });
        await popup.load();
        await popup.markExpected(ITEM);
        expect(reads).toBe(1);
        expect(popup.state.items).toEqual([ITEM]);
    });

    it('refresh swaps the lists silently, keeps an error already shown and never runs over a call in flight', async () => {
        const moved: SessionStuck = { measured: true, items: [], expected: [ITEM] };
        let answer = ANSWER;
        const { popup, seen } = harness({ read: async () => answer });
        await popup.load();
        const before = seen.length;
        answer = moved;
        await popup.refresh();
        expect(popup.state.expected).toEqual([ITEM]);
        expect(seen.slice(before).every((s) => s.busy === null)).toBe(true);
    });
});

describe('a read that answers after a later mark or undo', () => {
    function slowRead(): { read: () => Promise<SessionStuck>; release: (answer: SessionStuck) => void } {
        let release: (answer: SessionStuck) => void = () => undefined;
        return { read: () => new Promise((resolve) => { release = resolve; }), release: (answer) => release(answer) };
    }
    const MARKED: SessionStuck = { measured: true, items: [], expected: [ITEM] };

    it('never repaints the old state over the answer of a mark made after it started', async () => {
        const slow = slowRead();
        const { popup } = harness({ read: slow.read, mark: async () => MARKED });
        const refresh = popup.refresh();
        await popup.markExpected(ITEM);
        expect(popup.state.expected).toEqual([ITEM]);
        slow.release(ANSWER);
        await refresh;
        expect(popup.state).toMatchObject({ items: [], expected: [ITEM] });
    });

    it('never repaints the old state over the answer of an undo made after it started', async () => {
        const slow = slowRead();
        const { popup } = harness({ read: slow.read, undo: async () => ANSWER });
        const refresh = popup.refresh();
        await popup.undo(ITEM);
        slow.release(MARKED);
        await refresh;
        expect(popup.state).toMatchObject({ items: [ITEM], expected: [] });
    });

    it('still takes a read that nothing overtook', async () => {
        const { popup } = harness({ read: async () => MARKED });
        await popup.refresh();
        expect(popup.state.expected).toEqual([ITEM]);
    });
});

describe('a paired computer\'s session', () => {
    it('is told apart by its route id, and its popup is read only', async () => {
        expect(isRemoteSession('remote:peer-a:ses_1')).toBe(true);
        expect(isRemoteSession('ses_1')).toBe(false);
        const calls: string[] = [];
        const api = { read: async () => ANSWER, mark: async () => { calls.push('mark'); return ANSWER; }, undo: async () => { calls.push('undo'); return ANSWER; } } as StuckApi;
        const popup = createStuckPopup('remote:peer-a:ses_1', api, () => undefined);
        expect(popup.readOnly).toBe(true);
        await popup.load();
        await popup.markExpected(ITEM);
        await popup.undo(ITEM);
        expect(calls).toEqual([]);
        expect(createStuckPopup('ses_1', api, () => undefined).readOnly).toBe(false);
    });

    it('a read that was out when a mark failed is read again, so the change it carried is not lost', async () => {
        const other: StuckItem = { ...ITEM, id: 'k2' };
        let release: (answer: SessionStuck) => void = () => undefined;
        let reads = 0;
        const { popup } = harness({
            read: () => { reads += 1; return reads === 2 ? new Promise((resolve) => { release = resolve; }) : Promise.resolve(reads === 1 ? ANSWER : { measured: true, items: [ITEM, other], expected: [] }); },
            mark: async () => { throw new ApiError('no', 503); },
        });
        await popup.load();
        const pending = popup.refresh();
        await popup.markExpected(ITEM); // fails
        release({ measured: true, items: [ITEM, other], expected: [] });
        await pending;
        expect(popup.state.items).toEqual([ITEM, other]);
    });

    it('a refresh dropped because a call was running is read again once that call fails', async () => {
        const other: StuckItem = { ...ITEM, id: 'k2' };
        let fail: (error: unknown) => void = () => undefined;
        let live: SessionStuck = ANSWER;
        const { popup } = harness({ read: async () => live, mark: () => new Promise((_resolve, reject) => { fail = reject; }) });
        await popup.load();
        const marking = popup.markExpected(ITEM);
        live = { measured: true, items: [ITEM, other], expected: [] };
        await popup.refresh();
        fail(new ApiError('no', 503));
        await marking;
        expect(popup.state.items).toEqual([ITEM, other]);
    });

    it('an older refresh that answers after a newer one is ignored', async () => {
        const other: StuckItem = { ...ITEM, id: 'k2' };
        const releases: Array<(answer: SessionStuck) => void> = [];
        let reads = 0;
        const { popup } = harness({ read: () => { reads += 1; return reads === 1 ? Promise.resolve(ANSWER) : new Promise((resolve) => { releases.push(resolve); }); } });
        await popup.load();
        const older = popup.refresh();
        const newer = popup.refresh();
        releases[1]?.({ measured: true, items: [ITEM, other], expected: [] });
        await newer;
        releases[0]?.(ANSWER);
        await older;
        expect(popup.state.items).toEqual([ITEM, other]);
    });
});
