import { ApiError, authFetch } from '../../opscenter/api/auth.svelte';
import { displayKind, legacySideloadKind, type CplugIndexKind } from '../catalog/kind-display';
import type { InstallConsent, InstallPreview } from '../catalog/types';
import type { Translate } from '../sessions/types';

export type SideloadKind = CplugIndexKind | 'plugin' | 'theme' | 'skill';

export type SideloadSheet = InstallPreview & { kind?: string | null; name?: string | null };

export interface SideloadGit {
    url: string;
    ref: string | null;
    subdir: string;
    commit: string;
    synced_at: number | null;
}

export interface SideloadItem {
    id: string;
    kind?: SideloadKind;
    item_id: string;
    source: string;
    synced_at: number | null;
    changed: string[];
    git?: SideloadGit | null;
}

export interface SideloadStatus {
    enabled: boolean;
    developer_mode?: boolean;
    expires_at: number | null;
    hours?: number | null;
    items: SideloadItem[];
}

export interface GitRequest {
    consent?: InstallConsent | null;
    url: string;
    ref?: string | null;
    subdir?: string | null;
    name?: string | null;
}

export const DURATION_HOURS = [1, 12, 24, 168] as const;
export const DEFAULT_HOURS = 12;
export const UNTIL_OFF = 'off';

export const KNOWN_REFUSALS = [
    'sideload_off', 'source_missing', 'source_unsafe', 'source_too_big', 'manifest_invalid', 'api_version_unsupported', 'name_taken', 'name_reserved',
    'name_invalid', 'kind_unknown', 'kind_ambiguous', 'kind_unsupported', 'kind_unsupported_mod', 'kind_required', 'target_changed', 'target_exists', 'root_absent', 'root_unsafe',
    'install_roots_unavailable', 'staging_busy', 'developer_mode_off', 'source_not_downloaded', 'git_url_refused', 'ref_invalid', 'subdir_invalid', 'git_failed', 'git_unavailable', 'git_timeout',
] as const;

export function loadSideload(fetcher: typeof authFetch = authFetch): Promise<SideloadStatus> {
    return fetcher<SideloadStatus>('/cplug-owner/sideload');
}

export function saveSideload(enabled: boolean, hours?: number | null, fetcher: typeof authFetch = authFetch): Promise<SideloadStatus> {
    const body = enabled && hours !== undefined ? { enabled, hours } : { enabled };
    return fetcher<SideloadStatus>('/cplug-owner/sideload/switch', { method: 'PUT', body: JSON.stringify(body) });
}

/* there is nothing */
export function setDeveloperMode(on: boolean, fetcher: typeof authFetch = authFetch): Promise<unknown> {
    return fetcher('/config/settings', { method: 'PATCH', body: JSON.stringify({ server_prefs: { developer_mode: on } }) });
}

export function sideloadFolder(path: string, name?: string | null, fetcher: typeof authFetch = authFetch, consent?: InstallConsent | null): Promise<unknown> {
    const body: Record<string, unknown> = name ? { path, name } : { path };
    if (consent) body.consent = consent;
    return fetcher('/cplug-owner/sideload', { method: 'POST', body: JSON.stringify(body) });
}

export function sideloadGit(request: GitRequest, fetcher: typeof authFetch = authFetch): Promise<unknown> {
    const body: Record<string, unknown> = { url: request.url };
    for (const key of ['ref', 'subdir', 'name'] as const) {
        const value = request[key]?.trim();
        if (value) body[key] = value;
    }
    if (request.consent) body.consent = request.consent;
    return fetcher('/cplug-owner/sideload/git', { method: 'POST', body: JSON.stringify(body) });
}

export function removeSideload(name: string, kind?: SideloadKind | null, fetcher: typeof authFetch = authFetch): Promise<unknown> {
    const which = kind ? `&kind=${encodeURIComponent(kind)}` : '';
    return fetcher(`/cplug-owner/sideload?name=${encodeURIComponent(name)}${which}`, { method: 'DELETE' });
}

export function resyncSideload(item: SideloadItem, fetcher: typeof authFetch = authFetch, consent?: InstallConsent | null): Promise<unknown> {
    if (item.git) {
        return sideloadGit({ url: item.git.url, ref: item.git.ref, subdir: item.git.subdir, name: item.id, consent }, fetcher);
    }
    return sideloadFolder(item.source, item.id, fetcher, consent);
}

export function kindOf(item: SideloadItem): SideloadKind {
    return item.kind ?? legacySideloadKind();
}

export function kindKey(kind: SideloadKind): string {
    return `plugins.page.sideload.kind.${displayKind(kind)}`;
}

export function consentSheetOf(error: unknown): SideloadSheet | null {
    if (refusalCode(error) !== 'consent_required' || !(error instanceof ApiError)) return null;
    const detail = (error.payload as { detail?: unknown } | null)?.detail;
    return detail && typeof detail === 'object' ? (detail as SideloadSheet) : null;
}


export function durationValue(hours: number | null | undefined): string {
    return hours === null ? UNTIL_OFF : String(hours ?? DEFAULT_HOURS);
}

export function hoursOf(value: string): number | null {
    return value === UNTIL_OFF ? null : Number(value);
}

export function sourceLine(item: SideloadItem, t: Translate): string {
    if (!item.git) return item.source;
    const repo = item.git.url.replace(/^[a-z]+:\/\//, '').replace(/^[^@/]+@/, '').replace(/\.git$/, '');
    const ref = item.git.ref || t('plugins.page.sideload.default_branch');
    const sub = item.git.subdir ? `/${item.git.subdir}` : '';
    return `${repo}${sub} @ ${ref} (${item.git.commit.slice(0, 7)})`;
}

export function refusalCode(error: unknown): string | null {
    if (!(error instanceof ApiError)) return null;
    if (error.code) return error.code;
    const detail = (error.payload as { detail?: { code?: unknown } } | null)?.detail;
    return typeof detail?.code === 'string' ? detail.code : null;
}

const WITH_SERVER_WORDS: ReadonlySet<string> = new Set(['git_failed', 'manifest_invalid']);

export function knownRefusalWords(code: string, said: string, t: Translate): string | null {
    if (!KNOWN_REFUSALS.some((known) => known === code)) return null;
    const words = t(`plugins.page.sideload.refused.${code}`);
    return WITH_SERVER_WORDS.has(code) ? `${words}: ${said}` : words;
}

export function refusalText(error: unknown, t: Translate): string {
    const code = refusalCode(error);
    const said = error instanceof Error ? error.message : '';
    return (code ? knownRefusalWords(code, said, t) : null) ?? (said || t('plugins.page.sideload.failed'));
}

export function untilWhen(status: SideloadStatus | null, t: Translate): string | null {
    if (!status?.enabled) return null;
    if (status.expires_at === null) return t('plugins.page.sideload.until_off');
    const when = new Date(status.expires_at * 1000).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
    return t('plugins.page.sideload.until', { when });
}
