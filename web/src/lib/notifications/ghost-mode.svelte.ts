import { whenLegacyBootComplete } from '../legacy-boot';
import { preferenceField } from '../preferences/field';

export const GHOST_MODE_FIELD = 'mute_agent_spawned_sessions';

const isOn = (value: unknown): boolean => value !== false;

export const ghostModeField = preferenceField<boolean>(GHOST_MODE_FIELD, isOn, true);

export const ghostMode = $state({ on: true });

let started = false;

export function refreshGhostMode(): boolean {
    ghostMode.on = ghostModeField.read();
    return ghostMode.on;
}

export function startGhostMode(target: Window | null = typeof window !== 'undefined' ? window : null): void {
    refreshGhostMode();
    if (started) return;
    started = true;
    ghostModeField.follow((on) => {
        ghostMode.on = on;
    });
    whenLegacyBootComplete(target, refreshGhostMode);
}

export async function saveGhostMode(on: boolean): Promise<string | null> {
    const why = await ghostModeField.save(on);
    refreshGhostMode();
    return why;
}
