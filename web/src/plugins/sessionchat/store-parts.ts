import { ApiError } from '../sdk';
import type { ListingRow } from '../sdk/sessions.svelte';
import type { ChatApi } from './api';
import type { ChatFeed } from './feed';
import type { SendLedger } from './sends.svelte';
import type { ChatBlock, ChatRow, DeltaFrame, StateAnswer } from './types';

export type ChatPhase = 'loading' | 'ready' | 'error' | 'blocked';

const BLOCK_OF_CODE: Readonly<Record<string, ChatBlock>> = {
  timeline_off: 'off', cplug_disabled: 'off', chat_off: 'off', not_claude: 'codex', remote_host: 'remote',
};
const NO_CONVERSATION_CODES: ReadonlySet<string> = new Set(['not_found', 'transcript_unavailable']);

export function blockOf(error: unknown): ChatBlock | null {
  return error instanceof ApiError && error.code ? BLOCK_OF_CODE[error.code] ?? null : null;
}

export function isNoConversation(error: unknown): boolean {
  return error instanceof ApiError && error.code !== null && NO_CONVERSATION_CODES.has(error.code);
}

export function upsert(rows: readonly ChatRow[], row: ChatRow): ChatRow[] {
  const held = rows.find((one) => one.id === row.id);
  if (!held) return [...rows, row];
  const older = typeof row.updated_at === 'number' && typeof held.updated_at === 'number' && row.updated_at < held.updated_at;
  return older ? rows.slice() : rows.map((one) => (one.id === row.id ? row : one));
}

export interface ChatDeps {
  api: ChatApi;
  feed: ChatFeed;
  row?: (session: string) => ListingRow | undefined;
  sends?: SendLedger;
  jitterMs?: () => number;
}

export interface ChatViewer {
  setVisible(visible: boolean): void;
  release(): void;
}


export const INDEXING_RECHECK_MS = 5000;

/* there is nothing */
export function indexingOf(page: { indexing: { pct: number | null } | null }): number | null {
  const pct = page.indexing?.pct ?? null;
  return pct === null || pct >= 100 ? null : pct;
}

export interface OlderPlace {
  conv: string;
  before: number | null;
}

export function olderPlace(held: OlderPlace | null, conv: string | null, order: readonly string[], turn: number | null, indexing: number | null): OlderPlace | null {
  if (held !== null) return held;
  if (conv === null) return null;
  if (indexing !== null) return { conv, before: turn };
  const at = order.indexOf(conv);
  return at > 0 ? { conv: order[at - 1]!, before: null } : null;
}

export class FrameCounters {
  private epoch: string | null = null;
  private seq = 0;

  adopt(state: StateAnswer, keepNewer: boolean): void {
    const sameEpoch = state.epoch === this.epoch;
    this.epoch = state.epoch;
    this.seq = keepNewer && sameEpoch ? Math.max(this.seq, state.seq) : state.seq;
  }

  judge(frame: DeltaFrame): 'stale' | 'heal' | 'apply' {
    if (frame.epoch !== this.epoch) {
      this.epoch = frame.epoch;
      this.seq = frame.seq;
      return 'heal';
    }
    if (frame.seq <= this.seq) return 'stale';
    const gap = frame.seq !== this.seq + 1;
    this.seq = frame.seq;
    return gap ? 'heal' : 'apply';
  }
}

export class ViewerSet {
  private readonly all = new Set<{ visible: boolean }>();

  anyShown(): boolean {
    return this.all.size === 0 || [...this.all].some((viewer) => viewer.visible);
  }

  add(changed: () => void): ChatViewer {
    const viewer = { visible: false };
    this.all.add(viewer);
    changed();
    return { setVisible: (visible) => { viewer.visible = visible; changed(); }, release: () => { this.all.delete(viewer); changed(); } };
  }
}

export const RESYNC_JITTER_MS = 4000;
export const RESYNC_BACKOFF_MAX_MS = 60_000;

export class ResyncTimer {
  private timer: ReturnType<typeof setTimeout> | null = null;

  soon(run: () => void, failures: number, jitterMs?: () => number): void {
    if (this.timer !== null) return;
    const backoff = failures > 0 ? Math.min(RESYNC_BACKOFF_MAX_MS, 1000 * 2 ** (failures - 1)) : 0;
    const wait = (jitterMs ? jitterMs() : Math.random() * RESYNC_JITTER_MS) + backoff;
    this.timer = setTimeout(() => {
      this.timer = null;
      run();
    }, wait);
  }

  cancel(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  get waiting(): boolean {
    return this.timer !== null;
  }
}

export async function stateWithFallback(api: ChatApi, key: string, uuid: string | null, signal: AbortSignal): Promise<{ state: StateAnswer; key: string }> {
  try {
    return { state: await api.state(key, signal), key };
  } catch (error) {
    if (uuid === null || key === uuid || !(error instanceof ApiError) || error.code !== 'session_not_found') throw error;
    return { state: await api.state(uuid, signal), key: uuid };
  }
}
