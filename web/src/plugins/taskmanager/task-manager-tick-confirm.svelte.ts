import { approveNow } from './task-submit';
import { deleteItem, findItem, itemsOnScreen } from './huddle.svelte';
import { lockReason, tickLockOf } from './review-lock';
import { t } from '../sdk';
import { setNotice } from './ask/ask-notice.svelte';
import { statusOf } from './huddle-status';
import type { HuddleItem } from './huddle-model';

export type ConfirmMode = 'tick' | 'delete' | 'checks' | 'questions';

export const tickConfirm = $state<{ open: boolean; item: HuddleItem | null; mode: ConfirmMode; place: string; presses: number; questions: number; note: string }>({ open: false, item: null, mode: 'tick', place: '', presses: 0, questions: 0, note: '' });

export function uncheckedCount(item: HuddleItem): number {
  return (item.review_checks ?? []).filter((c) => !c.checked).length;
}

export async function tickItem(item: HuddleItem, next: boolean, place = ''): Promise<boolean> {
  const lock = next ? tickLockOf(item, itemsOnScreen()) : null;
  if (lock) {
    setNotice(lockReason(lock, t), item.id);
    return false;
  }
  const unchecked = uncheckedCount(item);
  if (next && (unchecked > 0 || statusOf(item) !== 'review')) {
    tickConfirm.item = item;
    tickConfirm.place = place;
    tickConfirm.mode = unchecked > 0 ? 'checks' : 'tick';
    tickConfirm.note = '';
    tickConfirm.open = true;
    tickConfirm.presses += 1;
    return false;
  }
  return approveNow(item, next, { onOpenQuestions: (count) => askOpenQuestions(item, count, place) });
}

export function askOpenQuestions(item: NonNullable<typeof tickConfirm.item>, count: number, place: string, note = ''): void {
  tickConfirm.item = item;
  tickConfirm.note = note;
  tickConfirm.place = place;
  tickConfirm.mode = 'questions';
  tickConfirm.questions = count;
  tickConfirm.open = true;
  tickConfirm.presses += 1;
}

export function askDelete(item: HuddleItem, place = ''): void {
  tickConfirm.item = item;
  tickConfirm.place = place;
  tickConfirm.mode = 'delete';
  tickConfirm.note = '';
  tickConfirm.open = true;
  tickConfirm.presses += 1;
}

export function closeTickConfirm(): void {
  tickConfirm.open = false;
}

export function askedTaskNow(): HuddleItem | null {
  return tickConfirm.item ? findItem(tickConfirm.item.id) : null;
}

export function dropTickConfirmOf(place: string): void {
  if (tickConfirm.open && tickConfirm.place === place) closeTickConfirm();
}

export async function confirmTick(shown?: number): Promise<boolean> {
  const { item, mode, place, note } = tickConfirm;
  if (item && shown !== undefined && item.id !== shown) return false;
  closeTickConfirm();
  if (!item) return false;
  if (mode === 'delete') return deleteItem(item);
  if (mode === 'questions' && note) return approveWithNote(item, note, { confirmOpenQuestions: true });
  return approveNow(item, true, mode === 'questions' ? { confirmOpenQuestions: true } : { onOpenQuestions: (count) => askOpenQuestions(item, count, place) });
}
