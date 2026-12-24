import type { BoardListRow } from './board-model';

export type ReviewMode = 'agent' | 'all';

export interface ReviewAgentContext {
  sessionId: string;
  projectKey: string | null;
  label: string;
}

export interface ReviewToastWire {
  id: string;
  session_id: string;
  notify_type?: string | null;
  kind?: string;
  title?: string | null;
  body?: string | null;
  session_label?: string | null;
  session_name?: string | null;
  created_at?: string | null;
  acknowledged?: boolean;
}

export interface ReviewDrop {
  id: string;
  sessionId: string;
  agentLabel: string;
  title: string;
  body: string;
  createdAt: string;
  acknowledged: boolean;
}

export interface ReviewDropPreview {
  kind: 'image' | 'video' | 'file' | 'link' | 'notice';
  mediaId: string | null;
  mime: string | null;
  bytes: number | null;
  fileName: string | null;
  sourcePath: string | null;
  url: string | null;
  host: string | null;
  linkTitle: string | null;
  mixedScript: boolean;
  caption: string | null;
  thumbUrl: string | null;
  videoUrl: string | null;
  remoteOrigin?: string | null;
}

const STATE_RANK: Readonly<Record<string, number>> = {
  your_turn: 0,
  undelivered: 1,
  live: 2,
  with_claude: 3,
  empty: 4,
  unreadable: 5,
  closed: 6,
};

export function isAgentReviewToast(toast: ReviewToastWire | null | undefined): boolean {
  return Boolean(toast && toast.id && toast.notify_type === 'agent.review');
}

export function fallbackAgentLabel(toast: Pick<ReviewToastWire, 'session_label' | 'session_name' | 'session_id'>): string {
  const label = (toast.session_label ?? '').trim();
  if (label) return label;
  const raw = (toast.session_name ?? '').trim();
  if (raw) return raw.replace(/^(?:carnivore_|cloude_)/, '');
  return (toast.session_id ?? '').trim();
}

export function toReviewDrop(toast: ReviewToastWire, resolveName?: (sessionId: string) => string): ReviewDrop {
  const liveName = resolveName ? resolveName(toast.session_id).trim() : '';
  return {
    id: toast.id,
    sessionId: toast.session_id,
    agentLabel: liveName || fallbackAgentLabel(toast),
    title: (toast.title ?? '').trim(),
    body: (toast.body ?? '').trim(),
    createdAt: toast.created_at ?? '',
    acknowledged: toast.acknowledged === true,
  };
}

export function mergeReviewToasts(
  unacked: readonly ReviewToastWire[],
  history: readonly ReviewToastWire[],
  resolveName?: (sessionId: string) => string,
): ReviewDrop[] {
  const map = new Map<string, ReviewToastWire>();
  for (const row of history) {
    if (isAgentReviewToast(row)) map.set(row.id, row);
  }
  for (const row of unacked) {
    if (isAgentReviewToast(row)) map.set(row.id, row);
  }
  return [...map.values()]
    .map((row) => toReviewDrop(row, resolveName))
    .sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || '') || b.id.localeCompare(a.id));
}

export function boardMatchesAgent(board: BoardListRow, agent: ReviewAgentContext | null): boolean {
  if (!agent || !agent.sessionId) return false;
  if (board.live_session && board.live_session === agent.sessionId) return true;
  if (agent.projectKey && board.project && board.project === agent.projectKey) return true;
  return false;
}

export function isBoardActive(board: BoardListRow): boolean {
  return board.state !== 'closed';
}

export function sortBoards(boards: readonly BoardListRow[]): BoardListRow[] {
  return [...boards].sort((a, b) => {
    const ra = STATE_RANK[a.state ?? 'unreadable'] ?? 5;
    const rb = STATE_RANK[b.state ?? 'unreadable'] ?? 5;
    if (ra !== rb) return ra - rb;
    return (b.last_activity ?? '').localeCompare(a.last_activity ?? '') || a.slug.localeCompare(b.slug);
  });
}

export function filterBoardsForMode(
  boards: readonly BoardListRow[],
  mode: ReviewMode,
  agent: ReviewAgentContext | null,
): { active: BoardListRow[]; closed: BoardListRow[] } {
  const scoped = mode === 'all' ? boards : boards.filter((b) => boardMatchesAgent(b, agent));
  const active: BoardListRow[] = [];
  const closed: BoardListRow[] = [];
  for (const board of scoped) {
    if (isBoardActive(board)) active.push(board);
    else closed.push(board);
  }
  return { active: sortBoards(active), closed: sortBoards(closed) };
}

export function filterDropsForMode(
  drops: readonly ReviewDrop[],
  mode: ReviewMode,
  agent: ReviewAgentContext | null,
): { pending: ReviewDrop[]; reviewed: ReviewDrop[] } {
  const scoped =
    mode === 'all'
      ? drops
      : agent?.sessionId
        ? drops.filter((d) => d.sessionId === agent.sessionId)
        : [];
  const pending: ReviewDrop[] = [];
  const reviewed: ReviewDrop[] = [];
  for (const drop of scoped) {
    if (drop.acknowledged) reviewed.push(drop);
    else pending.push(drop);
  }
  return { pending, reviewed };
}

export function pendingCountForAgent(
  boards: readonly BoardListRow[],
  drops: readonly ReviewDrop[],
  agent: ReviewAgentContext | null,
): number {
  if (!agent || !agent.sessionId) return 0;
  const b = filterBoardsForMode(boards, 'agent', agent).active.length;
  const d = filterDropsForMode(drops, 'agent', agent).pending.length;
  return b + d;
}

export function safeExternalUrl(raw: string | null | undefined): string | null {
  const trimmed = (raw ?? '').trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') return parsed.toString();
    return null;
  } catch {
    return null;
  }
}

export function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function isHtmlPreviewFile(preview: ReviewDropPreview | null | undefined): boolean {
  if (!preview || preview.kind !== 'file' || !preview.mediaId) return false;
  const mime = (preview.mime ?? '').toLowerCase().split(';')[0]?.trim() ?? '';
  if (mime === 'text/html') return true;
  const name = (preview.fileName ?? '').toLowerCase();
  return name.endsWith('.html') || name.endsWith('.htm');
}

const SAFE_TAB_MIMES = new Set([
  'application/pdf',
  'text/plain',
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
]);

export function safeInlineFileMime(preview: ReviewDropPreview | null | undefined): string | null {
  if (!preview || preview.kind !== 'file' || !preview.mediaId) return null;
  if (isHtmlPreviewFile(preview)) return null;
  const mime = (preview.mime ?? '').toLowerCase().split(';')[0]?.trim() ?? '';
  if (SAFE_TAB_MIMES.has(mime)) return mime;
  if (mime.startsWith('text/') && mime !== 'text/html') return 'text/plain; charset=utf-8';
  if (mime === 'application/json') return 'text/plain; charset=utf-8';
  const name = (preview.fileName ?? '').toLowerCase();
  if (name.endsWith('.pdf')) return 'application/pdf';
  if (/\.(?:txt|md|json|csv|log|yml|yaml|toml)$/.test(name)) return 'text/plain; charset=utf-8';
  return null;
}

export function isLongMessage(text: string): boolean {
  if (text.length > 180) return true;
  let breaks = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === '\n') {
      breaks += 1;
      if (breaks >= 3) return true;
    }
  }
  return false;
}
