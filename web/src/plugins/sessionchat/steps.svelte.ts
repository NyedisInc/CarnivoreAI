/* the cache is bounded */
import { SvelteMap, SvelteSet } from 'svelte/reactivity';
import { MAX_STEP_IDS } from './step-types';
import type { StepAnswer, StepDetail, StepsAnswer, StepState, StepSummary, StepUnavailableReason } from './step-types';

const SETTLED: ReadonlySet<StepState> = new Set<StepState>(['done', 'failed']);
const SUMMARY_UNSETTLED: ReadonlySet<StepState> = new Set<StepState>(['running']);

export type StepProgress = Pick<StepSummary, 'state' | 'started' | 'ended'>;

export const LIST_CONCURRENCY = 2;
export const MAX_SUMMARIES = 1500;
export const MAX_DETAILS = 40;

export type MissingReason = StepUnavailableReason | 'no_answer';

export type StepEntry<T> =
  | { status: 'loading'; value: null }
  | { status: 'failed'; value: null }
  | { status: 'missing'; value: null; reason: MissingReason }
  | { status: 'ready'; value: T; at?: number };

export interface StepReaders {
  list(ids: readonly string[], signal: AbortSignal): Promise<StepsAnswer>;
  detail(id: string, signal: AbortSignal): Promise<StepAnswer>;
}

function isNotFound(error: unknown): boolean {
  return typeof error === 'object' && error !== null && (error as { status?: unknown }).status === 404;
}

export class StepCache {
  private readonly summaries = new SvelteMap<string, StepEntry<StepSummary>>();
  private readonly details = new SvelteMap<string, StepEntry<StepDetail>>();
  private readonly reading = new SvelteSet<string>();
  private readonly detailDirty = new Set<string>();
  private queue: string[] = [];
  private refreshQueue: string[] = [];
  private readonly refreshing = new Set<string>();
  private readonly inFlight = new Set<string>();
  private readonly dirty = new Set<string>();
  private recent: ReadonlySet<string> = new Set();
  private tick = 0;
  private running = 0;
  private disposed = false;
  private generation = 0;
  private abort = new AbortController();

  constructor(private readonly readers: StepReaders, private readonly held: () => Iterable<string> = () => []) {}

  summary(id: string): StepEntry<StepSummary> | undefined {
    return this.summaries.get(id);
  }

  detail(id: string): StepEntry<StepDetail> | undefined {
    return this.details.get(id);
  }

  detailView(id: string): StepEntry<StepDetail> | undefined {
    const d = this.details.get(id);
    const s = this.summaries.get(id);
    if (d?.status === 'ready' && s?.status === 'ready' && (s.at ?? 0) > (d.at ?? 0) && s.value.state !== d.value.state && this.reading.has(id)
      && !(SETTLED.has(d.value.state) && !SETTLED.has(s.value.state))) return { status: 'loading', value: null };
    return d;
  }

  progress(id: string): StepProgress | null {
    const s = this.summaries.get(id);
    const d = this.details.get(id);
    const fromSummary = s?.status === 'ready' ? s : null;
    const fromDetail = d?.status === 'ready' ? d : null;
    let pick = fromSummary ?? fromDetail;
    if (fromSummary !== null && fromDetail !== null) {
      const sSettled = SETTLED.has(fromSummary.value.state);
      const dSettled = SETTLED.has(fromDetail.value.state);
      if (sSettled !== dSettled) pick = sSettled ? fromSummary : fromDetail;
      else pick = (fromDetail.at ?? 0) >= (fromSummary.at ?? 0) ? fromDetail : fromSummary;
    }
    return pick === null ? null : { state: pick.value.state, started: pick.value.started, ended: pick.value.ended };
  }

  wantSummaries(ids: readonly string[]): void {
    if (this.disposed) return;
    let added = 0;
    for (const id of ids) {
      if (this.summaries.has(id)) continue;
      this.summaries.set(id, { status: 'loading', value: null });
      this.queue.push(id);
      added += 1;
    }
    if (added > 0) this.evict(this.summaries, MAX_SUMMARIES, this.held);
    this.pump();
  }

  wantDetail(id: string): void {
    if (this.disposed || this.details.has(id)) return;
    this.details.set(id, { status: 'loading', value: null });
    this.evict(this.details, MAX_DETAILS);
    void this.loadDetail(id, this.generation);
  }

  retry(): void {
    const summaries = [...this.summaries].filter(([, entry]) => entry.status === 'failed').map(([id]) => id);
    const details = [...this.details].filter(([, entry]) => entry.status === 'failed').map(([id]) => id);
    for (const id of summaries) this.summaries.delete(id);
    for (const id of details) this.details.delete(id);
    this.wantSummaries(summaries);
    for (const id of details) this.wantDetail(id);
  }

  refreshRunning(newest: readonly string[] = []): void {
    if (this.disposed) return;
    this.recent = new Set(newest);
    for (const [id, entry] of this.details) {
      if (entry.status === 'ready' && this.detailWantsAgain(id, entry.value.state)) void this.loadDetail(id, this.generation);
      else if (entry.status === 'loading' && this.reading.has(id)) this.detailDirty.add(id);
    }
    for (const [id, entry] of this.summaries) {
      if (entry.status === 'ready' && this.wantsAgain(id, entry.value.state)) this.askAgain(id);
      else if (entry.status === 'loading' && this.inFlight.has(id)) this.dirty.add(id);
    }
    this.pump();
  }

