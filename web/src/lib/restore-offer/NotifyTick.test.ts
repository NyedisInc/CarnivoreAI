/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync } from 'svelte';

import { mountRestoreNotify } from './open';

afterEach(() => { document.body.innerHTML = ''; });

const host = () => {
    const slot = document.createElement('div');
    slot.id = 'restore-offer-notify';
    document.body.append(slot);
    return slot;
};

describe('mountRestoreNotify', () => {
    test('is ticked by default and reads the owner\'s choice', () => {
        const slot = host();
        const tick = mountRestoreNotify('restore-offer-notify')!;
        const input = slot.querySelector('input')!;
        expect(input.type).toBe('checkbox');
        expect(input.checked).toBe(true);
        expect(tick.checked()).toBe(true);
        input.click();
        flushSync();
        expect(tick.checked()).toBe(false);
    });

    test('a redraw can start it unticked, keeping the owner\'s choice', () => {
        const slot = host();
        const tick = mountRestoreNotify('restore-offer-notify', false)!;
        expect(slot.querySelector('input')!.checked).toBe(false);
        expect(tick.checked()).toBe(false);
    });

    test('says what it does in the catalog words', () => {
        const slot = host();
        mountRestoreNotify('restore-offer-notify');
        expect(slot.textContent).toContain('tell each session it was interrupted');
    });

    test('a missing container answers null and destroy removes the tick', () => {
        expect(mountRestoreNotify('no-such-container')).toBeNull();
        const slot = host();
        const tick = mountRestoreNotify('restore-offer-notify')!;
        tick.destroy();
        expect(slot.querySelector('input')).toBeNull();
    });
});
