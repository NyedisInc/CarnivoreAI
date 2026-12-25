import { sessions } from './index';
import { savedRows } from './poll.svelte';
import type { SessionInfo } from './types';
import { PROVISIONAL_FIELDS } from '../../lib/listing-push/store';

let confirmed = $state.raw<readonly SessionInfo[]>([]);

let asked = $state.raw<readonly SessionInfo[]>([]);

export function shownRows(): SessionInfo[] | null {
  if (sessions.data) return sessions.data;
  return confirmed.length && sessions.status !== 'signed-out' ? [...confirmed] : null;
}

export function waitedRow(rowId: number | null): SessionInfo | null {
  if (rowId === null || sessions.data || sessions.status === 'signed-out') return null;
  return asked.find((row) => row.session_row_id === rowId) ?? null;
}

async function confirmOne(rowId: number, saved: SessionInfo | undefined): Promise<boolean> {
  const api = (globalThis as { API?: { getSession?(id: string): Promise<SessionInfo | null> } }).API;
  let row: SessionInfo | null = null;
  try {
    const answer = saved?.session?.id ? await api?.getSession?.(saved.session.id) : null;
    if (answer?.session?.id && answer.session_row_id === rowId && answer.activity_status !== 'dead') row = answer;
  } catch (error) {
    console.warn('CloudeWeb: a saved Layout member did not answer, waiting for the live list:', error);
  }
  const others = confirmed.filter((one) => one.session_row_id !== rowId);
  confirmed = row ? [...others, { ...row, ...PROVISIONAL_FIELDS } as SessionInfo] : others;
  return row !== null;
}

export async function confirmSessions(rowIds: readonly number[]): Promise<boolean> {
  const saved = (await savedRows<SessionInfo>('list')) ?? [];
  asked = saved.filter((row) => rowIds.includes(row.session_row_id ?? -1));
  const asks = rowIds.map((rowId) => confirmOne(rowId, saved.find((row) => row.session_row_id === rowId)));
  for (const ask of asks) if (await ask) return true;
  return false;
}
