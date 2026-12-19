import { authFetch } from '../../opscenter/api/auth.svelte';

export type RunOutcome = 'running' | 'exited' | 'stopped' | 'gone' | 'failed';

export interface RunInfo {
  id: string;
  started_by: string;
  label: string | null;
  command: string;
  working_dir: string;
  computer: string;
  session_id: string | null;
  tmux_name: string | null;
  started_at: number;
  ended_at: number | null;
  exit_code: number | null;
  outcome: RunOutcome;
  output_tail: string;
  attachable: boolean;
  session: unknown;
  closes_at: number | null;
}

export const RUNS_READ_LIMIT = 100;

export async function listRuns(limit: number = RUNS_READ_LIMIT): Promise<RunInfo[]> {
  const body = await authFetch<{ runs: RunInfo[] }>(`/runs?limit=${limit}`);
  return body?.runs ?? [];
}

export function getRun(runId: string): Promise<RunInfo> {
  return authFetch<RunInfo>(`/runs/${encodeURIComponent(runId)}`);
}

export function startRun(command: string, workingDir: string, label: string): Promise<RunInfo> {
  const body: { command: string; working_dir: string; label?: string } = { command, working_dir: workingDir };
  if (label.trim()) body.label = label.trim();
  return authFetch<RunInfo>('/runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export function stopRun(runId: string): Promise<RunInfo> {
  return authFetch<RunInfo>(`/runs/${encodeURIComponent(runId)}/stop`, { method: 'POST' });
}
