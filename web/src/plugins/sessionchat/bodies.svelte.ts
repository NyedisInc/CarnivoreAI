import { SvelteMap } from 'svelte/reactivity';
import type { BodyAnswer } from './types';

export const BODY_CONCURRENCY = 4;
export const MAX_BODIES = 400;
export const MAX_CHARS = 20_000;

export interface BodyEntry {
  status: 'loading' | 'ready' | 'failed';
  text: string;
  cut: boolean;
  withheld: string | null;
  peer: string | null;
}

export type BodyReader = (eventId: string, signal: AbortSignal) => Promise<BodyAnswer>;

export class BodyCache {
  private readonly entries = new SvelteMap<string, BodyEntry>();
  private readonly queue: string[] = [];
  private running = 0;
  private disposed = false;
  private readonly abort = new AbortController();

  constructor(private readonly read: BodyReader) {}

  get(eventId: string): BodyEntry | undefined {
    return this.entries.get(eventId);
  }

  want(eventIds: readonly string[]): void {
    if (this.disposed) return;
    for (const id of eventIds) {
      if (this.entries.has(id)) continue;
      this.entries.set(id, { status: 'loading', text: '', cut: false, withheld: null, peer: null });
      this.queue.push(id);
    }
    this.evict();
    this.pump();
  }

  retryFailed(): void {
    const failed = [...this.entries].filter(([, entry]) => entry.status === 'failed').map(([id]) => id);
    for (const id of failed) this.entries.delete(id);
    this.want(failed);
  }

  forget(eventIds: Iterable<string>): void {
    for (const id of eventIds) this.entries.delete(id);
  }

  dispose(): void {
    this.disposed = true;
    this.queue.length = 0;
    this.abort.abort();
  }

  private pump(): void {
    while (!this.disposed && this.running < BODY_CONCURRENCY && this.queue.length > 0) {
      const id = this.queue.pop() as string;
      if (this.entries.get(id)?.status !== 'loading') continue;
      this.running += 1;
      void this.load(id);
    }
  }

  private async load(id: string): Promise<void> {
    try {
      const answer = await this.read(id, this.abort.signal);
      if (this.disposed || !this.entries.has(id)) return;
      const body = answer.body ?? '';
      const text = body.length > MAX_CHARS ? body.slice(0, MAX_CHARS) : body;
      this.entries.set(id, { status: 'ready', text, cut: answer.truncated || body.length > MAX_CHARS, withheld: answer.withheld, peer: answer.crosstalk?.from ?? null });
    } catch {
      if (!this.disposed && this.entries.has(id)) this.entries.set(id, { status: 'failed', text: '', cut: false, withheld: null, peer: null });
    } finally {
      this.running -= 1;
      this.pump();
    }
  }

  private evict(): void {
    while (this.entries.size > MAX_BODIES) {
      const oldest = this.entries.keys().next().value as string;
      this.entries.delete(oldest);
    }
  }
}
