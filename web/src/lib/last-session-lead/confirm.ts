import { openModal } from '../modal';
import LastSessionLead from './LastSessionLead.svelte';

export type LastSessionChoice = 'archive_project' | 'sleep_instead' | 'archive_anyway';

export function askLastSessionLead(ask: { project: string }): Promise<LastSessionChoice | null> {
    return openModal<LastSessionChoice, { project: string }>(LastSessionLead, { project: ask.project });
}
