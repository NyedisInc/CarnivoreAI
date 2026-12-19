import { t } from '../i18n/index.svelte';

export const STUCK_TITLE_ITEMS = 5;

interface StuckEntry {
    kind?: unknown;
    detail?: unknown;
}

export function stuckLabel(row: object | null | undefined): string | null {
    const list = (row as { stuck?: unknown } | null | undefined)?.stuck;
    if (!Array.isArray(list) || list.length === 0) return null;
    const lines = [t('session.stuck.title')];
    for (const entry of list.slice(0, STUCK_TITLE_ITEMS) as StuckEntry[]) {
        const kind = t(`session.stuck.kind.${String(entry?.kind ?? '')}`);
        const detail = typeof entry?.detail === 'string' ? entry.detail : '';
        lines.push(detail ? t('session.stuck.item', { kind, detail }) : t('session.stuck.item_bare', { kind }));
    }
    if (list.length > STUCK_TITLE_ITEMS) lines.push(t('session.stuck.more', { count: list.length - STUCK_TITLE_ITEMS }));
    return lines.join('\n');
}

function escapeAttr(value: string): string {
    return value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/'/g, '&#39;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

export const STUCK_SESSION_ATTR = 'data-stuck-session';

export function stuckMarkHtml(label: string | null | undefined, session?: string | null): string {
    if (!label) return '';
    const text = escapeAttr(label);
    const owner = session ? ` ${STUCK_SESSION_ATTR}="${escapeAttr(session)}"` : '';
    return `<span class="stuck-mark" role="img" title="${text}" aria-label="${text}"${owner}></span>`;
}
