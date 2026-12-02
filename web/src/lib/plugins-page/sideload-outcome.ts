import type { AgentActionAnswer } from '../approvals/after-approve';
import { isCplugIndexKind } from '../catalog/kind-display';
import type { Translate } from '../sessions/types';
import { knownRefusalWords } from './sideload-switch';

export const SIDELOAD_ACTION = 'plugin_sideload_add';

const APPROVED = 'approved';
const REFUSED = 'refused';

const CONSENT_REQUIRED = 'consent_required';

export type SideloadOutcome =
    | { readonly kind: 'refused'; readonly reason: string }
    | { readonly kind: 'loaded'; readonly id: string; readonly plugin: boolean }
    | { readonly kind: 'unnamed' };

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function resultText(result: unknown): string {
    const content = isRecord(result) ? result.content : undefined;
    if (!Array.isArray(content)) return '';
    return content
        .map((part: unknown) => (isRecord(part) && typeof part.text === 'string' ? part.text : ''))
        .filter((text) => text !== '')
        .join(' ');
}

function routeAnswer(result: unknown): Record<string, unknown> | null {
    try {
        const parsed: unknown = JSON.parse(resultText(result));
        return isRecord(parsed) ? parsed : null;
    } catch (failure) {
        if (failure instanceof SyntaxError) return null;
        throw failure;
    }
}

function idOf(answer: Record<string, unknown>): string | null {
    const raw = typeof answer.id === 'string' && answer.id.trim() ? answer.id : typeof answer.item_id === 'string' ? answer.item_id : '';
    const id = raw.includes('/') ? raw.slice(raw.indexOf('/') + 1) : raw;
    return id.trim() || null;
}

function codedRefusal(text: string): { readonly code: string; readonly said: string } | null {
    const m = /^refused \(\d+\): ([a-z][a-z0-9_]*)(?:: ([\s\S]*))?$/.exec(text.trim());
    return m ? { code: m[1] ?? '', said: (m[2] ?? '').trim() } : null;
}

export function refusalWords(text: string, fallback: string | null | undefined, t: Translate): string {
    const coded = codedRefusal(text);
    if (coded?.code === CONSENT_REQUIRED) return t('plugins.page.sideload.flow_refused_consent');
    const known = coded ? knownRefusalWords(coded.code, coded.said, t) : null;
    return known ?? (text.trim() || (fallback ?? '').trim() || t('approvals.failed'));
}

export function sideloadOutcome(answer: AgentActionAnswer, t: Translate): SideloadOutcome {
    const result = answer.result;
    if (answer.status !== APPROVED || (isRecord(result) && result.isError === true)) {
        const said = answer.status === REFUSED && answer.reason ? answer.reason : resultText(result);
        return { kind: 'refused', reason: refusalWords(said, answer.reason, t) };
    }
    const routed = routeAnswer(result);
    const id = routed ? idOf(routed) : null;
    if (!routed || !id) return { kind: 'unnamed' };
    return { kind: 'loaded', id, plugin: routed.kind === undefined || isCplugIndexKind(String(routed.kind)) };
}
