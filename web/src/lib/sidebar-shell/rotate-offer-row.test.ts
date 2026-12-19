/** @vitest-environment jsdom */
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it } from 'vitest';
import { contextFromRow, triggerSpec, TRIGGER_ROTATE_CLASS } from '../item-menu/row-context';
import type { RowHost } from './row-host';
import { buildRowPlan, type SessionRowPlan } from './row-plan';
import SessionRow from './SessionRow.svelte';

function row(over: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        name: 'carnivore_c', label: 'c', created_by_cloude: true, status: 'idle', unread: false,
        agent_family: 'claude', session_id: 'ses_c', session_uuid: 'su-c', kind: 'agent',
        last_work_at: new Date(Date.now() - 60_000).toISOString(),
        host_key: 'local', host_label: 'this machine', host_state: 'up',
        ...over,
    };
}

const OFFERED = { rotate_offer: true, conversation_bytes: 612_000_000 };
const HOST = {
    actions: { offersMenu: () => true, specs: () => [] },
    menu: { contextFromRow, triggerSpec },
} as unknown as RowHost;

let target: HTMLElement | null = null;
let app: unknown = null;

afterEach(() => {
    if (app) unmount(app as never);
    target?.remove();
    app = null;
    target = null;
});

function draw(r: Record<string, unknown>, density: string): HTMLElement {
    const plan = buildRowPlan(r as never, density, 'p:1', null, HOST) as SessionRowPlan;
    target = document.body.appendChild(document.createElement('div'));
    app = mount(SessionRow, { target, props: { p: plan } as never });
    flushSync();
    return target.firstElementChild as HTMLElement;
}

const line = (el: HTMLElement) => el.querySelector('[data-flag="rotate"]');
const trigger = (el: HTMLElement) => el.querySelector<HTMLButtonElement>('[data-row-menu]');

describe('the rotate offer on a row', () => {
    for (const density of ['cozy', 'detailed']) {
        it(`an offered row says so quietly, in the muted tone, at ${density} without replacing the kebab`, () => {
            const el = draw(row(OFFERED), density);
            const found = line(el);
            expect(found?.textContent).toContain('612 mb');
            expect(found?.getAttribute('data-tone')).toBe('muted');
            expect(trigger(el)?.classList.contains(TRIGGER_ROTATE_CLASS)).toBe(false);
        });
    }

    it('in compact density, hides the inline text line and swaps the kebab to the red square rotate trigger (#3591)', () => {
        const g = globalThis as unknown as {
            SessionRowMenuIcons?: { svg(id: string, size?: number): string };
            KebabIcon?: { svg(size: number, stroke: number): string };
        };
        const prevIcons = g.SessionRowMenuIcons;
        const prevKebab = g.KebabIcon;
        g.SessionRowMenuIcons = { svg: (id) => `<svg data-glyph="${id}"></svg>` };
        g.KebabIcon = { svg: () => '<svg data-glyph="kebab"></svg>' };
        try {
            const el = draw(row(OFFERED), 'compact');
            expect(line(el)).toBeNull();
            const btn = trigger(el);
            expect(btn?.classList.contains(TRIGGER_ROTATE_CLASS)).toBe(true);
            expect(btn?.getAttribute('data-tooltip')).toContain('612 mb');
            expect(btn?.innerHTML).toContain('data-glyph="rotate"');
        } finally {
            g.SessionRowMenuIcons = prevIcons;
            g.KebabIcon = prevKebab;
        }
    });

    it('nothing is drawn for a row that is not offered or not measured', () => {
        for (const over of [{ rotate_offer: false, conversation_bytes: 10_000_000 }, { rotate_offer: true, conversation_bytes: null }, {}]) {
            const el = draw(row(over), 'compact');
            expect(line(el)).toBeNull();
            expect(trigger(el)?.classList.contains(TRIGGER_ROTATE_CLASS)).toBe(false);
            unmount(app as never);
            app = null;
            target?.remove();
            target = null;
        }
    });
});
