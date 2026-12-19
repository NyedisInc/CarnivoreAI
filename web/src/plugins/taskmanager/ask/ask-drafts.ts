/* the Task Manager */
import type { AskValues } from './ask-model';

export interface AskDraft {
  values: AskValues;
  extra: string;
}

export const MAX_ASK_DRAFTS = 20;

const drafts = new Map<number, AskDraft>();

export function readAskDraft(messageId: number): AskDraft | null {
  const found = drafts.get(messageId);
  return found ? { values: structuredClone(found.values), extra: found.extra } : null;
}

export function saveAskDraft(messageId: number, draft: AskDraft): void {
  drafts.delete(messageId);
  if (Object.keys(draft.values).length === 0 && draft.extra === '') return;
  drafts.set(messageId, { values: structuredClone(draft.values), extra: draft.extra });
  while (drafts.size > MAX_ASK_DRAFTS) drafts.delete(drafts.keys().next().value as number);
}

export function dropAskDraft(messageId: number): void {
  drafts.delete(messageId);
}

export function askDraftIds(): number[] {
  return [...drafts.keys()];
}
