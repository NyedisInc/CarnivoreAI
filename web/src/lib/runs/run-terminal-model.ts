import type { RunInfo } from './runs-api';

export type RunPlate = 'loading' | 'live' | 'ended' | 'missing';

export const RUN_SLOT_PREFIX = 'run:';

export function runSlot(runId: string): string {
  return `${RUN_SLOT_PREFIX}${runId}`;
}

export function plateFor(run: RunInfo | null | undefined): RunPlate {
  if (run === null) return 'loading';
  if (run === undefined) return 'missing';
  return run.attachable && run.session_id ? 'live' : 'ended';
}

/* there is nothing */
export function attachKey(run: RunInfo | null | undefined): string {
  return run && run.attachable && run.session_id ? run.session_id : '';
}
