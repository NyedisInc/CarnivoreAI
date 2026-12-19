import type { ApprovalItem } from '../../lib/approvals/approvals-model';
import { approvals } from '../../lib/approvals/approvals.svelte';

/* waiting on the owner */
export function waitingItems(): readonly ApprovalItem[] {
  return $state.snapshot(approvals.items) as ApprovalItem[];
}
