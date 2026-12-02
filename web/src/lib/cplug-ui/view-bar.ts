import { depthOf } from './share-relay';

export interface BarToggle {
    readonly id: string;
    readonly icon: BarIcon;
    readonly label: string;
    readonly pressed: boolean;
}

export interface ViewBar {
    readonly text: string;
    readonly toggles: readonly BarToggle[];
}

export const BAR_ICONS = ['eye', 'eye-off'] as const;
export type BarIcon = (typeof BAR_ICONS)[number];

export const MAX_BAR_TOGGLES = 2;
export const MAX_BAR_TEXT_CHARS = 40;
export const MAX_BAR_LABEL_CHARS = 40;
export const MAX_BAR_BYTES = 1024;
export const MAX_BAR_DEPTH = 3;
export const MAX_BARS = 10;
export const BAR_WINDOW_MS = 1000;
export const EMPTY_BAR: ViewBar = { text: '', toggles: [] };

const ID_PATTERN = /^[a-z][a-z0-9_-]{0,15}$/;
const NOT_PLAIN = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Zl}\p{Zp}<>]/u;

export type BarError = 'invalid_bar' | 'too_large';

type Clean<T> = { ok: true; value: T } | { ok: false; error: BarError };

function cleanPlain(value: unknown, max: number, allowEmpty: boolean): Clean<string> {
    if (typeof value !== 'string') return { ok: false, error: 'invalid_bar' };
    const text = value.trim();
    if (NOT_PLAIN.test(text) || (!allowEmpty && text.length === 0)) return { ok: false, error: 'invalid_bar' };
    return text.length > max ? { ok: false, error: 'too_large' } : { ok: true, value: text };
}

function cleanToggle(raw: unknown): Clean<BarToggle> {
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return { ok: false, error: 'invalid_bar' };
    const t = raw as Record<string, unknown>;
    if (typeof t.id !== 'string' || !ID_PATTERN.test(t.id)) return { ok: false, error: 'invalid_bar' };
    if (typeof t.icon !== 'string' || !(BAR_ICONS as readonly string[]).includes(t.icon)) return { ok: false, error: 'invalid_bar' };
    if (typeof t.pressed !== 'boolean') return { ok: false, error: 'invalid_bar' };
    const label = cleanPlain(t.label, MAX_BAR_LABEL_CHARS, false);
    if (!label.ok) return label;
    return { ok: true, value: { id: t.id, icon: t.icon as BarIcon, label: label.value, pressed: t.pressed } };
}

export function cleanBar(message: Record<string, unknown>): { ok: true; bar: ViewBar } | { ok: false; error: BarError } {
    let serialized: string | undefined;
    try {
        serialized = JSON.stringify(message);
    } catch {
        return { ok: false, error: 'invalid_bar' };
    }
    if (serialized === undefined || new TextEncoder().encode(serialized).length > MAX_BAR_BYTES || depthOf(message) > MAX_BAR_DEPTH) return { ok: false, error: 'too_large' };
    const text = message.text === undefined || message.text === null ? { ok: true as const, value: '' } : cleanPlain(message.text, MAX_BAR_TEXT_CHARS, true);
    if (!text.ok) return text;
    const list = message.toggles ?? [];
    if (!Array.isArray(list)) return { ok: false, error: 'invalid_bar' };
    if (list.length > MAX_BAR_TOGGLES) return { ok: false, error: 'too_large' };
    const toggles: BarToggle[] = [];
    for (const raw of list) {
        const one = cleanToggle(raw);
        if (!one.ok) return one;
        if (toggles.some((seen) => seen.id === one.value.id)) return { ok: false, error: 'invalid_bar' };
        toggles.push(one.value);
    }
    return { ok: true, bar: { text: text.value, toggles } };
}

export function sameBar(a: ViewBar, b: ViewBar): boolean {
    return JSON.stringify(a) === JSON.stringify(b);
}
