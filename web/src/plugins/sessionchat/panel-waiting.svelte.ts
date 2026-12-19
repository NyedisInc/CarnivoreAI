import { SvelteMap } from 'svelte/reactivity';
import { fetchRowsQuietly, rowAction, type RowAction } from './api';
import { ApiError } from '../sdk';
import { isAsking } from './delivery';
import { signOutCount } from './drafts.svelte';
import { messageOf } from './sends.svelte';
import type { ChatRow } from './types';

export interface DroppedText {
  id: string;
  text: string;
}

const kept = new SvelteMap<string, readonly DroppedText[]>();

export function droppedTexts(sessionUuid: string): readonly DroppedText[] {
  return kept.get(sessionUuid) ?? [];
}

export function keepDropped(sessionUuid: string, row: Pick<ChatRow, 'id' | 'body'>): void {
  const now = kept.get(sessionUuid) ?? [];
  if (now.some((entry) => entry.id === row.id)) return;
  kept.set(sessionUuid, [...now, { id: row.id, text: row.body }]);
}

export function releaseDropped(sessionUuid: string, id: string): void {
  const left = (kept.get(sessionUuid) ?? []).filter((entry) => entry.id !== id);
  if (left.length === 0) kept.delete(sessionUuid);
  else kept.set(sessionUuid, left);
}

export function resetDropped(): void {
  kept.clear();
}

if (typeof globalThis.addEventListener === 'function') globalThis.addEventListener('logged-out', resetDropped);

export interface WaitingApi {
  rows(session: string): Promise<ChatRow[]>;
  action(row: string, action: RowAction): Promise<ChatRow>;
}

const httpWaitingApi: WaitingApi = { rows: (session) => fetchRowsQuietly(session), action: rowAction };

export class WaitingRows {
  rows = $state<ChatRow[]>([]);
  errors = $state<Record<string, string>>({});
  loadFailed = $state(false);
  private loaded = false;
  private disposed = false;
  private generation = 0;

  constructor(private readonly sessionUuid: string, private readonly api: WaitingApi = httpWaitingApi) {}

  async load(): Promise<void> {
    const mine = ++this.generation;
    try {
      const all = await this.api.rows(this.sessionUuid);
      if (this.disposed || mine !== this.generation) return;
      this.rows = all.filter((row) => isAsking(row));
      this.loaded = true;
      this.loadFailed = false;
    } catch {
      if (!this.loaded && !this.disposed && mine === this.generation) this.loadFailed = true;
    }
  }

  async act(id: string, action: Extract<RowAction, 'send-now' | 'drop'>): Promise<void> {
    const before = this.rows.find((row) => row.id === id);
    if (action === 'drop' && before) keepDropped(this.sessionUuid, before);
    const signOuts = signOutCount();
    try {
      const row = await this.api.action(id, action);
      if (action === 'drop' && signOuts === signOutCount()) keepDropped(this.sessionUuid, row);
      this.errors = Object.fromEntries(Object.entries(this.errors).filter(([rowId]) => rowId !== id));
    } catch (error) {
      if (action === 'drop' && error instanceof ApiError && error.status >= 400 && error.status < 500) releaseDropped(this.sessionUuid, id);
      if (!this.disposed) this.errors = { ...this.errors, [id]: messageOf(error) };
    }
    await this.load();
  }

  dispose(): void {
    this.disposed = true;
  }
}
