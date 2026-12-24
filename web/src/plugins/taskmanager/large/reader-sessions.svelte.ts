/* the Task Manager */
import { sessionName, sessionRow, t } from '../../sdk';
import type { ListingRow } from '../../sdk';

interface RecordRow {
  session_uuid?: string;
  title?: string | null;
  tmux_name?: string | null;
}

function pushedRows<T>(name: string): readonly T[] {
  const push = (globalThis as { ListingPush?: { rows?(name: string): unknown } }).ListingPush;
  const rows = typeof push?.rows === 'function' ? push.rows(name) : null;
  return Array.isArray(rows) ? (rows as T[]) : [];
}

export function sessionNameOfKey(key: string | null | undefined): string {
  void sessionRow(null);
  if (!key) return '';
  const row = pushedRows<ListingRow>('list').find((r) => r.session_uuid === key);
  return sessionName(row?.session?.id ?? null);
}

export function sessionLabelOfKey(key: string | null | undefined, fallback: string): string {
  const live = sessionNameOfKey(key);
  if (live || !key) return live || fallback;
  const record = pushedRows<RecordRow>('records').find((r) => r.session_uuid === key);
  const name = record?.title || record?.tmux_name || '';
  return name ? t('cplug.taskmanager.large.sessions.closed', { name }) : fallback;
}
