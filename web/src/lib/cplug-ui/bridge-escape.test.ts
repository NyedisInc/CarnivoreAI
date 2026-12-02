/** @vitest-environment jsdom */
import { describe, expect, test, vi } from 'vitest';
import { createBridge, VERBS } from './bridge';

const NONCE = 'e'.repeat(32);

function rig() {
    const win = { postMessage: vi.fn() };
    const onEscape = vi.fn();
    const bridge = createBridge({ nonce: NONCE, frame: () => win, declared: { routes: [], tools: [] }, callRoute: async () => ({}), viewport: () => ({ w: 1, h: 1 }), onEscape });
    bridge.init();
    return { bridge, win, onEscape };
}

describe('ui.escape', () => {
    test('is one of the verbs and reaches onEscape once, with no reply', () => {
        const r = rig();
        expect(VERBS).toContain('ui.escape');
        r.win.postMessage.mockClear();
        r.bridge.handle({ source: r.win, data: { nonce: NONCE, verb: 'ui.escape', key: 'a', extra: 1 } });
        expect(r.onEscape).toHaveBeenCalledTimes(1);
        expect(r.win.postMessage).not.toHaveBeenCalled();
    });

    test('is dropped from another window or with a wrong nonce', () => {
        const r = rig();
        r.bridge.handle({ source: {}, data: { nonce: NONCE, verb: 'ui.escape' } });
        r.bridge.handle({ source: r.win, data: { nonce: 'x'.repeat(32), verb: 'ui.escape' } });
        expect(r.onEscape).not.toHaveBeenCalled();
    });
});
