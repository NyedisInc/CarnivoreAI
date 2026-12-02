/* waiting on the owner */
import { authFetch as defaultFetch } from '../../opscenter/api/auth.svelte';
import type { authFetch } from '../../opscenter/api/auth.svelte';
import { isInstalledRevoked } from '../catalog/revocation';
import type { Translate } from '../sessions/types';
import { CPLUGS_ROUTE, toCplugItem, type CplugItem, type CplugRow, type CplugSheet, type CplugUiSlotRow } from './cplugs-adapter';
import { readSheet, type GrantOptions } from './cplug-grant';
import type { SideloadOutcome } from './sideload-outcome';
import { kindOf, loadSideload, sourceLine } from './sideload-switch';
import { isCplugIndexKind } from '../catalog/kind-display';
import { updateCard, type UpdateCard } from './update-confirm';

export type FlowStep =
    | { readonly kind: 'loading' }
    | { readonly kind: 'update'; readonly plugin: CplugItem; readonly sheet: CplugSheet; readonly card: UpdateCard }
    | { readonly kind: 'sheet'; readonly plugin: CplugItem; readonly sheet: CplugSheet | undefined; readonly uiSlots: readonly CplugUiSlotRow[] }
    | { readonly kind: 'revoked'; readonly plugin: CplugItem }
    | { readonly kind: 'done'; readonly plugin: CplugItem }
    | { readonly kind: 'loaded'; readonly name: string }
    | { readonly kind: 'unnamed' }
    | { readonly kind: 'refused'; readonly message: string }
    | { readonly kind: 'error'; readonly message: string };

export function uiSlotRows(plugin: CplugItem, seen: CplugSheet | undefined): readonly CplugUiSlotRow[] {
    const fromSheet = seen?.ui_slots;
    if (fromSheet && fromSheet.length > 0) return fromSheet;
    if (!plugin.uiContribute) return [];
    const granted = new Set(plugin.grantedUiSlots ?? plugin.uiSlotGrants ?? []);
    return Object.entries(plugin.uiContribute).map(([slot, entries]) => ({
        slot,
        count: Array.isArray(entries) ? entries.length : 1,
        risk: 'medium',
        reason: '',
        granted: granted.has(slot),
        needs_tick: true,
    }));
}

export function grantOptionsFor(plugin: CplugItem, seen: CplugSheet | undefined, slotTicks?: string[], keepOff = false): GrantOptions {
    const sheetSlots = (seen?.ui_slots ?? []).map((s) => s.slot);
    const itemSlots = plugin.uiContribute ? Object.keys(plugin.uiContribute) : [];
    const uiSlots = sheetSlots.length > 0 ? sheetSlots : itemSlots;
    return {
        enable: !plugin.enabled && !keepOff,
        seen,
        ...(slotTicks !== undefined ? { slotTicks, ...(uiSlots.length > 0 ? { uiSlots } : {}) } : {}),
    };
}

export function offWithChangedCode(plugin: Pick<CplugItem, 'state' | 'consentOwed' | 'missing'>): boolean {
    return plugin.state === 'disabled' && plugin.consentOwed === true && plugin.missing.length === 0;
}

export function owesStep(plugin: Pick<CplugItem, 'consentRequired' | 'state' | 'missing' | 'consentOwed'>): boolean {
    if (!plugin.consentRequired) return false;
    return plugin.state === 'needs_approval' || (plugin.state === 'disabled' && (plugin.missing.length > 0 || plugin.consentOwed === true));
}

export function asksGrant(step: FlowStep): boolean {
    if (step.kind !== 'sheet') return false;
    return step.plugin.missing.length > 0 || step.uiSlots.some((slot) => !slot.granted);
}

export function decideStep(plugin: CplugItem, sheet: CplugSheet | undefined, t: Translate): FlowStep {
    if (isInstalledRevoked(plugin)) return { kind: 'revoked', plugin };
    if (!owesStep(plugin)) return { kind: 'done', plugin };
    const card = updateCard(plugin, sheet, t);
    if (card && sheet) return { kind: 'update', plugin, sheet, card };
    return { kind: 'sheet', plugin, sheet, uiSlots: uiSlotRows(plugin, sheet) };
}

export async function loadStep(cplugId: string, t: Translate, fetcher: typeof authFetch = defaultFetch): Promise<FlowStep> {
    try {
        const row = await fetcher<CplugRow>(`${CPLUGS_ROUTE}/${encodeURIComponent(cplugId)}`);
        const plugin = toCplugItem(row, t);
        const sheet = owesStep(plugin) && !isInstalledRevoked(plugin) ? await readSheet(plugin.cplugId, fetcher) : undefined;
        return decideStep(plugin, sheet, t);
    } catch (failure) {
        return { kind: 'error', message: t('plugins.page.flow.failed', { reason: failure instanceof Error ? failure.message : String(failure) }) };
    }
}

export async function pluginSource(plugin: CplugItem, t: Translate, fetcher: typeof authFetch = defaultFetch): Promise<string | null> {
    if (!plugin.unverified) return plugin.gitSource?.url ?? null;
    try {
        const status = await loadSideload(fetcher);
        const item = status.items.find((row) => row.id === plugin.cplugId && isCplugIndexKind(kindOf(row)));
        return item ? sourceLine(item, t) : (plugin.gitSource?.url ?? null);
    } catch (failure) {
        console.warn('plugin approval flow: sideload source unread', { plugin: plugin.cplugId, failure });
        return null;
    }
}

export function firstStep(outcome: SideloadOutcome): { readonly step: FlowStep; readonly target: string | null } {
    if (outcome.kind === 'refused') return { step: { kind: 'refused', message: outcome.reason }, target: null };
    if (outcome.kind === 'unnamed') return { step: { kind: 'unnamed' }, target: null };
    if (!outcome.plugin) return { step: { kind: 'loaded', name: outcome.id }, target: null };
    return { step: { kind: 'loading' }, target: outcome.id };
}
