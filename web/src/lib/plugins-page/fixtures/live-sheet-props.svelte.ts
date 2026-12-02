import type { CplugUiSlotRow, PermissionRow } from '../cplugs-adapter';

export interface LiveSheetProps {
    rows: readonly PermissionRow[];
    uiSlots: readonly CplugUiSlotRow[];
    missing: string[];
    waiting: boolean;
}

export function liveSheetProps(first: LiveSheetProps): LiveSheetProps {
    const state = $state<LiveSheetProps>({ ...first });
    return state;
}
