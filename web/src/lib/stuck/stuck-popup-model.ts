import { ApiError } from '../../opscenter/api/auth.svelte';
import type { SessionStuck, StuckItem } from '../../opscenter/api/types';
import { t } from '../i18n/index.svelte';
import { durationText } from '../timers/timers';
import type { StuckApi } from './stuck-api';

export const COMMAND_KINDS: ReadonlySet<string> = new Set(['leftover_shell', 'sleep_loop', 'long_shell']);

export function isRemoteSession(sessionId: string): boolean {
    return sessionId.startsWith('remote:');
}

export interface StuckPopupState {
    loading: boolean;
    items: StuckItem[];
    expected: StuckItem[];
    measured: boolean;
    busy: string | null;
    error: string;
}

export const INITIAL_STATE: StuckPopupState = { loading: true, items: [], expected: [], measured: true, busy: null, error: '' };

export function failureText(error: unknown): string {
    const message = error instanceof ApiError || error instanceof Error ? error.message : '';
    return t('session.stuck.popup.error', { message: message || t('session.stuck.popup.unreadable') });
}

export function sinceText(since: string | null | undefined, nowMs: number): string {
    const at = since ? Date.parse(since) : NaN;
    return Number.isFinite(at) ? t('session.stuck.popup.since', { time: durationText(Math.max(0, (nowMs - at) / 1000)) }) : '';
}

/* and the three */
export interface StuckPopupController {
    readonly state: StuckPopupState;
    readonly readOnly: boolean;
    load(): Promise<void>;
    refresh(): Promise<void>;
    markExpected(item: StuckItem): Promise<void>;
    undo(item: StuckItem): Promise<void>;
}

export function createStuckPopup(sessionId: string, api: StuckApi, apply: (next: StuckPopupState) => void): StuckPopupController {
    let state: StuckPopupState = INITIAL_STATE;
    const readOnly = isRemoteSession(sessionId);
    let generation = 0;
    /* an older answer */
    let refreshSeq = 0;
    let paintedSeq = 0;
    let missedRead = false;
    let lastCallFailed = false;
    const set = (patch: Partial<StuckPopupState>): void => {
        state = { ...state, ...patch };
        apply(state);
    };
    const adopt = (answer: SessionStuck): void => {
        lastCallFailed = false;
        missedRead = false;
        set({ loading: false, busy: null, error: '', measured: answer.measured, items: answer.items ?? [], expected: answer.expected ?? [] });
    };
    const fail = async (error: unknown): Promise<void> => {
        set({ loading: false, busy: null, error: failureText(error) });
        if (!(error instanceof ApiError) || error.status !== 404) return;
        try {
            adopt(await api.read(sessionId));
            set({ error: t('session.stuck.popup.ended') });
        } catch {
        }
    };
    const run = async (itemId: string | null, call: () => Promise<SessionStuck>): Promise<void> => {
        if (state.busy) return;
        generation += 1;
        set({ busy: itemId ?? '', error: '' });
        try {
            adopt(await call());
        } catch (error) {
            lastCallFailed = true;
            await fail(error);
            if (missedRead && !(error instanceof ApiError && error.status === 404)) await refresh();
        }
    };
    const refresh = async (): Promise<void> => {
        if (state.busy) { missedRead = true; return; }
        const started = generation;
        refreshSeq += 1;
        const seq = refreshSeq;
        try {
            const answer = await api.read(sessionId);
            if (seq < paintedSeq) return;
            if (state.busy || started !== generation) {
                missedRead = true;
                if (!state.busy && lastCallFailed) { lastCallFailed = false; await refresh(); }
                return;
            }
            paintedSeq = seq;
            lastCallFailed = false;
            set({ loading: false, measured: answer.measured, items: answer.items ?? [], expected: answer.expected ?? [] });
        } catch {
        }
    };
    return {
        get state() { return state; },
        readOnly,
        load: () => run(null, () => api.read(sessionId)),
        refresh,
        markExpected: (item) => (readOnly ? Promise.resolve() : run(item.id ?? '', () => api.mark(sessionId, item.id ?? ''))),
        undo: (item) => (readOnly ? Promise.resolve() : run(item.id ?? '', () => api.undo(sessionId, item.id ?? ''))),
    };
}
