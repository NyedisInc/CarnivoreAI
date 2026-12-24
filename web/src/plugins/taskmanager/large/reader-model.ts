import { isSystemLine, type TaskMessage } from './task-bridge';

export interface ActivitySource {
  created_at?: number;
  thread: readonly TaskMessage[];
}

export interface CountSource extends ActivitySource {
  thread_count?: number;
  blockers?: readonly unknown[];
}

export const DAY_S = 86_400;
export const ACTIVITY_DAYS = 14;

export interface ThreadLine {
  text: string;
  at: number;
  message: number;
}

export interface LineageMove {
  id: number;
  at: number;
  from: string | null;
  to: string | null;
  by: string;
  detail?: string | null;
}

export interface ActorEntry {
  op: string;
  actor_key: string;
  actor_session_id: string;
  cross_project: boolean;
  at: number;
}

export interface WaitEntry {
  id: number;
  kind: string;
  waiting_on: string;
  status: string;
  set_by: string;
  set_at: number;
  expect_by: number;
  deadline: number;
  ended_at: number | null;
  ended_note: string;
}

export interface BlockerEntry {
  id: number;
  kind: string;
  text: string;
  created_by: string;
  created_at: number;
  cleared_by: string | null;
  cleared_at: number | null;
}

const PROOF = /\b(tests?|passed|passes|failing|failed|green|red-first|reviewed|review (?:passed|sent|found)|verified|proof|dry run|smoke|measured|timed|checked)\b/i;
const LIVE = /\b(is live|now live|is on your app|on your app now|went live|installed on your app|install (?:went|ran) (?:in|fine|clean))\b/i;
const HEDGE = /\b(not|no|nothing|yet|isn't|isnt|won't|wont|will|until|once|after|when|before|planned|if)\b/i;
const SHA = /(?:`([0-9a-f]{7,12})`|\bcommits?:?\**\s*`?([0-9a-f]{7,12})\b|\b(?:landed|pushed) (?:as|at) `?([0-9a-f]{7,12})\b)/gi;
const VERSION = /\b(v?1\.\d{1,2}\.\d{1,2}(?:\s?r\d+)?)\b/g;
const BUILD_WORDS = /\b(build|version|install(?:ed)?|release|live)\b/i;
const PROOF_MAX = 260;
const PROOF_MIN = 12;

function agentPosts(thread: readonly TaskMessage[]): TaskMessage[] {
  return thread.filter((m) => m.author !== 'joe' && !isSystemLine(m) && (m.kind === 'info' || m.kind === 'answer'));
}

function linesOf(text: string): string[] {
  return text.split('\n').map((l) => l.replace(/^\s*(?:[-*]|\d+\.)\s*/, '').trim());
}

