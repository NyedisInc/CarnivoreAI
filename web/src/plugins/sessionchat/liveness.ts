/* a dialog is open */
import { BLOCKED_ON_OWNER, BUSY } from '../sdk';
import type { ListingRow } from '../sdk/sessions.svelte';
import type { LiveState } from './types';

/* needs a keypress */
const AWAITING_STARTUP = 'awaiting_startup_prompt';
const DEAD = 'dead';

export function liveStateOf(row: ListingRow | undefined, stateAsleep: boolean): LiveState {
  if (!row) return stateAsleep ? 'asleep' : 'unknown';
  const status = row.activity_status ?? '';
  if (status === DEAD) return 'ended';
  if (BLOCKED_ON_OWNER.has(status) || row.startup_gate === AWAITING_STARTUP) return 'waiting';
  if (BUSY.has(status)) return 'working';
  return status === '' ? 'unknown' : 'idle';
}
