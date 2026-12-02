import type { ApprovalItem } from './approvals-model';

export interface AgentActionAnswer {
  readonly status?: string;
  readonly reason?: string | null;
  readonly result?: unknown;
}

export type AfterApproveHook = (item: ApprovalItem, answer: AgentActionAnswer) => void;

const hooks = new Map<string, AfterApproveHook>();

export function registerAfterApprove(action: string, hook: AfterApproveHook): () => void {
  hooks.set(action, hook);
  return () => {
    if (hooks.get(action) === hook) hooks.delete(action);
  };
}

export function runAfterApprove(item: ApprovalItem, answer: AgentActionAnswer): boolean {
  const hook = item.action ? hooks.get(item.action) : undefined;
  if (!hook) return false;
  try {
    hook(item, answer);
    return true;
  } catch (failure) {
    console.error('after-approve hook failed', { action: item.action, id: item.id, failure });
    return false;
  }
}
