import { SvelteMap } from 'svelte/reactivity';
import { ApiError, newClientId, t } from '../sdk';
import type { ChatApi } from './api';
import { drafts as pageDrafts, type Drafts } from './drafts.svelte';
import type { ChatRow } from './types';

export const MAX_ATTEMPTS = 4;
export const RETRY_BASE_MS = 1000;
export const AUTO_RETRY_MS = 60_000;

export type SendResult = { ok: true } | { ok: false; message: string };

export type SendPhase = 'sending' | 'stalled';

export interface PendingSend {
  readonly id: string;
  readonly text: string;
  phase: SendPhase;
  message: string;
  restored: boolean;
  unanswered: boolean;
  sentAt: number;
}

export interface SendDeps {
  drafts: Drafts;
  newId: () => string;
  wait: (ms: number) => Promise<void>;
  jitter: () => number;
  now?: () => number;
}

const realDeps = (): SendDeps => ({
  drafts: pageDrafts, newId: newClientId, wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)), jitter: Math.random,
});

function isRefusal(error: unknown): boolean {
  return error instanceof ApiError && error.status >= 400 && error.status < 500;
}

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export class SendLedger {
  private readonly pending = new SvelteMap<string, PendingSend>();
  private readonly listeners = new Map<string, Set<(row: ChatRow) => void>>();
  private dedupes = false;
  private changes = $state(0);

  constructor(private readonly deps: SendDeps = realDeps()) {}

  private fresh(at: number | undefined): boolean {
    const now = (this.deps.now ?? Date.now)();
    return typeof at === 'number' && Number.isFinite(at) && at <= now && now - at <= AUTO_RETRY_MS;
  }

  get(session: string): PendingSend | undefined {
    void this.changes;
    return this.pending.get(session);
  }

  subscribe(session: string, handler: (row: ChatRow) => void): () => void {
    const set = this.listeners.get(session) ?? new Set();
    set.add(handler);
    this.listeners.set(session, set);
    return () => set.delete(handler);
  }

  async submit(session: string, api: ChatApi, text: string): Promise<SendResult> {
    if (this.pending.has(session)) return { ok: false, message: t('cplug.sessionchat.composer.busy') };
    if (this.deps.drafts.sentOf(session)) {
      this.restore(session);
      const taken = this.pending.get(session);
      if (taken) {
        taken.restored = false;
        this.changes += 1;
        return { ok: false, message: taken.message };
      }
    }
    const sentAt = (this.deps.now ?? Date.now)();
    const entry: PendingSend = { id: this.deps.newId(), text, phase: 'sending', message: '', restored: false, unanswered: false, sentAt };
    this.pending.set(session, entry);
    this.deps.drafts.setSent(session, { id: entry.id, text, at: sentAt, stopped: false });
    return this.run(session, api, entry);
  }

  async retry(session: string, api: ChatApi): Promise<SendResult> {
    const entry = this.pending.get(session);
    if (!entry || entry.phase === 'sending') return { ok: false, message: t('cplug.sessionchat.composer.busy') };
    entry.phase = 'sending';
    entry.restored = false;
    this.changes += 1;
    return this.run(session, api, entry);
  }

  discard(session: string): void {
    const entry = this.pending.get(session);
    if (!entry || entry.phase === 'sending') return;
    this.drop(session, entry);
  }

  restore(session: string): void {
    const record = this.deps.drafts.sentOf(session);
    if (!record || this.pending.has(session)) return;
    const mayRetry = record.stopped !== true && this.fresh(record.at);
    const words = mayRetry ? 'stalled' : record.stopped === true ? 'unsure' : 'old';
    this.pending.set(session, { id: record.id, text: record.text, phase: 'stalled', message: t(`cplug.sessionchat.composer.${words}`), restored: mayRetry,
      unanswered: true, sentAt: record.at ?? 0 });
  }

  noteRows(session: string, api: ChatApi, rows: readonly ChatRow[]): void {
    if (rows.some((row) => 'client_id' in row)) this.dedupes = true;
    const entry = this.pending.get(session);
    if (!entry) return;
    const found = rows.find((row) => row.client_id === entry.id);
    if (found) this.settle(session, entry, found);
    else if (entry.phase === 'stalled' && entry.restored && this.dedupes && this.fresh(entry.sentAt)) void this.retry(session, api);
    else entry.restored = false;
  }

  reset(): void {
    this.pending.clear();
    this.listeners.clear();
    this.dedupes = false;
  }

  private async run(session: string, api: ChatApi, entry: PendingSend): Promise<SendResult> {
    for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt += 1) {
      try {
        const row = await api.send(session, entry.text, entry.id);
        if ('client_id' in row) this.dedupes = true;
        this.settle(session, entry, row);
        return { ok: true };
      } catch (error) {
        if (isRefusal(error) && !entry.unanswered) {
          this.drop(session, entry);
          return { ok: false, message: messageOf(error) };
        }
        entry.unanswered = true;
        if (isRefusal(error)) break;
        if (!this.dedupes || attempt === MAX_ATTEMPTS) break;
        await this.deps.wait(RETRY_BASE_MS * 2 ** (attempt - 1) * (1 + this.deps.jitter()));
        if (this.pending.get(session) !== entry) return { ok: true };
      }
    }
    return this.stop(session, entry);
  }

  private stop(session: string, entry: PendingSend): SendResult {
    entry.phase = 'stalled';
    entry.message = t(this.dedupes ? 'cplug.sessionchat.composer.stalled' : 'cplug.sessionchat.composer.unsure');
    this.changes += 1;
    if (this.pending.get(session) === entry) this.deps.drafts.setSent(session, { id: entry.id, text: entry.text, at: entry.sentAt, stopped: true, diverged: this.deps.drafts.sentOf(session)?.diverged });
    return { ok: false, message: entry.message };
  }

  private settle(session: string, entry: PendingSend, row: ChatRow): void {
    if (this.pending.get(session) === entry) {
      const diverged = this.deps.drafts.sentOf(session)?.diverged === true;
      this.drop(session, entry);
      this.takeOut(session, entry.text, diverged);
    }
    for (const handler of [...(this.listeners.get(session) ?? [])]) handler(row);
  }

  private drop(session: string, entry: PendingSend): void {
    if (this.pending.get(session) === entry) this.pending.delete(session);
    if (this.deps.drafts.sentOf(session)?.id === entry.id) this.deps.drafts.setSent(session, null);
  }

  private takeOut(session: string, sent: string, diverged: boolean): void {
    const now = this.deps.drafts.get(session);
    if (now === sent) this.deps.drafts.set(session, '');
    else if (!diverged && now.startsWith(sent)) this.deps.drafts.set(session, now.slice(sent.length).replace(/^\s+/, ''));
  }
}

export const sends = new SendLedger();

if (typeof globalThis.addEventListener === 'function') globalThis.addEventListener('logged-out', () => sends.reset());
