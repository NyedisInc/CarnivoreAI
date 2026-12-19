import { whenLegacyBootComplete } from '../legacy-boot';
import { preferenceField } from '../preferences/field';

export const OPTIONAL_ALERTS_FIELD = 'optional_alerts';

const isOn = (value: unknown): boolean => value === true;

export const optionalAlertsField = preferenceField<boolean>(OPTIONAL_ALERTS_FIELD, isOn, false);

export const optionalAlerts = $state({ on: false });

let started = false;

export function refreshOptionalAlerts(): boolean {
    optionalAlerts.on = optionalAlertsField.read();
    return optionalAlerts.on;
}

export function startOptionalAlerts(target: Window | null = typeof window !== 'undefined' ? window : null): void {
    refreshOptionalAlerts();
    if (started) return;
    started = true;
    optionalAlertsField.follow((on) => {
        optionalAlerts.on = on;
    });
    whenLegacyBootComplete(target, refreshOptionalAlerts);
}

export async function saveOptionalAlerts(on: boolean): Promise<string | null> {
    const why = await optionalAlertsField.save(on);
    refreshOptionalAlerts();
    return why;
}
