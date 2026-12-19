import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { describe, expect, test } from 'vitest';
import { render } from 'svelte/server';

import { createI18n } from '../../../../client/js/i18n/runtime.js';
import { repoRoot } from '../led-legacy-fixture';
import { ledHtmlForStatus } from '../status-dot';
import SessionFace from '../sessions/SessionFace.svelte';
import { faceFacts } from '../sessions/agent-marks';
import { stuckLabel, stuckMarkHtml } from './stuck-label';

interface Twin {
    label(row?: unknown): string | null;
    html(text?: string | null, session?: string | null): string;
}

function legacyTwin(): Twin {
    const context: Record<string, unknown> = { console, window: {}, CloudeI18n: createI18n() };
    vm.createContext(context);
    for (const file of ['i18n/tr.js', 'stuck-mark.js']) {
        vm.runInContext(fs.readFileSync(path.join(repoRoot, 'client', 'js', file), 'utf8'), context);
    }
    return context['StuckMark'] as Twin;
}

const ONE = [{ kind: 'long_shell', since: '2026-12-11T10:00:00Z', detail: 'make build', pids: [7] }];
const MANY = Array.from({ length: 7 }, (_, i) => ({ kind: i % 2 ? 'sleep_loop' : 'frozen_pane', since: null, detail: i ? `job ${i}` : '', pids: [] }));
const HOSTILE = [{ kind: 'long_shell', since: null, detail: `a"b<script>'&`, pids: [] }];

describe('stuck mark', () => {
    test('both trees build the same label and the same markup', () => {
        const twin = legacyTwin();
        for (const stuck of [ONE, MANY, HOSTILE, [{ kind: 'nope' }], [], null, undefined]) {
            const row = { stuck };
            expect(stuckLabel(row)).toBe(twin.label(row));
            expect(stuckMarkHtml(stuckLabel(row))).toBe(twin.html(twin.label(row)));
        }
        expect(stuckLabel(null)).toBeNull();
        expect(twin.label(null)).toBeNull();
    });

    test('both trees name the session on the mark the same way, escaped, and leave it off when there is none', () => {
        const twin = legacyTwin();
        for (const session of ['ses_1', 'a"b<c>&\'d', '', null, undefined]) {
            const text = stuckLabel({ stuck: ONE });
            expect(stuckMarkHtml(text, session)).toBe(twin.html(text, session));
        }
        expect(stuckMarkHtml('x', 'ses_1')).toBe('<span class="stuck-mark" role="img" title="x" aria-label="x" data-stuck-session="ses_1"></span>');
        expect(stuckMarkHtml('x')).toBe('<span class="stuck-mark" role="img" title="x" aria-label="x"></span>');
        expect(stuckMarkHtml(null, 'ses_1')).toBe('');
    });

    test('the face carries the session id onto the mark, from a drawer row or a listing wrapper', () => {
        const base = { agent_family: 'claude', activity_status: 'working', unread: false, stuck: ONE };
        const drawer = render(SessionFace, { props: { row: { ...base, session_id: 'ses_7' }, bare: true } }).body;
        const wrapper = render(SessionFace, { props: { row: { ...base, session: { id: 'ses_7' } }, bare: true } }).body;
        const none = render(SessionFace, { props: { row: base, bare: true } }).body;
        expect(drawer).toContain('data-stuck-session="ses_7"');
        expect(wrapper).toContain('data-stuck-session="ses_7"');
        expect(none).not.toContain('data-stuck-session');
    });

    test('the mark has a hit area past its square that takes no room', () => {
        const css = fs.readFileSync(path.join(repoRoot, 'client', 'css', 'stuck-mark.css'), 'utf8');
        const after = css.slice(css.indexOf('.stuck-mark[data-stuck-session]::after'));
        const base = after.slice(0, after.indexOf('}'));
        expect(base).toMatch(/position:\s*absolute;[\s\S]*inset-block:/);
        expect(base).toMatch(/inset-inline:\s*calc\(var\(--oc-space-1\) \* -1\) 0;/);
        const coarse = css.slice(css.indexOf('@media (pointer: coarse)', css.indexOf('.stuck-mark[data-stuck-session]::after')));
        expect(coarse.slice(0, coarse.indexOf('}\n    }'))).toMatch(/--oc-space-6\) - var\(--oc-space-1-5\)\) \/ -2/);
        expect(css.slice(css.indexOf('.stuck-mark {'), css.indexOf('.stuck-mark[data-stuck-session] {'))).toContain('position: relative');
    });

    test('the tooltip names each kind and its detail, caps the list and escapes the markup', () => {
        expect(stuckLabel({ stuck: ONE })).toBe('looks stuck\nquiet shell: make build');
        const many = stuckLabel({ stuck: MANY }) as string;
        expect(many.split('\n')).toHaveLength(1 + 5 + 1);
        expect(many.endsWith('and 2 more')).toBe(true);
        const html = stuckMarkHtml(stuckLabel({ stuck: HOSTILE }));
        expect(html).not.toContain('<script>');
        expect(html).toContain('&lt;script&gt;');
        expect(html).toContain('role="img"');
    });

    test('null (not measured) and [] (nothing stuck) draw nothing', () => {
        for (const stuck of [null, undefined, []]) {
            expect(stuckLabel({ stuck })).toBeNull();
            expect(stuckMarkHtml(stuckLabel({ stuck }))).toBe('');
        }
    });

    test('the light paints exactly as before, with or without the signal', () => {
        const row = { activity_status: 'idle', unread: false };
        expect(faceFacts({ ...row, stuck: ONE }).status).toBe(faceFacts(row).status);
        expect(ledHtmlForStatus('idle')).toBe(ledHtmlForStatus('idle', { unread: false }));
    });

    test('the face draws the mark beside the light only for a non-empty list', () => {
        const base = { agent_family: 'claude', activity_status: 'working', unread: false };
        const plain = render(SessionFace, { props: { row: base, bare: true } }).body;
        const quiet = render(SessionFace, { props: { row: { ...base, stuck: [] }, bare: true } }).body;
        const marked = render(SessionFace, { props: { row: { ...base, stuck: ONE }, bare: true } }).body;
        expect(quiet).toBe(plain);
        expect(plain).not.toContain('stuck-mark');
        expect(marked).toContain('class="stuck-mark"');
        const bare = (html: string): string => html.replace(/<!--.*?-->/g, '');
        expect(bare(marked).startsWith(bare(plain))).toBe(true);
    });

    test('the mark wears its own amber, never the question yellow', () => {
        const css = fs.readFileSync(path.join(repoRoot, 'client', 'css', 'stuck-mark.css'), 'utf8');
        const rule = css.slice(css.indexOf('.stuck-mark {'));
        const body = rule.slice(0, rule.indexOf('}'));
        expect(body).toContain('background: var(--oc-stuck)');
        expect(body).not.toContain('yellow');
        const tokens = fs.readFileSync(path.join(repoRoot, 'web', 'src', 'opscenter', 'tokens.css'), 'utf8');
        expect(tokens).toMatch(/--oc-stuck:\s*oklch\(/);
    });
});