export function proofLines(thread: readonly TaskMessage[]): ThreadLine[] {
  const out: ThreadLine[] = [];
  for (const m of agentPosts(thread)) {
    for (const line of linesOf(m.text)) {
      if (line.length > PROOF_MIN && PROOF.test(line) && !line.startsWith('|')) out.push({ text: line.replace(/[*`]/g, '').slice(0, PROOF_MAX), at: m.created_at, message: m.id });
    }
  }
  return out;
}

export function commitsOf(thread: readonly TaskMessage[]): Array<{ sha: string; at: number; message: number }> {
  const out: Array<{ sha: string; at: number; message: number }> = [];
  for (const m of agentPosts(thread)) {
    for (const hit of m.text.matchAll(SHA)) {
      const sha = hit[1] ?? hit[2] ?? hit[3] ?? '';
      if (/[a-f]/.test(sha) && /\d/.test(sha) && !out.some((c) => c.sha === sha)) out.push({ sha, at: m.created_at, message: m.id });
    }
  }
  return out;
}

export function buildsOf(thread: readonly TaskMessage[]): string[] {
  const out: string[] = [];
  for (const m of agentPosts(thread)) {
    for (const line of linesOf(m.text)) {
      if (!BUILD_WORDS.test(line)) continue;
      for (const hit of line.matchAll(VERSION)) if (hit[1] && !out.includes(hit[1])) out.push(hit[1]);
    }
  }
  return out;
}

export function wentLiveOf(thread: readonly TaskMessage[]): ThreadLine | null {
  for (const m of agentPosts(thread)) {
    for (const line of linesOf(m.text)) {
      if (LIVE.test(line) && !HEDGE.test(line) && !line.startsWith('|') && !/staging/i.test(line)) return { text: line.replace(/[*`]/g, '').slice(0, PROOF_MAX), at: m.created_at, message: m.id };
    }
  }
  return null;
}

export function firstLine(text: string): string {
  const bold = /\*\*(.+?)\*\*/.exec(text);
  return (bold?.[1] ?? text.split('\n').find((l) => l.trim()) ?? '').replace(/[*`]/g, '').slice(0, 240);
}

export function latestProgress(thread: readonly TaskMessage[]): ThreadLine | null {
  const posts = agentPosts(thread);
  const last = posts[posts.length - 1];
  return last ? { text: firstLine(last.text), at: last.created_at, message: last.id } : null;
}

export function lastActivity(item: ActivitySource, lineage: readonly LineageMove[]): number {
  const stamps = [item.created_at ?? 0, ...item.thread.map((m) => m.created_at), ...lineage.map((l) => l.at)];
  return Math.max(0, ...stamps);
}

export function activityBuckets(item: ActivitySource, lineage: readonly LineageMove[], now: number, days = ACTIVITY_DAYS): number[] {
  const out = Array.from({ length: days }, () => 0);
  for (const at of [...item.thread.map((m) => m.created_at), ...lineage.map((l) => l.at)]) {
    const back = Math.floor((now - at) / DAY_S);
    if (back >= 0 && back < days) out[days - 1 - back] = (out[days - 1 - back] ?? 0) + 1;
  }
  return out;
}

export interface AttachEntry {
  kind: 'board' | 'file' | 'artifact';
  name: string;
  message: number;
  at: number;
}

export function attachEntries(thread: readonly TaskMessage[]): AttachEntry[] {
  const out: AttachEntry[] = [];
  for (const m of thread) {
    if (m.board) out.push({ kind: 'board', name: m.board.title || m.board.slug, message: m.id, at: m.created_at });
    for (const f of m.files ?? []) out.push({ kind: 'file', name: f.name, message: m.id, at: m.created_at });
    if (m.artifact) out.push({ kind: 'artifact', name: m.artifact.title, message: m.id, at: m.created_at });
  }
  return out.reverse();
}

export function liveWaits(waits: readonly WaitEntry[]): number {
  return waits.filter((w) => w.status === 'active' || w.status === 'escalated').length;
}

export function writerCounts(thread: ReadonlyArray<TaskMessage & { author_key?: string }>, actors: readonly ActorEntry[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const m of thread) if (m.author_key && m.author !== 'joe') counts.set(m.author_key, (counts.get(m.author_key) ?? 0) + 1);
  for (const a of actors) if (a.actor_key) counts.set(a.actor_key, (counts.get(a.actor_key) ?? 0) + 1);
  return counts;
}

export function sessionCount(owner: string, tagged: string, writers: ReadonlyMap<string, number>): number {
  return new Set([owner, tagged, ...writers.keys()].filter(Boolean)).size;
}

export function tabCounts(src: {
  item: CountSource; lineage: readonly LineageMove[]; actors: readonly ActorEntry[]; waits: readonly WaitEntry[]; subtasks: number; sessions: number;
}): Record<string, number> {
  const thread = src.item.thread;
  return {
    discussion: src.item.thread_count ?? thread.length,
    proof: proofLines(thread).length,
    blockers: liveWaits(src.waits) + (src.item.blockers?.length ?? 0) + src.subtasks,
    attach: attachEntries(thread).length,
    sessions: src.sessions,
    history: src.lineage.length + src.actors.length,
  };
}

export interface ReaderFactValues {
  state: string;
  owner: string;
  project: string;
  wait: string;
  next: string;
  boards: string;
  opened: string;
  issueNumber: string | null;
  issueUrl: string;
  activity: string;
}

export function dayWords(seconds: number, locale?: string): string {
  return seconds > 0 ? new Date(seconds * 1000).toLocaleDateString(locale, { month: 'short', day: 'numeric' }) : '';
}
