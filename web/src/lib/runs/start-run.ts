import { openModal } from '../modal';
import StartRunModal from './StartRunModal.svelte';
import { openRunTerminal } from './run-panel';
import type { RunInfo } from './runs-api';

export async function startRunByHand(): Promise<RunInfo | null> {
  const started = await openModal<RunInfo, Record<string, never>>(StartRunModal);
  if (started) openRunTerminal(started.id);
  return started ?? null;
}
