import type { ApprovalItem } from '../sdk';
import { isWholeAsk } from '../sdk';

export type WaitKind = 'ask' | 'card' | 'words';

export interface SessionIds {
  session: string;
  rowId?: string | null;
  tmux?: string | null;
}

export const ASK_ACTIVATION_DELAY_MS = 400;

const ASK_TOOL = 'AskUserQuestion';
const PLAN_TOOL = 'ExitPlanMode';

export function itemFor(items: readonly ApprovalItem[], ids: SessionIds): ApprovalItem | null {
  const mine = new Set([ids.session, ids.rowId ?? ''].filter((id) => id !== ''));
  const tmux = ids.tmux ?? '';
  return items.find((item) => item.source === 'dialog' && (item.host === undefined || item.host === 'local')
    && ((item.session_id !== undefined && mine.has(item.session_id)) || (tmux !== '' && item.tmux_session === tmux) || mine.has(item.tmux_session ?? ''))) ?? null;
}

/* could not be read */
export function waitKind(item: ApprovalItem): WaitKind {
  if (item.kind === 'unreadable') return 'words';
  return isWholeAsk(item) ? 'ask' : 'card';
}

export function cardKey(item: ApprovalItem): string {
  return `${item.session_id ?? ''}|${isWholeAsk(item) ? item.questions_fingerprint : item.id}`;
}

export function pendingTool(item: ApprovalItem): string | null {
  if (item.kind === 'ask_user_question') return ASK_TOOL;
  if (item.kind === 'plan_approval') return PLAN_TOOL;
  if (item.kind === 'permission' && item.summary) {
    const name = /^([^:\s]+):/.exec(item.summary);
    return name ? name[1]! : null;
  }
  return null;
}

const REVIEW_SUBMIT = /^submit answers$/i;
const REVIEW_PAIR = /^(\s*)(\S[^:]*?):\s{2,}(\S.*)$/;
const REVIEW_ROW = /^\s*(?:[^\w\s]\s*)?\d+\.\s/;

export function reviewLines(item: ApprovalItem): string[] {
  const titles = (item.tabs ?? []).map((tab) => tab.title);
  if (item.kind !== 'ask_user_question' || titles.length === 0 || !(item.rows ?? []).some((row) => REVIEW_SUBMIT.test(row.label))) return [];
  const found = new Map<string, string>();
  let open: { header: string; indent: number } | null = null;
  for (const line of (item.body ?? '').split('\n')) {
    const pair = REVIEW_PAIR.exec(line);
    const header = pair ? pair[2]!.trim() : null;
    if (pair && header !== null && titles.includes(header)) {
      if (found.has(header)) return [];
      found.set(header, pair[3]!.trim());
      open = { header, indent: pair[1]!.length };
    } else if (open && line.trim() !== '' && !REVIEW_ROW.test(line) && line.length - line.trimStart().length > open.indent) {
      found.set(open.header, `${found.get(open.header)!} ${line.trim()}`);
    } else open = null;
  }
  if (found.size !== titles.length || !titles.every((title) => found.has(title))) return [];
  return titles.map((title) => `${title}: ${found.get(title)}`);
}

export function withoutSquashed(item: ApprovalItem, lines: readonly string[]): ApprovalItem {
  return lines.length === 0 ? item : { ...item, question: '', tabs: [] };
}
