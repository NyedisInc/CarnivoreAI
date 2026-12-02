/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import PermissionSheet from './PermissionSheet.svelte';
import PluginPane from './PluginPane.svelte';
import { toCplugItem, type CplugRow } from './cplugs-adapter';
import { createI18n } from '../../../../client/js/i18n/runtime.js';
import type { Translate } from '../sessions/types';

const en = createI18n({ locale: 'en' }) as { t: Translate };
const t: Translate = (key, params) => en.t(key, params);
const CSS = readFileSync(resolve(__dirname, 'permission-rows.css'), 'utf8');
const PANE_CSS = readFileSync(resolve(__dirname, 'plugin-pane.css'), 'utf8');

const ROWS = [
    { name: 'taskmanager.hooks', label: 'add its own rules to the task manager guide, hold back an agent\'s move to review with a reason', risk: 'high', reason: 'the handoffs guide section and the queued review rule', granted: false },
    { name: 'events:run.state', label: 'emit or subscribe to the run.state plugin event', risk: 'medium', reason: 'follows the run terminal it started', granted: true },
] as const;
const SLOTS = [{ slot: 'taskmanager.guide', count: 1, risk: 'medium', reason: 'the handoffs rules', granted: true, needs_tick: false }] as const;

let mounted: Record<string, unknown> | null = null;
afterEach(() => {
    if (mounted) unmount(mounted);
    mounted = null;
    document.body.innerHTML = '';
});

function sheet(): HTMLElement {
    const target = document.createElement('div');
    document.body.append(target);
    mounted = mount(PermissionSheet, {
        target,
        props: { rows: ROWS, uiSlots: SLOTS, missing: ['taskmanager.hooks'], waiting: true, warnings: [], onGrant: () => undefined, t },
    });
    flushSync();
    return target;
}

describe('a permission row is a grid of separate blocks', () => {
    test('the title, the code id and the reason are three blocks, the title not a bare text node', () => {
        const row = sheet().querySelector<HTMLElement>('[data-perm-row="taskmanager.hooks"]')!;
        const title = row.querySelector<HTMLElement>('.plp-perm__title')!;
        expect(title.textContent).toContain('add its own rules');
        expect(row.querySelector('.plp-perm__id')?.textContent).toBe('taskmanager.hooks');
        expect(row.querySelector('[data-perm-reason]')?.classList.contains('plp-perm__reason')).toBe(true);
        expect(title.querySelector('.plp-perm__id, .plp-perm__reason')).toBeNull();
    });

    test('the tick is the row\'s first block, in the title\'s line, and the tags share one wrapper', () => {
        const row = sheet().querySelector<HTMLElement>('[data-perm-row="taskmanager.hooks"]')!;
        const kids = Array.from(row.children).map((el) => el.className.split(' ')[0]);
        expect(kids).toEqual(['plp-perm__tick', 'plp-perm__title', 'plp-perm__tags', 'plp-perm__id', 'plp-perm__reason']);
        expect(row.querySelector('.plp-perm__tick [data-perm-tick]')).not.toBeNull();
        const tags = row.querySelectorAll('.plp-perm__tags .oc-tag');
        expect(Array.from(tags).map((el) => el.textContent?.trim())).toEqual(['high', 'not granted']);
    });

    test('the ui slot row is the same row shape', () => {
        const row = sheet().querySelector<HTMLElement>('[data-perm-slot-row="taskmanager.guide"]')!;
        expect(Array.from(row.children).map((el) => el.className.split(' ')[0])).toEqual(['plp-perm__title', 'plp-perm__tags', 'plp-perm__id', 'plp-perm__reason']);
    });

    test('a missing row carries no loose left rule, only its state hook and its NOT GRANTED tag', () => {
        expect(sheet().querySelector('[data-perm-row="taskmanager.hooks"]')?.classList.contains('plp-row--missing')).toBe(false);
        expect(sheet().querySelector('[data-perm-row="taskmanager.hooks"]')?.hasAttribute('data-perm-missing')).toBe(true);
    });

    test('the stylesheet is a grid that drops the tags under the title when the pane is narrow', () => {
        expect(CSS).toMatch(/\.plp-perm\s*\{[^}]*display:\s*grid/);
        expect(PANE_CSS).toMatch(/container:\s*plp-panel \/ inline-size/);
        expect(CSS).toMatch(/@container[^{]*max-width[^{]*\{[^]*\.plp-perm[^]*grid-template-areas/);
        expect(CSS).toMatch(/\.plp-perm__tick\s*\{[^}]*min-height:\s*1lh/);
    });
});

describe('the pane head', () => {
    test('the status line and the review button share a head, the explanation is its own quiet line, the button never shrinks', () => {
        const row: CplugRow = {
            id: 'huddle', name_key: 'cplug.taskmanager.name', version: '1.0.0', tier: 'builtin', enabled: true, state: 'needs_approval', surfaces: {},
            permissions: { app: ['sessions.read', 'sessions.message'] }, grants: { app: [] }, needs: ['sessions.read', 'sessions.message'],
            risks: { 'sessions.read': 'low', 'sessions.message': 'high' },
        };
        const target = document.createElement('div');
        document.body.append(target);
        mounted = mount(PluginPane, {
            target,
            props: { plugin: toCplugItem(row, t), tab: 'overview', onTab: () => undefined, onConfirmOff: () => undefined, onCancelOff: () => undefined, onGrant: () => undefined, loadActivity: async () => [], t },
        });
        flushSync();
        const why = target.querySelector<HTMLElement>('.plp__why')!;
        const head = why.querySelector<HTMLElement>('.plp__why-head')!;
        expect(head.querySelector('.plp__why-lead')?.textContent).toBe('on, waiting for a grant.');
        expect(head.querySelector('.plp__why-act [data-plugin-review]')?.textContent?.trim()).toBe('review');
        const more = why.querySelector<HTMLElement>('.plp__why-more')!;
        expect(more.parentElement).toBe(why);
        expect(more.textContent).not.toContain('send a line to a session');
        expect(more.textContent?.length ?? 0).toBeLessThan(120);
        expect(PANE_CSS).toMatch(/\.plp__why-act\s*\{[^}]*flex:\s*none/);
    });
});
