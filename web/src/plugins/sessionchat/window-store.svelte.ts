import { BodyCache } from './bodies.svelte';
import { isFeatureTopic } from './feed';
import { mergeEvents, offsetOfCursor, trimBack, trimFront } from './events';
import { newestRun } from './model';
import { messageOf } from './sends.svelte';
import { StepCache, type StepProgress } from './steps.svelte';
import { blockOf, FrameCounters, ResyncTimer, stateWithFallback, ViewerSet, type ChatDeps, type ChatPhase, type ChatViewer } from './store-parts';
import type { FirstWindow } from './window-source';
import type { WindowPolicy } from './window-policy';
import type { ChatBlock, DeltaFrame, EventsPage, LiveState, StateAnswer, TimelineEvent, ToolRun } from './types';

const MAX_FORWARD_PAGES = 6;
const FORWARD_LIMIT = 500;
const NEWEST_RUN_IDS = 100;

export class WindowStore<T, F extends FirstWindow<T> = FirstWindow<T>> {
  phase = $state<ChatPhase>('loading');
  error = $state('');
  block = $state<ChatBlock | null>(null);
  events = $state.raw<TimelineEvent[]>([]);
  hasOlder = $state(false);
  loadingOlder = $state(false);
  capped = $state(false);
  shown = $state(true);
  readonly bodies: BodyCache;
  readonly steps: StepCache;

  private keyHeld: string;
  private uuidHeld: string | null = null;
  private readonly counters = new FrameCounters();
  private cursor: string | null = null;
  private offsetHeld = 0;
  private olderAt: T | null = null;
  private started = false;
  private disposed = false;
  private loadRun = 0;
  private loading = false;
  private reading = false;
  private readAgain = false;
  private missed = false;
  private failures = 0;
  private readonly stops: Array<() => void> = [];
  private readonly abort = new AbortController();
  private readonly viewers = new ViewerSet();
  private readonly resync = new ResyncTimer();

  constructor(readonly session: string, private readonly deps: ChatDeps, private readonly policy: WindowPolicy<T, F>) {
    this.keyHeld = session;
    policy.attach(this);
    this.bodies = new BodyCache((id, signal) => this.deps.api.body(this.keyHeld, id, signal));
    this.steps = new StepCache({
      list: (ids, signal) => this.deps.api.steps(this.keyHeld, ids, true, signal), detail: (id, signal) => this.deps.api.step(this.keyHeld, id, true, signal),
    }, () => this.events.filter((event) => event.kind === 'tool_call').map((event) => event.id));
  }

  private get source(): WindowPolicy<T, F>['source'] {
    return this.policy.source;
  }

  get key(): string {
    return this.keyHeld;
  }

  useKey(key: string): void {
    this.keyHeld = key;
  }

  get uuid(): string | null {
    return this.uuidHeld;
  }

  adoptUuid(uuid: string | null | undefined): void {
    if (uuid) this.uuidHeld ??= uuid;
  }

  get offset(): number {
    return this.offsetHeld;
  }

  get signal(): AbortSignal {
    return this.abort.signal;
  }

  get isLoading(): boolean {
    return this.loading;
  }

  get isDisposed(): boolean {
    return this.disposed;
  }

  get isStarted(): boolean {
    return this.started;
  }

  get runId(): number {
    return this.loadRun;
  }

  get hasMissed(): boolean {
    return this.missed;
  }

  markMissed(): void {
    this.missed = true;
  }

  clearFailures(): void {
    this.failures = 0;
  }

  adoptCounters(state: StateAnswer, heal: boolean): void {
    this.counters.adopt(state, heal);
  }

  follow(stop: () => void): void {
    this.stops.push(stop);
  }

  get stepsLive(): boolean {
    return this.policy.stepsCanFinish();
  }

  clearError(): void {
    this.error = '';
  }

  adoptEmptyWindow(): void {
    this.bodies.forget(this.events.map((event) => event.id));
    this.events = [];
    this.cursor = null;
    this.olderAt = null;
    this.hasOlder = false;
    this.block = null;
    this.error = '';
    this.phase = 'ready';
  }

  dropOlder(): void {
    this.olderAt = null;
    this.hasOlder = false;
  }

  resetOlder(): void {
    this.olderAt = null;
    this.settleOlder();
  }

  stepProgress(id: string): StepProgress | null {
    const progress = this.steps.progress(id);
    return progress?.state === 'running' && this.stoppedStep(id) ? { ...progress, state: 'interrupted' } : progress;
  }

