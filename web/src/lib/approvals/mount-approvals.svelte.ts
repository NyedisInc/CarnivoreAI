import { tick } from 'svelte';
import { mountPanel, unmountPanel } from '../mount';
import { hostDocument, hostWindow } from '../sessions/env';
import QuestionModal from './QuestionModal.svelte';
import { approvals, decisionCount, inboxFocus, refreshApprovals, startApprovals } from './approvals.svelte';
import { t } from '../i18n/index.svelte';
import { switchTiming } from '../switch-timing';
import type { ApprovalItem } from './approvals-model';
import { toastSurface } from '../toast-surface';
import { isWaiting, openWaiting } from './waiting';

export const APPROVALS_PANEL_ID = 'approvals-panel';

let panelOpen = false;

export function closePanel(): void {
  unmountPanel(APPROVALS_PANEL_ID);
  hostDocument()?.getElementById?.(APPROVALS_PANEL_ID)?.remove?.();
  panelOpen = false;
  inboxFocus.session = null;
}

export function jumpToApproval(item: ApprovalItem): void {
  if (isWaiting(item)) {
    closePanel();
    openWaiting(item);
    return;
  }
  const nav = (hostWindow() as { ToastNavigate?: { go(toast: { session_id?: string }): Promise<boolean> } } | null)?.ToastNavigate;
  if (item.session_id && nav) void nav.go({ session_id: item.session_id });
  closePanel();
}

function openPanel(): void {
  if (panelOpen) return;
  const doc = hostDocument();
  if (!doc?.body) return;
  let host = doc.getElementById(APPROVALS_PANEL_ID);
  if (!host) {
    host = doc.createElement('div');
    host.id = APPROVALS_PANEL_ID;
    doc.body.appendChild(host);
  }
  panelOpen = mountPanel(APPROVALS_PANEL_ID, QuestionModal as never, { onClose: () => closePanel(), onJump: jumpToApproval } as never) !== null;
}

/* the list could not be read */
export type OpenApprovalOutcome = 'opened' | 'gone' | 'superseded' | 'unknown';

let clicks = 0;

const GONE_CARD_KIND = 'ApprovalGone';
const GONE_CARD_MS = 5000;

function sayAlreadyAnswered(): void {
  const host = hostWindow();
  const surface = host ? toastSurface(host) : null;
  if (!surface) return;
  const id = `approval-gone:${Date.now()}:${Math.random().toString(16).slice(2, 8)}`;
  surface.add({
    id, session_id: null, kind: GONE_CARD_KIND, title: t('approvals.already_answered'), body: '',
    session_label: t('approvals.toast.surface'), local: true,
  });
  setTimeout(() => surface.dismiss?.(id), GONE_CARD_MS);
}

type ListedRow = { id?: string; session?: { id?: string }; provisional?: boolean; activity_status?: string; startup_gate?: string };
type ListingSurface = { listSessions?(options: { saved(rows: ListedRow[]): boolean }): Promise<unknown> };

/* waiting on the owner */
async function sessionStillWaits(sessionId: string): Promise<boolean> {
  try {
    const find = (rows: ListedRow[]): ListedRow | undefined => rows.find((r) => (r?.session?.id ?? r?.id) === sessionId);
    const rows = await (hostWindow() as { API?: ListingSurface } | null)?.API?.listSessions?.({ saved: (held) => !!find(held) });
    if (!Array.isArray(rows)) return true;
    const row = find(rows);
    return !!row && (row.provisional === true || row.activity_status === 'question' || row.startup_gate === 'awaiting_startup_prompt');
  } catch {
    return true;
  }
}

async function confirmHeld(sessionId: string, seq: number): Promise<void> {
  const answered = decisionCount();
  await refreshApprovals();
  if (inboxFocus.seq !== seq || approvals.status !== 'ok' || decisionCount() !== answered) return;
  if (approvals.items.some((item) => item.session_id === sessionId)) {
    if (panelOpen && inboxFocus.session === sessionId) inboxFocus.seq += 1;
    return;
  }
  if (panelOpen) {
    if (inboxFocus.session !== sessionId) return;
    closePanel();
  } else if (approvals.items.length > 0) return;
  sayAlreadyAnswered();
}

/* cannot be read */
export async function openApprovalFor(sessionId: string): Promise<OpenApprovalOutcome> {
  const clicked = performance.now();
  const mine = ++clicks;
  startApprovals();
  const waits = (): boolean => approvals.items.some((item) => item.session_id === sessionId);
  const held = approvals.status === 'ok' && !sessionId.startsWith('remote:') && waits();
  if (!held) {
    if (!(await refreshApprovals())) await refreshApprovals();
    if (mine !== clicks) return 'superseded';
    if (approvals.status !== 'ok') return 'unknown';
    if (!waits()) {
      const stillWaits = await sessionStillWaits(sessionId);
      if (mine !== clicks) return 'superseded';
      if (stillWaits) return 'unknown';
      sayAlreadyAnswered();
      return 'gone';
    }
  }
  inboxFocus.session = sessionId;
  inboxFocus.seq += 1;
  openPanel();
  if (!panelOpen) {
    inboxFocus.session = null;
    return 'unknown';
  }
  void tick().then(() => switchTiming()?.opened('question_card', clicked));
  if (held) void confirmHeld(sessionId, inboxFocus.seq);
  return 'opened';
}

async function openApprovalOrSession(sessionId: string): Promise<void> {
  let outcome: OpenApprovalOutcome = 'unknown';
  try {
    outcome = await openApprovalFor(sessionId);
  } catch {
  }
  if (outcome !== 'unknown') return;
  const nav = (hostWindow() as { ToastNavigate?: { go(toast: { session_id?: string }): Promise<boolean> } } | null)?.ToastNavigate;
  if (nav) void nav.go({ session_id: sessionId });
}

export const OPEN_APPROVAL_MESSAGE = 'carnivore.open-approval';
export const OPEN_APPROVAL_PARAM = 'approvals';

export function wireAskOpeners(): void {
  const win = hostWindow();
  if (!win || (win as { __askOpenersWired?: boolean }).__askOpenersWired) return;
  (win as { __askOpenersWired?: boolean }).__askOpenersWired = true;
  const handle = (data: unknown): void => {
    const msg = data as { type?: unknown; session_id?: unknown } | null;
    if (msg && msg.type === OPEN_APPROVAL_MESSAGE && typeof msg.session_id === 'string' && msg.session_id) {
      void openApprovalOrSession(msg.session_id);
    }
  };
  win.addEventListener('message', (event: MessageEvent) => {
    if (event.source === win && event.origin === win.location.origin) handle(event.data);
  });
  win.navigator?.serviceWorker?.addEventListener?.('message', (event: MessageEvent) => handle(event.data));
  try {
    const url = new URL(win.location.href);
    const sid = url.searchParams.get(OPEN_APPROVAL_PARAM);
    if (sid) {
      url.searchParams.delete(OPEN_APPROVAL_PARAM);
      win.history.replaceState(null, '', url.pathname + url.search + url.hash);
      void openApprovalOrSession(sid);
    }
  } catch {
  }
}
