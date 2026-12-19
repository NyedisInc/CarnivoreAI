/** @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { stuckMarkHtml } from './stuck-label';
import { installStuckMarkClicks } from './stuck-mark-click';

function closesOnOutside(root: Element, on: EventTarget, capture: boolean): { closed: () => boolean; stop: () => void } {
    let closed = false;
    const hear = (event: Event): void => { if (!root.contains(event.target as Node | null)) closed = true; };
    on.addEventListener('pointerdown', hear, capture);
    return { closed: () => closed, stop: () => on.removeEventListener('pointerdown', hear, capture) };
}

describe('the mark inside a menu', () => {
    afterEach(() => { document.body.innerHTML = ''; });

    it.each([
        ['window, bubble', () => window, false],
        ['window, capture', () => window, true],
        ['document, bubble', () => document, false],
        ['document, capture', () => document, true],
    ] as const)('keeps the menu that holds the mark open and closes the popup that does not (%s)', (_name, host, capture) => {
        document.body.innerHTML = `<div id="menu">${stuckMarkHtml('looks stuck', 'ses_1')}</div><div id="other">x</div><button class="row">${stuckMarkHtml('looks stuck', 'ses_2')}</button>`;
        const menu = closesOnOutside(document.querySelector('#menu')!, host(), capture);
        const other = closesOnOutside(document.querySelector('#other')!, host(), capture);
        const rowPress = vi.fn();
        document.querySelector('.row')!.addEventListener('pointerdown', rowPress);
        const uninstall = installStuckMarkClicks();
        try {
            document.querySelector('#menu .stuck-mark')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(menu.closed()).toBe(false);
            expect(other.closed()).toBe(true);
            expect(rowPress).not.toHaveBeenCalled();
        } finally {
            uninstall();
            menu.stop();
            other.stop();
        }
    });

    it('still closes a menu that does not hold the mark when the mark is in a row', () => {
        document.body.innerHTML = `<div id="menu">m</div><button class="row">${stuckMarkHtml('looks stuck', 'ses_2')}</button>`;
        const menu = closesOnOutside(document.querySelector('#menu')!, window, false);
        const uninstall = installStuckMarkClicks();
        try {
            document.querySelector('.row .stuck-mark')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
            expect(menu.closed()).toBe(true);
        } finally {
            uninstall();
            menu.stop();
        }
    });
});
