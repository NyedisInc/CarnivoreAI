// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from 'vitest';
import { PRIMARY_SLOT } from '../../opscenter/engine/model';
import { phoneTabSource } from '../../opscenter/layouts/phone.svelte';
import { overlayClient } from '../../opscenter/phone/overlay-client.svelte';
import { activeMicTerminal } from './boot';

describe('activeMicTerminal', () => {
    const win = (typeof window !== 'undefined' ? window : globalThis) as unknown as Record<string, unknown>;
    const prevPrimary = win.TerminalController;

    afterEach(() => {
        vi.restoreAllMocks();
        overlayClient.slot = null;
        overlayClient.client = null;
        if (prevPrimary === undefined) delete win.TerminalController;
        else win.TerminalController = prevPrimary;
    });

    test('returns the primary TerminalController when tab 1 (PRIMARY_SLOT) is active', () => {
        const primary = { id: 'tab-1' };
        const tab2 = { id: 'tab-2' };
        win.TerminalController = primary;
        overlayClient.slot = 'terminal:ses_2';
        overlayClient.client = tab2;
        vi.spyOn(phoneTabSource, 'active').mockReturnValue(PRIMARY_SLOT);

        expect(activeMicTerminal()).toBe(primary);
    });

    test('returns overlayClient.client when a non-primary phone tab is focused', () => {
        class FakeTerminal {
            constructor(readonly id: string) {}
        }
        const primary = new FakeTerminal('tab-1');
        const tab2 = new FakeTerminal('tab-2');
        win.TerminalController = primary;
        overlayClient.slot = 'terminal:ses_2';
        overlayClient.client = tab2;
        vi.spyOn(phoneTabSource, 'active').mockReturnValue('terminal:ses_2');

        expect(activeMicTerminal()).toBe(tab2);
    });

    test('falls back to TerminalController when a chat face covers a non-primary tab (no overlay client)', () => {
        const primary = { id: 'tab-1' };
        win.TerminalController = primary;
        overlayClient.slot = null;
        overlayClient.client = null;
        vi.spyOn(phoneTabSource, 'active').mockReturnValue('terminal:ses_2');

        expect(activeMicTerminal()).toBe(primary);
    });
});
