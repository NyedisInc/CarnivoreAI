import type { ProviderKind } from '../accounts-model';

export type SetupAnswer = 'yes' | 'no' | 'unknown';

export type NextStep = 'install' | 'wait_install' | 'sign_in' | 'wait_sign_in' | 'wait_check' | 'add' | 'done' | 'check_again';

export type SetupReason =
    | 'not_installed' | 'install_running' | 'install_ended' | 'install_check_failed' | 'accounts_unreadable'
    | 'sign_in_needed' | 'sign_in_running' | 'sign_in_closed' | 'sign_in_timed_out' | 'sign_in_check_failed' | 'sign_in_expired'
    | 'checking' | 'already_added' | 'same_login' | 'same_folder' | 'different_account' | 'owner_statusline' | 'ready_to_add' | 'login_seen'
    | 'signed_in_here' | 'unlisted_waiting' | 'save_login' | 'save_failed' | 'save_unsure' | 'save_unsure_again' | 'switch_unsaved' | 'login_changed'
    | 'login_moved' | 'login_moved_again' | 'login_unheld' | 'no_live_login' | 'live_unreadable' | 'processes_unreadable' | 'add_failed' | 'added';

/* did not answer */
export type SetupProblem = 'unreachable' | 'signed_out' | 'folder_failed' | 'profile_failed' | 'name_refused' | 'action_failed';

export interface ProviderSetup {
    provider: ProviderKind;
    installed: SetupAnswer;
    signed_in: SetupAnswer;
    added: SetupAnswer;
    next: NextStep;
    reason: SetupReason;
    install_command: string;
    install_page: string;
    session_id: string | null;
    account_id: string | null;
    account_name: string | null;
    other_name: string | null;
    login_name: string | null;
    can_replace: boolean;
}

export interface GuideHost {
    state(provider: ProviderKind, accountId: string | null): Promise<ProviderSetup>;
    install(provider: ProviderKind): Promise<ProviderSetup>;
    signIn(provider: ProviderKind, accountId: string | null, replace: boolean): Promise<ProviderSetup>;
    add(provider: ProviderKind, anyway: boolean): Promise<ProviderSetup>;
    finish(provider: ProviderKind, createdId: string | null): Promise<ProviderSetup>;
}

export const GUIDE_STEPS = ['install', 'sign_in', 'added'] as const;
export type GuideStep = (typeof GUIDE_STEPS)[number];

export const GUIDE_POLL_MS = 3000;

export function isWaiting(setup: ProviderSetup | null): boolean {
    return setup !== null && setup.next.startsWith('wait_');
}

export function currentStep(setup: ProviderSetup): GuideStep | null {
    if (setup.next === 'done') return null;
    if (setup.installed !== 'yes') return 'install';
    return setup.next === 'add' && setup.signed_in === 'yes' ? 'added' : 'sign_in';
}

export function stepState(setup: ProviderSetup, step: GuideStep): 'done' | 'now' | 'ahead' {
    const current = currentStep(setup);
    if (current === null) return 'done';
    const distance = GUIDE_STEPS.indexOf(step) - GUIDE_STEPS.indexOf(current);
    return distance < 0 ? 'done' : distance === 0 ? 'now' : 'ahead';
}

const AGY_OWN: readonly SetupReason[] = ['sign_in_needed', 'sign_in_running', 'ready_to_add', 'add_failed'];

export function sentenceKey(setup: ProviderSetup): string {
    const base = `ledger.guide.say.${setup.reason}`;
    if (setup.provider === 'antigravity' && AGY_OWN.includes(setup.reason)) return `${base}_agy`;
    if (setup.reason === 'already_added' && setup.next === 'wait_sign_in') return `${base}_waiting`;
    if (setup.reason === 'sign_in_expired' && !setup.can_replace) return `${base}_in_tool`;
    if (setup.reason === 'sign_in_needed' && setup.account_id) return `${base}_named`;
    return base;
}

const WARNINGS: readonly SetupReason[] = [
    'install_ended', 'install_check_failed', 'accounts_unreadable', 'sign_in_closed', 'sign_in_timed_out', 'sign_in_check_failed', 'sign_in_expired',
    'already_added', 'same_login', 'same_folder', 'different_account', 'owner_statusline', 'unlisted_waiting', 'save_failed',
    'save_unsure', 'save_unsure_again', 'switch_unsaved', 'login_changed', 'login_moved', 'login_moved_again', 'login_unheld',
    'no_live_login', 'live_unreadable', 'processes_unreadable', 'add_failed',
];

export function isWarning(reason: SetupReason): boolean {
    return WARNINGS.includes(reason);
}

export function problemOf(error: unknown): SetupProblem {
    const { status, code, detail } = (error ?? {}) as { status?: unknown; code?: unknown; detail?: { code?: unknown } | null };
    if (typeof status !== 'number' || status === 0) return 'unreachable';
    if (status === 401) return 'signed_out';
    const named = code ?? (detail && typeof detail === 'object' ? detail.code : null);
    if (named === 'managed_dir_unavailable') return 'folder_failed';
    if (named === 'agy_no_profile') return 'profile_failed';
    return status === 422 ? 'name_refused' : 'action_failed';
}
