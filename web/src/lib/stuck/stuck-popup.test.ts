/** @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { tick } from 'svelte';
import { ApiError } from '../../opscenter/api/auth.svelte';
import type { SessionStuck, StuckItem } from '../../opscenter/api/types';
import type { StuckApi } from './stuck-api';
import { stuckMarkHtml } from './stuck-label';
import { installStuckMarkClicks, onStuckMarkClick } from './stuck-mark-click';
import { openStuckPopup } from './stuck-popup';

const flush = async (): Promise<void> => {
    for (let n = 0; n < 4; n += 1) await tick(), await new Promise((resolve) => setTimeout(resolve, 0));
};

const SHELL: StuckItem = { id: 'k1', kind: 'long_shell', since: '2026-12-12T09:00:00Z', detail: 'make build', pids: [7] };
const FREEZE: StuckItem = { id: 'k2', kind: 'frozen_pane', since: null, detail: 'busy, but the screen has not changed', pids: [] };

function fakeApi(items: StuckItem[], expected: StuckItem[] = []): StuckApi & { calls: string[] } {
    const state = { items: [...items], expected: [...expected] };
    const answer = (): SessionStuck => ({ measured: true, items: [...state.items], expected: [...state.expected] });
    const calls: string[] = [];
    return {
        calls,
        read: async (id) => { calls.push(`read ${id}`); return answer(); },
        mark: async (id, item) => {
            calls.push(`mark ${id} ${item}`);
            const hit = state.items.find((i) => i.id === item);
            if (!hit) throw new Error('That item is not stuck now.');
            state.items = state.items.filter((i) => i !== hit);
            state.expected.push(hit);
            return answer();
        },
        undo: async (id, item) => {
            calls.push(`undo ${id} ${item}`);
            const hit = state.expected.find((i) => i.id === item);
            if (hit) { state.expected = state.expected.filter((i) => i !== hit); state.items.push(hit); }
            return answer();
        },
    };
}

const q = <T extends Element>(selector: string): T | null => document.querySelector<T>(selector);

describe('the stuck popup', () => {
    afterEach(() => { document.body.innerHTML = ''; });

    it('lists each item with an always visible "this is expected" button and marks it in one click, no confirmation', async () => {
        const api = fakeApi([SHELL, FREEZE]);
        openStuckPopup({ sessionId: 'ses_1', api });
        await flush();
        expect(q('[data-stuck-popup]')!.getAttribute('aria-label')).toBe('looks stuck');
        expect(document.querySelectorAll('[data-stuck-expected]')).toHaveLength(2);
        expect(q('[data-stuck-item="k1"]')!.textContent).toContain('make build');
        expect(q('[data-stuck-item="k1"]')!.textContent).toContain('quiet shell');
        q<HTMLButtonElement>('[data-stuck-item="k1"] [data-stuck-expected]')!.click();
        await flush();
        expect(api.calls).toEqual(['read ses_1', 'mark ses_1 k1']);
        expect(q('[data-stuck-item="k1"]')).toBeNull();
        expect(q('[data-stuck-marked="k1"] [data-stuck-undo]')).not.toBeNull();
        expect(document.querySelector('.modal-overlay')).toBeNull();
    });

    it('undo brings the item back in one click', async () => {
        const api = fakeApi([], [SHELL]);
        openStuckPopup({ sessionId: 'ses_1', api });
        await flush();
        expect(q('[data-stuck-item]')).toBeNull();
        q<HTMLButtonElement>('[data-stuck-undo]')!.click();
        await flush();
        expect(api.calls).toEqual(['read ses_1', 'undo ses_1 k1']);
        expect(q('[data-stuck-item="k1"]')).not.toBeNull();
        expect(q('[data-stuck-marked]')).toBeNull();
    });

    it('a refused call shows its error inside the popup and leaves the lists', async () => {
        const api = fakeApi([SHELL]);
        api.mark = async () => { throw new Error('The expected mark could not be saved.'); };
        openStuckPopup({ sessionId: 'ses_1', api });
        await flush();
        q<HTMLButtonElement>('[data-stuck-expected]')!.click();
        await flush();
        expect(q('[data-stuck-popup-error]')!.textContent).toBe('could not do that: The expected mark could not be saved.');
        expect(q('[data-stuck-item="k1"]')).not.toBeNull();
    });

    it('moves focus in, closes on Escape and gives focus back to what held it', async () => {
        const opener = document.createElement('button');
        document.body.appendChild(opener);
        opener.focus();
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([SHELL]) });
        await flush();
        const popup = q<HTMLElement>('[data-stuck-popup]')!;
        expect(popup.contains(document.activeElement)).toBe(true);
        expect(document.activeElement).toBe(q('[data-stuck-expected]'));
        popup.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        await flush();
        expect(q('[data-stuck-popup]')).toBeNull();
        expect(document.activeElement).toBe(opener);
    });

    it('keeps focus inside after the clicked button disappears', async () => {
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([SHELL, FREEZE]) });
        await flush();
        q<HTMLButtonElement>('[data-stuck-item="k1"] [data-stuck-expected]')!.click();
        await flush();
        expect(q<HTMLElement>('[data-stuck-popup]')!.contains(document.activeElement)).toBe(true);
    });

    it('after a mark, focus lands on THAT item\'s undo button, so a second Enter undoes it and never marks the next one', async () => {
        const api = fakeApi([SHELL, FREEZE]);
        openStuckPopup({ sessionId: 'ses_1', api });
        await flush();
        q<HTMLButtonElement>('[data-stuck-item="k1"] [data-stuck-expected]')!.click();
        await flush();
        expect(document.activeElement).toBe(q('[data-stuck-marked="k1"] [data-stuck-undo]'));
        (document.activeElement as HTMLElement).click();
        await flush();
        expect(api.calls).toEqual(['read ses_1', 'mark ses_1 k1', 'undo ses_1 k1']);
        expect(q('[data-stuck-marked]')).toBeNull();
    });

    it('re-reads when the item ended before the click, and says so', async () => {
        const api = fakeApi([SHELL, FREEZE]);
        let reads = 0;
        api.read = async () => { reads += 1; return reads === 1 ? { measured: true, items: [SHELL, FREEZE], expected: [] } : { measured: true, items: [], expected: [FREEZE] }; };
        api.mark = async () => { throw new ApiError('That item is not stuck now.', 404); };
        openStuckPopup({ sessionId: 'ses_1', api });
        await flush();
        q<HTMLButtonElement>('[data-stuck-item="k1"] [data-stuck-expected]')!.click();
        await flush();
        expect(reads).toBe(2);
        expect(q('[data-stuck-popup-error]')!.textContent).toBe('that one has ended, so the list was read again');
        expect(q('[data-stuck-item="k1"]')).toBeNull();
        expect(q('[data-stuck-marked="k2"]')).not.toBeNull();
    });

    it('follows the listing while open: a change to this row\'s stuck list reads it again', async () => {
        const rows = { current: [{ session: { id: 'ses_1' }, stuck: [{ id: 'k1' }], stuck_expected: 0 }] as Array<Record<string, unknown>> };
        const listeners = new Set<(names: string[]) => void>();
        (globalThis as Record<string, unknown>).ListingPush = {
            rows: () => rows.current,
            onChange: (fn: (names: string[]) => void) => { listeners.add(fn); return () => listeners.delete(fn); },
        };
        try {
            const api = fakeApi([SHELL]);
            const close = openStuckPopup({ sessionId: 'ses_1', api });
            await flush();
            expect(q('[data-stuck-item="k1"]')).not.toBeNull();
            const gone = fakeApi([FREEZE]);
            api.read = gone.read;
            rows.current = [{ session: { id: 'ses_1' }, stuck: [{ id: 'k2' }], stuck_expected: 0 }];
            listeners.forEach((fn) => fn(['list']));
            await flush();
            expect(q('[data-stuck-item="k1"]')).toBeNull();
            expect(q('[data-stuck-item="k2"]')).not.toBeNull();
            close();
            expect(listeners.size).toBe(0);
        } finally {
            delete (globalThis as Record<string, unknown>).ListingPush;
        }
    });

    it('promises "started again stays quiet" only while a command is shown', async () => {
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([SHELL]) });
        await flush();
        expect(q('.stuck-pop__hint')!.textContent).toContain('started again stays quiet');
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([FREEZE]) });
        await flush();
        expect(q('.stuck-pop__hint')!.textContent).not.toContain('started again');
    });

    it('lists a marked command that is not running now, with undo', async () => {
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([], [{ ...SHELL, pids: [] }]) });
        await flush();
        expect(q('[data-stuck-marked="k1"] [data-stuck-undo]')).not.toBeNull();
    });

    it('opening a second popup replaces the first', async () => {
        openStuckPopup({ sessionId: 'ses_1', api: fakeApi([SHELL]) });
        await flush();
        openStuckPopup({ sessionId: 'ses_2', api: fakeApi([FREEZE]) });
        await flush();
        expect(document.querySelectorAll('[data-stuck-popup]')).toHaveLength(1);
        expect(q('[data-stuck-item="k2"]')).not.toBeNull();
    });
});

describe('a click on the amber mark', () => {
    afterEach(() => { document.body.innerHTML = ''; });

    it('opens the popup for its session and never reaches the row under it', async () => {
        document.body.innerHTML = `<button class="row">${stuckMarkHtml('looks stuck', 'ses_9')}</button>`;
        const rowClick = vi.fn();
        document.querySelector('.row')!.addEventListener('click', rowClick);
        document.addEventListener('click', onStuckMarkClick, true);
        try {
            const clicked = new MouseEvent('click', { bubbles: true, cancelable: true });
            document.querySelector('.stuck-mark')!.dispatchEvent(clicked);
            await flush();
            expect(rowClick).not.toHaveBeenCalled();
            expect(clicked.defaultPrevented).toBe(true);
            expect(q('[data-stuck-popup]')).not.toBeNull();
        } finally {
            document.removeEventListener('click', onStuckMarkClick, true);
        }
    });

    it('closes a popup that closes on a press outside it: the mark\'s own press is announced to the window', () => {
        document.body.innerHTML = `<div class="other-popup"></div><button class="row">${stuckMarkHtml('looks stuck', 'ses_9')}</button>`;
        const pressed: Array<Element | null> = [];
        const hear = (event: Event): void => { pressed.push(event.target as Element); };
        window.addEventListener('pointerdown', hear, false);
        const rowPress = vi.fn();
        document.querySelector('.row')!.addEventListener('pointerdown', rowPress);
        const uninstall = installStuckMarkClicks();
        try {
            document.querySelector('.stuck-mark')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(pressed).toHaveLength(1);
            expect(document.querySelector('.other-popup')!.contains(pressed[0] ?? null)).toBe(false);
            expect(pressed[0]).toBe(document.querySelector('.stuck-mark'));
            expect(rowPress).not.toHaveBeenCalled();
        } finally {
            uninstall();
            window.removeEventListener('pointerdown', hear, false);
        }
    });

    it('does nothing for a mark that names no session, and leaves a click elsewhere alone', () => {
        document.body.innerHTML = `<button class="row">${stuckMarkHtml('looks stuck')}</button><span class="other">x</span>`;
        const rowClick = vi.fn();
        document.querySelector('.row')!.addEventListener('click', rowClick);
        document.addEventListener('click', onStuckMarkClick, true);
        try {
            document.querySelector('.stuck-mark')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
            document.querySelector('.other')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
            expect(rowClick).toHaveBeenCalledTimes(1);
            expect(q('[data-stuck-popup]')).toBeNull();
        } finally {
            document.removeEventListener('click', onStuckMarkClick, true);
        }
    });

    it('keeps the whole gesture off the row: a press on the mark never reaches the row that would capture the pointer', () => {
        document.body.innerHTML = `<button class="row">${stuckMarkHtml('looks stuck', 'ses_9')}<span class="other">x</span></button><span class="bare">${stuckMarkHtml('looks stuck')}</span>`;
        const rowPress = vi.fn();
        document.querySelector('.row')!.addEventListener('pointerdown', rowPress);
        const uninstall = installStuckMarkClicks();
        try {
            document.querySelector('.row .stuck-mark')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(rowPress).not.toHaveBeenCalled();
            document.querySelector('.other')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(rowPress).toHaveBeenCalledTimes(1);
            const bareRow = vi.fn();
            document.querySelector('.bare')!.addEventListener('pointerdown', bareRow);
            document.querySelector('.bare .stuck-mark')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(bareRow).toHaveBeenCalledTimes(1);
        } finally {
            uninstall();
        }
    });
});

describe('the popup of a paired computer\'s session', () => {
    afterEach(() => { document.body.innerHTML = ''; });

    it('lists what is stuck and what is marked, with no button that would answer 409', async () => {
        const api = fakeApi([SHELL], [FREEZE]);
        openStuckPopup({ sessionId: 'remote:peer-a:ses_1', api });
        await flush();
        expect(q('[data-stuck-item="k1"]')!.textContent).toContain('make build');
        expect(q('[data-stuck-marked="k2"]')).not.toBeNull();
        expect(document.querySelectorAll('[data-stuck-expected]')).toHaveLength(0);
        expect(document.querySelectorAll('[data-stuck-undo]')).toHaveLength(0);
        expect(q('[data-stuck-popup-readonly]')).not.toBeNull();
        expect(api.calls).toEqual(['read remote:peer-a:ses_1']);
    });
});

