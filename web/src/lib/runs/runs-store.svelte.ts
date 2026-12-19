import { resource, type Resource } from '../../opscenter/api/poll.svelte';
import { listRuns, type RunInfo } from './runs-api';

export const RUNS_TOPIC = 'runs';
export const RUNS_POLL_MS = 10000;

let current: Resource<RunInfo[]> | null = null;
let refs = 0;

export function acquireRuns(): Resource<RunInfo[]> {
  if (current === null) {
    current = resource<RunInfo[]>(() => listRuns(), {
      intervalMs: RUNS_POLL_MS,
      topics: [RUNS_TOPIC],
      name: 'runs',
      demo: () => [],
    });
  }
  refs += 1;
  return current;
}

export function releaseRuns(): void {
  if (current === null) return;
  refs -= 1;
  if (refs <= 0) {
    current.stop();
    current = null;
    refs = 0;
  }
}

export function currentRuns(): RunInfo[] | null {
  return current?.data ?? null;
}
