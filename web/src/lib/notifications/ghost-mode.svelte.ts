import { whenLegacyBootComplete } from '../legacy-boot';
import { bridge, isSaved, SAVE_UNAVAILABLE } from '../zone-shell/preference-field';
import { t } from '../i18n/index.svelte';

export const GHOST_MODE_FIELD = 'mute_agent_spawned_sessions';
export const GHOST_HELPERS_FIELD = 'quiet_agent_helpers_only';

export type GhostModeValue = 'off' | 'helpers' | 'all';

export function resolveGhostMode(mute: unknown, quiet: unknown): GhostModeValue {
    if (mute !== false) return 'all';
    return quiet === true ? 'helpers' : 'off';
}

export function storedFor(mode: GhostModeValue): { mute: boolean; quiet: boolean } {
    return { mute: mode === 'all', quiet: mode === 'helpers' };
}

export const ghostMode = $state<{ mode: GhostModeValue }>({ mode: 'all' });

let started = false;

export function refreshGhostMode(): GhostModeValue {
    const found = bridge();
    ghostMode.mode = resolveGhostMode(found?.read(GHOST_MODE_FIELD, () => true), found?.read(GHOST_HELPERS_FIELD, () => false));
    return ghostMode.mode;
}

export function startGhostMode(target: Window | null = typeof window !== 'undefined' ? window : null): void {
    refreshGhostMode();
    if (started) return;
    started = true;
    for (const field of [GHOST_MODE_FIELD, GHOST_HELPERS_FIELD]) bridge()?.follow?.(field, () => refreshGhostMode());
    whenLegacyBootComplete(target, refreshGhostMode);
}

export async function saveGhostMode(mode: GhostModeValue): Promise<string | null> {
    const found = bridge();
    if (!found) return SAVE_UNAVAILABLE;
    const { mute, quiet } = storedFor(mode);
    const result = await found.writeMany([
        { field: GHOST_MODE_FIELD, value: mute, localWriter: () => {} },
        { field: GHOST_HELPERS_FIELD, value: quiet, localWriter: () => {} },
    ]);
    refreshGhostMode();
    if (isSaved(result)) return null;
    return result?.detail || result?.status || t('prefs.save.no_answer');
}
