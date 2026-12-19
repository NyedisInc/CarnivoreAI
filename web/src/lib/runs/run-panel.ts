import { openModal } from '../modal';
import RunTerminalModal from './RunTerminalModal.svelte';

let current: (() => void) | null = null;

export function openRunTerminal(runId: string): void {
  current?.();
  let mine: (() => void) | null = null;
  void openModal<null, { runId: string; register: (close: () => void) => void }>(RunTerminalModal, {
    runId,
    register: (close) => {
      mine = close;
      current = close;
    },
  }).then(() => {
    if (current === mine) current = null;
  });
}