  private stoppedStep(id: string): boolean {
    return this.policy.stoppedStep?.(id) ?? !this.policy.stepsCanFinish();
  }

  addViewer(): ChatViewer {
    return this.viewers.add(() => this.viewersChanged());
  }

  private viewersChanged(): void {
    const now = this.viewers.anyShown();
    if (now === this.shown) return;
    this.shown = now;
    if (!now || !this.started || this.disposed) return;
    if (this.phase === 'loading' && !this.loading) void this.load();
    else if (this.missed) void this.catchUp();
  }

  /* the first window */
  start(): void {
    if (this.started || this.disposed) return;
    this.started = true;
    const { feed } = this.deps;
    this.stops.push(feed.onFrame((frame) => this.onFrame(frame)), feed.onTopics((topics) => this.policy.onTopics(topics)), feed.fallback(() => this.catchUpSoon()));
    this.policy.onStart?.();
    if (this.shown) void this.load();
  }

  dispose(): void {
    this.disposed = true;
    this.abort.abort();
    this.bodies.dispose();
    this.steps.dispose();
    this.resync.cancel();
    for (const stop of this.stops.splice(0)) stop();
  }

  wantBody(eventId: string): void {
    if (this.shown && !this.disposed) this.bodies.want([eventId]);
  }

  wantRunSteps(run: Pick<ToolRun, 'stepIds'>): void {
    if (this.shown && !this.disposed) this.steps.wantSummaries(run.stepIds);
  }

  wantStepDetail(eventId: string): void {
    if (this.shown && !this.disposed) this.steps.wantDetail(eventId);
  }

  retrySteps(): void {
    if (this.shown && !this.disposed) this.steps.retry();
  }

  isStale(run: number): boolean {
    return this.disposed || run !== this.loadRun;
  }

  private readStateForLoad(): Promise<{ state: StateAnswer; key: string }> {
    return this.policy.readStateForLoad?.() ?? stateWithFallback(this.deps.api, this.keyHeld, this.uuidHeld, this.abort.signal);
  }

  async load(): Promise<void> {
    const run = ++this.loadRun;
    this.loading = true;
    this.missed = false;
    if (this.policy.showsLoading?.() ?? this.events.length === 0) this.phase = 'loading';
    try {
      const got = await this.readStateForLoad();
      if (this.isStale(run)) return;
      this.keyHeld = got.key;
      this.uuidHeld = got.state.session_uuid;
      this.counters.adopt(got.state, false);
      this.policy.stateAdopted?.(got.state);
      const first = await this.source.newest(this.abort.signal, got.state);
      if (this.isStale(run)) return;
      this.adoptFirst(first, got.state);
    } catch (error) {
      if (this.isStale(run)) return;
      await this.loadFailed(error, run);
    } finally {
      if (run === this.loadRun) this.loading = false;
    }
    if (!this.isStale(run) && this.policy.loadSettled?.()) return;
    if (this.isStale(run) || !this.missed) return;
    void (this.policy.afterMissed?.() ?? this.readForward());
  }

  private async loadFailed(error: unknown, run: number): Promise<void> {
    if (!(await this.policy.loadFailed?.(error, run))) this.fail(error);
  }

  private adoptFirst(first: F, state: StateAnswer): void {
    this.policy.beforeAdopt?.(first, state);
    this.bodies.forget(this.events.map((event) => event.id));
    this.events = mergeEvents([], first.page.events, this.source.rank, this.source.keep);
    this.cursor = first.cursor;
    this.offsetHeld = offsetOfCursor(first.cursor) ?? 0;
    this.olderAt = first.older;
    this.capped = false;
    this.block = null;
    this.error = '';
    this.failures = 0;
    this.phase = 'ready';
    this.settleOlder();
    this.refreshSteps();
  }

  fail(error: unknown): void {
    this.failures += 1;
    const block = blockOf(error);
    if (block) {
      this.block = block;
      this.phase = 'blocked';
      return;
    }
    this.error = messageOf(error);
    if (this.events.length === 0) this.phase = 'error';
  }

  settleOlder(): void {
    if (this.olderAt === null && this.policy.olderWhenNone) this.olderAt = this.policy.olderWhenNone(this.events);
    this.hasOlder = this.olderAt !== null;
  }

  refreshSteps(): void {
    this.steps.refreshRunning(newestRun(this.events)?.stepIds.slice(-NEWEST_RUN_IDS) ?? []);
  }

