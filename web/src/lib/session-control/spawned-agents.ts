import type { SessionInfo } from '../../opscenter/api/types';

const IN_PROGRESS_STATUSES = new Set(['working', 'working_subagent', 'starting', 'waiting']);

export interface SpawnedAgentRow {
  sessionId: string;
  tmuxSession: string | null;
  rowId: number | null;
  name: string;
  model: string | null;
  status: string;
  inProgress: boolean;
  startupGate: string | null;
  createdAt: string | null;
}

export function normalizeSpawnedStatus(status: string | null | undefined): string {
  const s = typeof status === 'string' ? status.trim().toLowerCase() : '';
  return s || 'unknown';
}

export function isSpawnedInProgress(status: string | null | undefined): boolean {
  return IN_PROGRESS_STATUSES.has(normalizeSpawnedStatus(status));
}

export function spawnedChildrenOf(
  allSessions: readonly SessionInfo[] | null | undefined,
  parentRow: SessionInfo | null | undefined,
): SpawnedAgentRow[] {
  const parentRowId = parentRow?.session_row_id;
  if (typeof parentRowId !== 'number' || !allSessions?.length) return [];
  const parentId = parentRow?.session?.id ?? null;
  const out: SpawnedAgentRow[] = [];
  for (const row of allSessions) {
    if (row.parent_session_id !== parentRowId) continue;
    if (parentId && row.session?.id === parentId) continue;
    if (row.fork_kind !== 'spawn' && row.agent_managed !== true) continue;
    const status = normalizeSpawnedStatus(row.activity_status);
    const id = row.session?.id ?? '';
    if (!id) continue;
    out.push({
      sessionId: id,
      tmuxSession: row.tmux_session ?? null,
      rowId: typeof row.session_row_id === 'number' ? row.session_row_id : null,
      name: (row.label && row.label.trim()) || row.tmux_session || id,
      model: row.running_model || row.agent_family || row.agent_type || null,
      status,
      inProgress: isSpawnedInProgress(status),
      startupGate: row.startup_gate ?? null,
      createdAt: row.session?.created_at ?? null,
    });
  }
  out.sort((a, b) => {
    if (a.inProgress !== b.inProgress) return a.inProgress ? -1 : 1;
    const tb = Date.parse(b.createdAt ?? '') || 0;
    const ta = Date.parse(a.createdAt ?? '') || 0;
    if (tb !== ta) return tb - ta;
    return a.name.localeCompare(b.name);
  });
  return out;
}

export function inProgressSpawned(rows: readonly SpawnedAgentRow[]): SpawnedAgentRow[] {
  return rows.filter((r) => r.inProgress);
}

export function spawnedStatusKey(status: string): string {
  const s = normalizeSpawnedStatus(status);
  if (s === 'working' || s === 'working_subagent') return 'control_center.spawned.status.working';
  if (s === 'starting') return 'control_center.spawned.status.starting';
  if (s === 'waiting') return 'control_center.spawned.status.waiting';
  if (s === 'idle') return 'control_center.spawned.status.idle';
  if (s === 'dead' || s === 'stopped') return 'control_center.spawned.status.dead';
  return 'control_center.spawned.status.unknown';
}
