import { ApiError, authFetch } from '../../opscenter/api/auth.svelte';
import { subscribe } from '../../opscenter/api/events.svelte';
import { resourcePush } from '../resource-push/boot';
import { t } from '../i18n/index.svelte';
import { runAfterApprove, type AgentActionAnswer } from './after-approve';
import {
  answerBody, APPROVALS_FRAME, refusalReason, type ApprovalItem, type AskAnswerBody, type DialogChoice,
} from './approvals-model';

export const POLL_MS = 30_000;
const COALESCE_MS = 250;

export const approvals = $state<{
  items: ApprovalItem[];
  status: 'idle' | 'ok' | 'error';
  notices: Record<string, string>;
}>({ items: [], status: 'idle', notices: {} });

export function questionPending(): boolean {
  return approvals.items.length > 0;
}

export function noticeKey(item: ApprovalItem): string {
  return item.source === 'dialog' ? `dialog:${item.session_id ?? item.id}` : item.id;
}

function pruneNotices(): void {
  const live = new Set(approvals.items.map(noticeKey));
  const kept = Object.fromEntries(Object.entries(approvals.notices).filter(([key]) => live.has(key)));
  if (Object.keys(kept).length !== Object.keys(approvals.notices).length) approvals.notices = kept;
}

export const inboxFocus = $state<{ session: string | null; seq: number }>({ session: null, seq: 0 });

let started = false;
let pending: ReturnType<typeof setTimeout> | null = null;

let reads = 0;
let landed = 0;
let dropped = 0;
let decisions = 0;

export function decisionCount(): number {
  return decisions;
}

export function noRepeatClicks(node: HTMLElement): { destroy(): void } {
  let first: Element | undefined;
  const ignore = (event: MouseEvent): void => {
    const card = [...node.children].find((child) => child.contains(event.target as Node));
    if (event.detail < 2) first = card;
    else if (card && card !== first) {
      event.preventDefault();
      event.stopPropagation();
    }
  };
  document.addEventListener('click', ignore, true);
  return { destroy: () => document.removeEventListener('click', ignore, true) };
}

export async function refreshApprovals(): Promise<boolean> {
  const mine = ++reads;
  try {
    const body = await authFetch<{ items: ApprovalItem[] }>('/approvals');
    if (mine <= landed) return landed > dropped;
    landed = mine;
    approvals.items = Array.isArray(body.items) ? body.items : [];
    approvals.status = 'ok';
    pruneNotices();
    return true;
  } catch {
    if (mine > landed) approvals.status = 'error';
    return false;
  }
}

function scheduleRefresh(): void {
  if (pending) return;
  pending = setTimeout(() => {
    pending = null;
    void refreshApprovals();
  }, COALESCE_MS);
}

export function startApprovals(): void {
  if (started) return;
  started = true;
  subscribe(APPROVALS_FRAME, () => {
    if (!resourcePush().isLive('approvals')) scheduleRefresh();
  });
  subscribe('events.hello', () => scheduleRefresh());
  void refreshApprovals();
  resourcePush().pushOrPoll(scheduleRefresh, POLL_MS, ['approvals']);
}

function explain(error: unknown): string {
  if (error instanceof ApiError) {
    const reason = refusalReason(error.payload);
    if (reason) {
      const key = `approvals.reason.${reason}`;
      const text = t(key);
      return text === key ? reason : text;
    }
    return error.message;
  }
  return t('approvals.failed');
}

type Decided<T> = { readonly ok: true; readonly value: T } | { readonly ok: false };

function forgetSharedReads(): void {
  (globalThis as { BootFetchDedupe?: { clear(): void } }).BootFetchDedupe?.clear();
}

async function decide(item: ApprovalItem, run: () => Promise<unknown>, waitForNext = false): Promise<boolean> {
  return (await decideFor(item, run, waitForNext)).ok;
}

async function decideFor<T>(item: ApprovalItem, run: () => Promise<T>, waitForNext = false): Promise<Decided<T>> {
  const key = noticeKey(item);
  approvals.notices = Object.fromEntries(Object.entries(approvals.notices).filter(([k]) => k !== key));
  decisions += 1;
  let value: T;
  try {
    value = await run();
  } catch (error) {
    approvals.notices = { ...approvals.notices, [key]: explain(error) };
    forgetSharedReads();
    await refreshApprovals();
    return { ok: false };
  }
  forgetSharedReads();
  if (waitForNext) {
    await refreshApprovals();
  } else {
    landed = dropped = reads;
    approvals.items = approvals.items.filter((other) => other.id !== item.id);
    pruneNotices();
    void refreshApprovals();
  }
  return { ok: true, value };
}

export function answerDialog(item: ApprovalItem, choice: DialogChoice): Promise<boolean> {
  const id = encodeURIComponent(item.session_id ?? '');
  return decide(item, () => authFetch(`/sessions/${id}/dialog/answer`, {
    method: 'POST', body: JSON.stringify(answerBody(item, choice)),
  }), true);
}

export function answerAll(item: ApprovalItem, answers: AskAnswerBody[]): Promise<boolean> {
  const id = encodeURIComponent(item.session_id ?? '');
  return decide(item, () => authFetch(`/sessions/${id}/dialog/answer-all`, {
    method: 'POST', body: JSON.stringify({ questions_fingerprint: item.questions_fingerprint ?? '', answers }),
  }), true);
}

/* the code review modal */
export async function decideAgentAction(item: ApprovalItem, approve: boolean, typed?: string): Promise<boolean> {
  const id = encodeURIComponent(item.id);
  const init: RequestInit = approve && typed !== undefined
    ? { method: 'POST', body: JSON.stringify({ typed }) } : { method: 'POST' };
  const decided = await decideFor(item, () => authFetch<AgentActionAnswer | null>(`/agent-actions/${id}/${approve ? 'approve' : 'deny'}`, init));
  if (decided.ok && approve) runAfterApprove(item, decided.value ?? {});
  return decided.ok;
}

export function replyResponseQuestion(item: ApprovalItem, text: string): Promise<boolean> {
  const id = encodeURIComponent(item.session_id ?? '');
  return decide(item, () => authFetch(`/sessions/${id}/response-question/reply`, {
    method: 'POST', body: JSON.stringify({ fingerprint: item.fingerprint ?? '', text }),
  }));
}

export function dismissResponseQuestion(item: ApprovalItem): Promise<boolean> {
  const id = encodeURIComponent(item.session_id ?? '');
  return decide(item, () => authFetch(`/sessions/${id}/response-question/dismiss`, {
    method: 'POST', body: JSON.stringify({ fingerprint: item.fingerprint ?? '' }),
  }));
}