  private onFrame(frame: DeltaFrame): void {
    if (this.disposed || this.uuidHeld === null || frame.session_uuid !== this.uuidHeld) return;
    const judged = this.counters.judge(frame);
    if (judged === 'stale') return;
    if (this.loading || !this.shown) {
      this.missed = true;
      this.policy.frameDeferred?.(frame);
      return;
    }
    if (Object.keys(frame.moved).some((key) => key !== 'main')) this.steps.refreshAgentless();
    const meaning = this.source.verdict(frame, this.offsetHeld);
    if (meaning === 'reload') void this.load();
    else if (judged === 'heal') void this.heal(frame);
    else if (meaning === 'forward') void this.readForward();
  }

  private heal(frame: DeltaFrame): Promise<void> {
    return this.policy.heal?.(frame) ?? this.readForward();
  }

  private mustReload(): boolean {
    return this.phase === 'error' || this.phase === 'loading' || this.phase === 'blocked' || (this.policy.alsoReload?.() ?? false);
  }

  catchUp(): void {
    if (this.disposed || !this.started) return;
    if (!this.shown) {
      this.missed = true;
      return;
    }
    this.missed = false;
    if (this.mustReload()) void this.load();
    else if (this.policy.refreshAll) this.policy.refreshAll();
    else void this.readForward();
  }

  private catchUpSoon(): void {
    if (this.disposed || !this.started) return;
    this.resync.soon(() => this.catchUp(), this.failures, this.deps.jitterMs);
  }

  async readForward(): Promise<void> {
    if (this.capped) return;
    if (this.reading) {
      this.readAgain = true;
      return;
    }
    this.reading = true;
    let run = this.loadRun;
    try {
      do {
        this.readAgain = false;
        run = this.loadRun;
        await this.forwardPages(run);
      } while (this.readAgain && !this.disposed);
    } catch (error) {
      if (!this.isStale(run)) this.fail(error);
    } finally {
      this.reading = false;
    }
  }

  private async forwardPages(run: number): Promise<void> {
    if (this.cursor === null) return void (await this.policy.noCursor?.());
    let from: string = this.cursor;
    let sawPrompt = false;
    let atEnd = false;
    for (let pages = 0; pages < MAX_FORWARD_PAGES && !atEnd; pages += 1) {
      const page = await this.source.forward(from, FORWARD_LIMIT, this.abort.signal);
      if (this.isStale(run)) return;
      if (page.reset) return void (await this.load());
      sawPrompt = sawPrompt || page.events.some((event) => event.kind === 'prompt');
      this.append(page.events);
      if (page.next) {
        from = page.next;
        this.cursor = page.next;
        this.offsetHeld = offsetOfCursor(page.next) ?? this.offsetHeld;
      }
      this.error = '';
      this.failures = 0;
      atEnd = page.end || !page.next;
    }
    if (!atEnd) this.readAgain = true;
    this.refreshSteps();
    this.policy.forwardRead?.(sawPrompt);
  }

  private append(incoming: readonly TimelineEvent[]): void {
    const merged = mergeEvents(this.events, incoming, this.source.rank, this.source.keep);
    const { kept, dropped } = trimFront(merged, this.source.maxEvents);
    if (dropped > 0) {
      const gone = merged.slice(0, dropped);
      this.bodies.forget(gone.map((event) => event.id));
      if (this.policy.trimmedPlace) this.olderAt = this.policy.trimmedPlace(kept, gone);
    }
    this.events = kept;
    this.settleOlder();
  }

  async loadOlder(): Promise<boolean> {
    if (this.disposed || this.loadingOlder) return false;
    const target = this.policy.olderTarget ? this.policy.olderTarget(this.olderAt) : this.olderAt;
    if (target === null) return false;
    const run = this.loadRun;
    this.loadingOlder = true;
    try {
      const read = await this.source.older(target, this.abort.signal);
      if (this.isStale(run)) return false;
      const { kept, dropped } = trimBack(mergeEvents(this.events, read.page.events, this.source.rank, this.source.keep), this.source.maxEvents);
      const added = kept.length > this.events.length || dropped.length > 0;
      if (dropped.length > 0) {
        this.bodies.forget(dropped.map((event) => event.id));
        this.capped = true;
      }
      this.events = kept;
      this.olderAt = read.next;
      this.policy.olderRead?.(read.page);
      this.settleOlder();
      return added;
    } catch (error) {
      if (this.isStale(run)) return false;
      if (!this.policy.olderFailed?.(error, target)) this.fail(error);
      return false;
    } finally {
      this.loadingOlder = false;
    }
  }
}
