import type { SessionInfo } from '../api';
import { ASKING } from '../../lib/activity-status';

/* needs a keypress */
const AWAITING_STARTUP = 'awaiting_startup_prompt';

export type KeysState = 'on' | 'question' | 'unknown' | 'elsewhere';

export function keysState(row: SessionInfo | null, primary: boolean): KeysState {
  if (!primary) return 'elsewhere';
  const status = row?.activity_status ?? '';
  if (ASKING.has(status) || row?.startup_gate === AWAITING_STARTUP) return 'question';
  if (status === '' || status === 'unknown') return 'unknown';
  return 'on';
}

interface KeyBarApi {
  element(): HTMLElement | null;
}

export function setKeyBarFace(state: KeysState): () => void {
  const bar = (globalThis as { TerminalKeyBar?: KeyBarApi }).TerminalKeyBar?.element() ?? null;
  if (!bar) return () => {};
  bar.dataset.face = 'chat';
  bar.dataset.keys = state === 'on' ? 'on' : 'off';
  return () => {
    delete bar.dataset.face;
    delete bar.dataset.keys;
  };
}
