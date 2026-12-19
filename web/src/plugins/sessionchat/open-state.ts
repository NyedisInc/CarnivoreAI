import { SvelteSet } from 'svelte/reactivity';

export class OpenState {
  readonly steps = new SvelteSet<string>();
  private readonly strips = new Set<string>();
  private readonly closed = new Set<string>();

  stripOpen(ids: readonly string[]): boolean {
    return ids.some((id) => this.strips.has(id));
  }

  shouldOpen(ids: readonly string[]): boolean {
    if (this.stripOpen(ids)) return true;
    return ids.length > 1 && ids.some((id) => this.steps.has(id)) && !ids.some((id) => this.closed.has(id));
  }

  setStrip(ids: readonly string[], open: boolean): void {
    for (const id of ids) {
      if (open) {
        this.strips.add(id);
        this.closed.delete(id);
      } else {
        this.strips.delete(id);
        this.closed.add(id);
      }
    }
  }

  setStep(id: string, open: boolean): void {
    if (open) this.steps.add(id);
    else this.steps.delete(id);
  }
}
