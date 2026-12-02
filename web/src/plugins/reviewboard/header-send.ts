import { isDraftEmpty, type Draft } from './tray-model';

export type HeaderSendState = 'hidden' | 'disabled' | 'ready' | 'sending';

export interface HeaderSendInput {
  payload: boolean;
  hasLatest: boolean;
  onNewest: boolean;
  draft: Draft | null;
  sending: boolean;
}

export function headerSendState(input: HeaderSendInput): HeaderSendState {
  if (input.payload || !input.hasLatest || !input.onNewest) return 'hidden';
  if (input.sending) return 'sending';
  return isDraftEmpty(input.draft) ? 'disabled' : 'ready';
}
