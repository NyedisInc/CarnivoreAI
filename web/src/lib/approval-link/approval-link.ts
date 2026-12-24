import { authFetch } from '../../opscenter/api/auth.svelte';
import type { ApprovalDisplay } from '../approvals/approvals-model';

export const LINK_PREFIX = '#approval-link/';

export interface LinkChoice {
  id: string;
  label: string;
  consequence: string;
  recommended: boolean;
  needs_text: boolean;
}

export interface LinkView {
  approval_id: string;
  kind: string | null;
  agent: string | null;
  target?: string | null;
  body?: string;
  cut?: boolean;
  display?: ApprovalDisplay | null;
  project: string | null;
  question: string | null;
  choices: LinkChoice[];
  multi_select: boolean;
  confirm_text: string | null;
}

export function parseToken(hash: string): string | null {
  if (!hash.startsWith(LINK_PREFIX)) return null;
  const token = hash.slice(LINK_PREFIX.length);
  return /^[A-Za-z0-9_-]{16,200}$/.test(token) ? token : null;
}

export function lookup(token: string): Promise<LinkView> {
  return authFetch<LinkView>('/approval-links/lookup', { method: 'POST', body: JSON.stringify({ token }) });
}

export function resolve(token: string, ids: string[], text?: string, typed?: string): Promise<{ resolved: boolean }> {
  const body: Record<string, unknown> = { token, choice_ids: ids };
  if (text) body.text = text;
  if (typed) body.typed = typed;
  return authFetch<{ resolved: boolean }>('/approval-links/resolve', { method: 'POST', body: JSON.stringify(body) });
}
