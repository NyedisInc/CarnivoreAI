/* the plugins page */
import { approvals } from './approvals.svelte';
import type { ApprovalItem } from './approvals-model';

export type WaitingOpener = (target: string) => boolean;

const openers: WaitingOpener[] = [];

export const WAITING_SOURCE = 'waiting';

export function isWaiting(item: ApprovalItem): boolean {
  return item.source === WAITING_SOURCE;
}

export function waitingTarget(item: ApprovalItem): string | null {
  const target = item.target?.trim() ?? '';
  return isWaiting(item) && target.startsWith('#') && target.length > 1 ? target : null;
}

export function goToFragment(target: string, win: Window | null = typeof window !== 'undefined' ? window : null): void {
  if (!win) return;
  if (win.location.hash === target) win.dispatchEvent(new HashChangeEvent('hashchange'));
  else win.location.hash = target;
}

export function registerWaitingOpener(opener: WaitingOpener): () => void {
  if (!openers.includes(opener)) openers.push(opener);
  return () => {
    const at = openers.indexOf(opener);
    if (at >= 0) openers.splice(at, 1);
  };
}

export function openWaitingTarget(target: string): void {
  if (openers.some((open) => open(target))) return;
  goToFragment(target);
}

export function openWaiting(item: ApprovalItem): boolean {
  const target = waitingTarget(item);
  if (!target) return false;
  openWaitingTarget(target);
  return true;
}

export function goToSoleWaiting(items: readonly ApprovalItem[] = approvals.items): boolean {
  const only = items.length === 1 ? items[0] : undefined;
  return only !== undefined && isWaiting(only) && openWaiting(only);
}
