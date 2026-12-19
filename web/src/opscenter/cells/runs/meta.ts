import { metaFor } from '../../engine/meta';
import { runningCount } from '../../../lib/runs/runs-summary';
import { currentRuns } from '../../../lib/runs/runs-store.svelte';

export const meta = metaFor('runs');

export function titleCount(): number | null {
  const list = currentRuns();
  return list === null ? null : runningCount(list);
}

export function phoneTotal(): number | null {
  return titleCount();
}
