import { whenLegacyBootComplete } from '../legacy-boot';
import { preferenceField } from '../preferences/field';

export const WAITING_ROW_FIELD = 'sidebar_waiting_row';

const shows = (value: unknown): boolean => value === true;

export const waitingRowField = preferenceField<boolean>(WAITING_ROW_FIELD, shows, false);

export const sidebarWaitingRow = $state({ on: false });

let started = false;

export function refreshWaitingRow(): boolean {
  sidebarWaitingRow.on = waitingRowField.read();
  return sidebarWaitingRow.on;
}

export function startWaitingRow(target: Window | null = typeof window !== 'undefined' ? window : null): void {
  refreshWaitingRow();
  if (started) return;
  started = true;
  waitingRowField.follow((on) => {
    sidebarWaitingRow.on = on;
  });
  whenLegacyBootComplete(target, refreshWaitingRow);
}

export async function saveWaitingRow(on: boolean): Promise<string | null> {
  const why = await waitingRowField.save(on);
  refreshWaitingRow();
  return why;
}
