
export const CHAT_LINK_PREFIX = '#chat/';

export interface LinkRow {
  session_uuid?: string | null;
  tmux_session?: string | null;
  asleep?: boolean | null;
  host_key?: string | null;
  session?: { id?: string | null; tmux_session?: string | null } | null;
  [field: string]: unknown;
}

export type LinkAction =
  | { kind: 'open-chat'; sessionId: string; tmuxName: string }
  | { kind: 'sessions-page'; hash: string };

export function chatLinkUuid(hash: string | null | undefined): string | null {
  if (typeof hash !== 'string' || !hash.startsWith(CHAT_LINK_PREFIX)) return null;
  try {
    const uuid = decodeURIComponent(hash.slice(CHAT_LINK_PREFIX.length)).trim();
    return uuid === '' ? null : uuid;
  } catch {
    return null;
  }
}

/* not in the listing */
export function actionFor(uuid: string, rows: readonly LinkRow[]): LinkAction {
  const row = rows.find((candidate) => candidate.session_uuid === uuid);
  const id = row?.session?.id ?? null;
  const live = row !== undefined && id !== null && row.asleep !== true && (row.host_key === undefined || row.host_key === null || row.host_key === 'local');
  if (!live || row === undefined || id === null) return { kind: 'sessions-page', hash: `#sessions/${encodeURIComponent(uuid)}` };
  return { kind: 'open-chat', sessionId: id, tmuxName: row.tmux_session ?? row.session?.tmux_session ?? '' };
}
