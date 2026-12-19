/* the Task Manager */
import { SvelteMap } from 'svelte/reactivity';
import { fetchItemWords, type ItemWords } from './api';
import { itemWords } from './deliveries';

export const MAX_TITLES = 200;
export const MAX_OPEN_READS = 3;

export class ItemTitles {
  private readonly known = new SvelteMap<number, string | null>();
  private readonly queue: number[] = [];
  private open = 0;

  constructor(private readonly read: (itemId: number) => Promise<ItemWords> = fetchItemWords) {}

  title(itemId: number | null): string | null {
    return itemId === null ? null : (this.known.get(itemId) ?? null);
  }

  want(itemId: number): void {
    if (this.known.has(itemId) || this.queue.includes(itemId)) return;
    this.queue.push(itemId);
    this.pump();
  }

  reset(): void {
    this.known.clear();
    this.queue.length = 0;
  }

  private pump(): void {
    while (this.open < MAX_OPEN_READS && this.queue.length > 0) {
      const id = this.queue.shift()!;
      this.open += 1;
      this.known.set(id, null);
      void this.read(id).then((words) => this.keep(id, itemWords(words)), () => this.keep(id, null)).finally(() => { this.open -= 1; this.pump(); });
    }
  }

  private keep(id: number, words: string | null): void {
    this.known.set(id, words);
    while (this.known.size > MAX_TITLES) this.known.delete(this.known.keys().next().value!);
  }
}

export const itemTitles = new ItemTitles();
