import { afterEach, describe, expect, it, vi } from 'vitest';
import { followStuck, stuckSignature } from './stuck-follow';

type Rows = Array<Record<string, unknown>>;

function fakePush(rows: { current: Rows }) {
    const listeners = new Set<(names: string[]) => void>();
    (globalThis as Record<string, unknown>).ListingPush = {
        rows: () => rows.current,
        onChange: (fn: (names: string[]) => void) => { listeners.add(fn); return () => listeners.delete(fn); },
    };
    return { fire: () => listeners.forEach((fn) => fn(['list'])), count: () => listeners.size };
}

describe('followStuck', () => {
    afterEach(() => { delete (globalThis as Record<string, unknown>).ListingPush; });

    it('reads the row by either id shape and signs its stuck ids and expected count', () => {
        fakePush({ current: [{ session: { id: 'ses_1' }, stuck: [{ id: 'a' }, { id: 'b' }], stuck_expected: 2 }, { session_id: 'ses_2', stuck: null }] });
        expect(stuckSignature('ses_1')).toBe('a,b|2');
        expect(stuckSignature('ses_2')).toBe('|');
        expect(stuckSignature('ses_3')).toBe('');
    });

    it('fires only when the signature moves, and stops when asked', () => {
        const rows = { current: [{ session: { id: 'ses_1' }, stuck: [{ id: 'a' }], stuck_expected: 0 }] as Rows };
        const push = fakePush(rows);
        const changed = vi.fn();
        const stop = followStuck('ses_1', changed);
        push.fire();
        expect(changed).not.toHaveBeenCalled();
        rows.current = [{ session: { id: 'ses_1' }, stuck: [], stuck_expected: 1 }];
        push.fire();
        expect(changed).toHaveBeenCalledTimes(1);
        push.fire();
        expect(changed).toHaveBeenCalledTimes(1);
        stop();
        expect(push.count()).toBe(0);
    });

    it('is a no-op without a push to follow', () => {
        expect(() => followStuck('ses_1', vi.fn())()).not.toThrow();
    });
});
