import type { RowAction } from './api';
import type { ChatRow, RowState } from './types';

export type MarkGlyph = 'clock' | 'tick' | 'ticks' | 'warn';
export type MarkTone = 'plain' | 'ok' | 'bad';

export interface DeliveryMark {
  glyph: MarkGlyph;
  tone: MarkTone;
  labelKey: string;
  showsReason: boolean;
}

const MARKS: Readonly<Record<RowState, DeliveryMark>> = {
  queued: { glyph: 'clock', tone: 'plain', labelKey: 'cplug.sessionchat.mark.queued', showsReason: true },
  sending: { glyph: 'clock', tone: 'plain', labelKey: 'cplug.sessionchat.mark.sending', showsReason: false },
  submitted: { glyph: 'tick', tone: 'plain', labelKey: 'cplug.sessionchat.mark.submitted', showsReason: false },
  held_by_claude: { glyph: 'tick', tone: 'plain', labelKey: 'cplug.sessionchat.mark.held_by_claude', showsReason: false },
  delivered: { glyph: 'ticks', tone: 'plain', labelKey: 'cplug.sessionchat.mark.delivered', showsReason: false },
  read: { glyph: 'ticks', tone: 'ok', labelKey: 'cplug.sessionchat.mark.read', showsReason: false },
  answered: { glyph: 'ticks', tone: 'ok', labelKey: 'cplug.sessionchat.mark.answered', showsReason: false },
  returned_to_box: { glyph: 'warn', tone: 'bad', labelKey: 'cplug.sessionchat.mark.returned_to_box', showsReason: true },
  uncertain: { glyph: 'warn', tone: 'bad', labelKey: 'cplug.sessionchat.mark.uncertain', showsReason: true },
  failed: { glyph: 'warn', tone: 'bad', labelKey: 'cplug.sessionchat.mark.failed', showsReason: true },
  superseded: { glyph: 'clock', tone: 'plain', labelKey: 'cplug.sessionchat.mark.superseded', showsReason: true },
};

export const KNOWN_STATES: readonly RowState[] = Object.keys(MARKS) as RowState[];

export function deliveryMark(row: Pick<ChatRow, 'state'> & { reason?: string | null }): DeliveryMark {
  if (isAsking(row)) return ASKING_MARK;
  return MARKS[row.state] ?? { glyph: 'clock', tone: 'plain', labelKey: 'cplug.sessionchat.mark.unknown', showsReason: false };
}

export const REASON_AWAITING_OK = 'waiting_for_your_ok';

const ASKING_MARK: DeliveryMark = { glyph: 'warn', tone: 'bad', labelKey: 'cplug.sessionchat.mark.asking', showsReason: false };

export function isAsking(row: Pick<ChatRow, 'state'> & { reason?: string | null }): boolean {
  return row.state === 'queued' && row.reason === REASON_AWAITING_OK;
}

const REASON_LEFT = 'left_alone';
const REASON_TERMINAL_INPUT = 'waiting_on_terminal_input';

export function rowActions(row: Pick<ChatRow, 'state' | 'offer' | 'reason'>): RowAction[] {
  const actions: RowAction[] = [];
  if (isAsking(row)) actions.push('send-now');
  if (row.state === 'uncertain' && row.offer === 'send_it') actions.push('send-it');
  const leavable = (row.state === 'uncertain' && row.reason !== REASON_LEFT) || row.state === 'submitted' || row.state === 'held_by_claude'
    || (row.state === 'queued' && row.reason === REASON_TERMINAL_INPUT);
  if (leavable) actions.push('leave-it');
  if (row.state === 'uncertain' || row.state === 'failed') actions.push('send-again');
  if (row.state === 'queued' && row.reason) actions.push('drop');
  return actions;
}

export function actionLabelKey(action: RowAction): string {
  return `cplug.sessionchat.action.${action.replace('-', '_')}`;
}

export function reasonWords(reason: string | null, translate: (key: string) => string): string | null {
  if (!reason) return null;
  const code = reason.includes('.') ? reason.slice(reason.lastIndexOf('.') + 1) : reason;
  for (const key of [`session_chat.reason.${code}`, `api.error.${code}`]) {
    const words = translate(key);
    if (words && words !== key) return words;
  }
  return null;
}
