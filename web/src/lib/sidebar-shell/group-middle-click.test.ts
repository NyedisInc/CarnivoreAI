/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const ask = vi.hoisted(() => ({ answer: true, calls: [] as { title: string; message: string }[] }));
vi.mock('../confirm-ok/confirm-ok', async () => {
    const real = await vi.importActual<typeof import('../confirm-ok/confirm-ok')>('../confirm-ok/confirm-ok');
    return { ...real, confirmOk: async (o: { title: string; message: string }) => { ask.calls.push(o); return ask.answer; } };
});
const { toggleBandFold } = vi.hoisted(() => ({ toggleBandFold: vi.fn() }));
vi.mock('./heading-fold', () => ({ toggleBandFold, cascadeBandFold: vi.fn() }));
vi.mock('./cascade-hint', () => ({ watchCascadeHint: () => () => {}, CHEVRON_PATH: '' }));
vi.mock('./section-drag', () => ({
    focusHeading: () => {}, onSectionKeydown: () => {}, onSectionPointerDown: () => {}, sectionDragTookClick: () => false,
}));
vi.mock('../drawer/row-menu-sleep', async (orig) => ({ ...(await orig<typeof import('../drawer/row-menu-sleep')>()), releaseThisTab: () => {} }));

import * as GroupStore from '../drawer/group-store';
import { headingEvents } from './heading-events';

const api = { sleepSession: vi.fn(async () => ({ status: 'asleep' })) };
const ROWS = [
    { name: 'cloude_a', label: 'a', session_uuid: 'u-a', agent_family: 'claude' },
    { name: 'cloude_b', label: 'b', session_uuid: 'u-b', agent_family: 'claude' },
    { name: 'cloude_c', label: 'c', session_uuid: 'u-c', agent_family: 'claude', asleep: true },
    { name: 'cloude_other', label: 'other', session_uuid: 'u-o', agent_family: 'claude' },
];
const group = { group_uuid: 'g1', name: 'fantasy', position: 0, members: ['cloude_a', 'cloude_b', 'cloude_c'], member_session_uuids: ['u-a', 'u-b', 'u-c'], colour: null, gradient: null, animation: 'none', icon: null };

let row: HTMLElement;
let detach: (() => void) | void;
const settle = (): Promise<void> => new Promise((r) => setTimeout(r, 20));
const middle = (type: string): MouseEvent => { const e = new MouseEvent(type, { button: 1, bubbles: true, cancelable: true }); row.dispatchEvent(e); return e; };

beforeEach(() => {
    ask.answer = true; ask.calls = []; api.sleepSession.mockClear(); toggleBandFold.mockClear();
    document.body.innerHTML = '<div id="session-sidebar-live"></div><div class="session-sidebar-group__headerrow">'
        + '<button class="session-sidebar-group__header" data-group-toggle="g:g1"></button><button data-group-menu="g1"></button></div>';
    row = document.querySelector('.session-sidebar-group__headerrow')!;
    GroupStore.apply({ status: 'ok', groups: [group] });
    Object.assign(globalThis, { API: api, SessionSidebar: { rows: () => ROWS, forceRefresh: async () => {}, _fetchAndRender: async () => {} } });
    detach = headingEvents()(row);
});
afterEach(() => { if (typeof detach === 'function') detach(); GroupStore.reset(); });

describe('middle click on a group heading', () => {
    it('asks with the live count, then sleeps each awake member and skips the asleep one', async () => {
        const e = middle('auxclick');
        await settle();
        expect(e.defaultPrevented).toBe(true);
        expect(ask.calls).toHaveLength(1);
        expect(ask.calls[0]!.message).toBe('sleep 2 sessions in fantasy? you can wake them again from their rows.');
        expect(api.sleepSession.mock.calls.map((c) => (c as unknown[])[0])).toEqual(['u-a', 'u-b']);
        expect(toggleBandFold).not.toHaveBeenCalled();
    });
    it('a cancel sleeps nothing', async () => {
        ask.answer = false;
        middle('auxclick');
        await settle();
        expect(api.sleepSession).not.toHaveBeenCalled();
    });
    it('a group with nothing awake asks nothing', async () => {
        GroupStore.apply({ status: 'ok', groups: [{ ...group, members: ['cloude_c'], member_session_uuids: ['u-c'] }] });
        middle('auxclick');
        await settle();
        expect(ask.calls).toHaveLength(0);
        expect(api.sleepSession).not.toHaveBeenCalled();
    });
    it('the middle mousedown is claimed so the browser does not autoscroll', () => {
        expect(middle('mousedown').defaultPrevented).toBe(true);
    });
});
