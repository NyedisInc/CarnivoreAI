/* the Task Manager */
import { untrack } from 'svelte';
import { noticeLine } from '../ask/ask-notice.svelte';
import { noticeIsOf } from '../notice-owner.svelte';

export const MAX_PEEK_NOTICES = 20;

const byTask = $state<Record<number, string>>({});
const order: number[] = [];

export function peekNoticeOf(id: number): string {
  return byTask[id] ?? '';
}

export function clearPeekNotice(id: number): void {
  delete byTask[id];
  const at = order.indexOf(id);
  if (at !== -1) order.splice(at, 1);
}

function keep(id: number, text: string): void {
  clearPeekNotice(id);
  byTask[id] = text;
  order.push(id);
  while (order.length > MAX_PEEK_NOTICES) clearPeekNotice(order[0] as number);
}

export function replacePeekNotice(id: number, text: string): void {
  keep(id, text);
}

export function trackPeekNotice(id: number): void {
  let seen = untrack(noticeLine);
  $effect(() => {
    const text = noticeLine();
    if (text === '') seen = '';
    else if (text !== seen) {
      seen = text;
      if (noticeIsOf(text, id)) keep(id, text);
    }
  });
}