  refreshAgentless(): void {
    if (this.disposed) return;
    for (const [id, entry] of this.summaries) {
      if (entry.status === 'ready' && entry.value.kind === 'agent' && entry.value.state === 'running' && !entry.value.agent?.thread) this.askAgain(id);
    }
    this.pump();
  }

  dispose(): void {
    this.disposed = true;
    this.generation += 1;
    this.queue = [];
    this.refreshQueue = [];
    this.abort.abort();
  }

  private pump(): void {
    while (!this.disposed && this.running < LIST_CONCURRENCY && (this.queue.length > 0 || this.refreshQueue.length > 0)) {
      const again = this.queue.length === 0;
      const batch = (again ? this.refreshQueue : this.queue).splice(0, MAX_STEP_IDS);
      const ids = batch.filter((id) => this.summaries.get(id)?.status === (again ? 'ready' : 'loading'));
      if (again) for (const id of batch) if (!ids.includes(id)) this.refreshing.delete(id);
      if (ids.length === 0) continue;
      this.running += 1;
      void this.loadList(ids, this.generation, again);
    }
  }

  private async loadList(ids: string[], generation: number, again: boolean): Promise<void> {
    for (const id of ids) this.inFlight.add(id);
    try {
      const answer = await this.readers.list(ids, this.abort.signal);
      if (generation !== this.generation) return;
      const byId = new Map(answer.steps.map((step) => [step.id, step] as const));
      for (const id of ids) {
        const held = this.summaries.get(id)?.status;
        if (again ? held !== 'ready' : held !== 'loading') continue;
        const step = byId.get(id);
        if (again) {
          if (step?.available) {
            this.summaries.set(id, { status: 'ready', value: step, at: ++this.tick });
            const d = this.details.get(id);
            if (d?.status === 'ready' && d.value.state !== step.state) void this.loadDetail(id, generation);
            else if (d?.status === 'loading' && this.reading.has(id)) this.detailDirty.add(id);
          }
        } else if (step === undefined) this.summaries.set(id, { status: 'missing', value: null, reason: 'no_answer' });
        else if (step.available) this.summaries.set(id, { status: 'ready', value: step, at: ++this.tick });
        else this.summaries.set(id, { status: 'missing', value: null, reason: step.reason });
      }
    } catch (error) {
      if (generation === this.generation) {
        if (!again) for (const id of ids) if (this.summaries.get(id)?.status === 'loading') this.summaries.set(id, { status: 'failed', value: null });
        console.debug('sessionchat.steps_list_failed', error instanceof Error ? error.message : String(error));
      }
    } finally {
      if (generation === this.generation) {
        for (const id of ids) {
          this.inFlight.delete(id);
          if (again) this.refreshing.delete(id);
          const entry = this.summaries.get(id);
          if (this.dirty.delete(id) && entry?.status === 'ready' && this.wantsAgain(id, entry.value.state)) this.askAgain(id);
        }
        this.running -= 1;
        this.pump();
      }
    }
  }

  private async loadDetail(id: string, generation: number): Promise<void> {
    if (this.reading.has(id)) {
      this.detailDirty.add(id);
      return;
    }
    this.reading.add(id);
    try {
      const answer = await this.readers.detail(id, this.abort.signal);
      if (generation !== this.generation || !this.details.has(id)) return;
      if (answer.available) this.details.set(id, { status: 'ready', value: answer, at: ++this.tick });
      else this.details.set(id, { status: 'missing', value: null, reason: answer.reason });
    } catch (error) {
      if (generation !== this.generation || !this.details.has(id)) return;
      if (isNotFound(error)) this.details.set(id, { status: 'missing', value: null, reason: 'other_session' });
      else if (this.details.get(id)?.status !== 'ready' || this.pastTheList(id)) this.details.set(id, { status: 'failed', value: null });
      console.debug('sessionchat.step_detail_failed', error instanceof Error ? error.message : String(error));
    } finally {
      this.reading.delete(id);
      if (this.detailDirty.delete(id) && generation === this.generation && this.details.has(id)) void this.loadDetail(id, generation);
    }
  }

  private pastTheList(id: string): boolean {
    const d = this.details.get(id);
    const s = this.summaries.get(id);
    return d?.status === 'ready' && s?.status === 'ready' && (s.at ?? 0) > (d.at ?? 0) && s.value.state !== d.value.state;
  }

  private detailWantsAgain(id: string, state: StepState): boolean {
    return state === 'running' || (state === 'interrupted' && this.recent.has(id));
  }

  private wantsAgain(id: string, state: StepState): boolean {
    return SUMMARY_UNSETTLED.has(state) || (state === 'interrupted' && this.recent.has(id));
  }

  private askAgain(id: string): void {
    if (this.inFlight.has(id)) this.dirty.add(id);
    else if (!this.refreshing.has(id)) {
      this.refreshing.add(id);
      this.refreshQueue.push(id);
    }
  }

  private evict<T>(map: SvelteMap<string, StepEntry<T>>, max: number, held?: () => Iterable<string>): void {
    if (map.size <= max) return;
    const keep = held === undefined ? null : new Set(held());
    for (const [id, entry] of map) {
      if (map.size <= max) return;
      if (entry.status !== 'loading' && !keep?.has(id)) map.delete(id);
    }
  }
}
