import type { RunInfo } from './runs-api';

export const RECENT_RUN_LIMIT = 10;

export function liveRuns(runs: readonly RunInfo[] | null | undefined): RunInfo[] {
  return (runs ?? []).filter((one) => one.outcome === 'running');
}

export function recentRuns(runs: readonly RunInfo[] | null | undefined, limit: number = RECENT_RUN_LIMIT): RunInfo[] {
  return (runs ?? []).filter((one) => one.outcome !== 'running').slice(0, limit);
}

export function runningCount(runs: readonly RunInfo[] | null | undefined): number {
  return liveRuns(runs).length;
}
