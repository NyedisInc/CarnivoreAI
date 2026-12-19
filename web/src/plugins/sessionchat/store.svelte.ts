import { ApiError } from '../sdk';
import { type RowAction } from './api';
import { isFeatureTopic, isLiveness, isRowsTopic } from './feed';
import { oldestTurn } from './events';
import { liveStateOf } from './liveness';
import { mainSource, type MainFirst } from './main-source';
import { drafts as pageDrafts, signOutCount } from './drafts.svelte';
import { messageOf, sends as pageSends, type PendingSend, type SendLedger, type SendResult } from './sends.svelte';
import { blockOf, indexingOf, isNoConversation, olderPlace, RESYNC_BACKOFF_MAX_MS, RESYNC_JITTER_MS, stateWithFallback, upsert, type ChatDeps, type ChatPhase, type ChatViewer, type OlderPlace } from './store-parts';
import type { ChatRow, DeltaFrame, EventsPage, LiveState, StateAnswer, TimelineEvent } from './types';
import type { WindowSource } from './window-source';
import type { WindowPolicy } from './window-policy';
import { WindowStore } from './window-store.svelte';
import { WindowView } from './window-view';

export { messageOf, type SendResult };
export { blockOf, type ChatDeps, type ChatPhase, type ChatViewer };
export { RESYNC_BACKOFF_MAX_MS, RESYNC_JITTER_MS };

const restoredDrops = new Set<string>();

export class ChatStore extends WindowView<OlderPlace, MainFirst> implements WindowPolicy<OlderPlace, MainFirst> {
  rows = $state.raw<ChatRow[]>([]);
  rowErrors = $state.raw<Record<string, string>>({});
  convOrder = $state.raw<string[]>([]);
  indexingPct = $state<number | null>(null);
  asleep = $state(false);

  readonly source: WindowSource<OlderPlace, MainFirst>;
  private conv: string | null = null;
  private discovered = false;
  private noConversation = false;
  private frameConv: string | null = null;
  private retryAfterFailure = false;
  private rowsToken = 0;
  private rowsMoved = false;
  private listingConv: string | null | undefined;
  private readonly sends: SendLedger;

  constructor(session: string, private readonly deps: ChatDeps) {
    super();
    this.sends = deps.sends ?? pageSends;
    this.source = mainSource(deps.api, { key: () => this.win.key, conv: () => this.conv, rank: this.rank, beginRows: () => ++this.rowsToken });
    new WindowStore(session, deps, this);
  }

  get live(): LiveState {
    return liveStateOf(this.deps.row?.(this.session), this.asleep);
  }

  get listingConversation(): string | null | undefined {
    const row = this.deps.row?.(this.session);
    return row ? row.claude_session_uuid ?? null : undefined;
  }

  get listingUuid(): string | null {
    return this.deps.row?.(this.session)?.session_uuid ?? null;
  }

  noteListingUuid(uuid: string | null | undefined): void {
    this.win.adoptUuid(uuid);
  }

  get pending(): PendingSend | undefined {
    return this.sends.get(this.session);
  }

  stepsCanFinish(): boolean {
    return this.live !== 'ended' && this.live !== 'asleep';
  }

  private readonly olderCalls = $derived.by((): ReadonlySet<string> => {
    const newest = this.events[this.events.length - 1]?.pos.conv;
    return new Set(this.events.filter((event) => event.kind === 'tool_call' && event.pos.conv !== newest).map((event) => event.id));
  });

  stoppedStep(id: string): boolean {
    return !this.stepsCanFinish() || this.olderCalls.has(id);
  }

  onStart(): void {
    this.win.follow(this.sends.subscribe(this.session, (row) => this.takeRow(row)));
    this.sends.restore(this.session);
  }

  readonly rank = (conv: string): number => {
    const at = this.convOrder.indexOf(conv);
    return at < 0 ? this.convOrder.length : at;
  };

  showsLoading(): boolean {
    return this.events.length === 0 && !this.noConversation;
  }

  async readStateForLoad(): Promise<{ state: StateAnswer; key: string }> {
    return { state: await this.deps.api.state(this.win.key, this.win.signal), key: this.win.key };
  }

  stateAdopted(state: StateAnswer): void {
    this.asleep = state.live === null;
    if (this.conv !== state.conv) {
      this.conv = state.conv;
      this.convOrder = [...this.convOrder.filter((one) => one !== state.conv), state.conv];
    }
  }

  beforeAdopt(first: MainFirst, _state: StateAnswer): void {
    this.rows = this.freshRows(first.rows, first.rowsAt);
    this.sends.noteRows(this.session, this.deps.api, this.rows);
    this.indexingPct = indexingOf(first.page);
    this.noConversation = false;
  }

  private freshRows(answer: ChatRow[], at: number): ChatRow[] {
    return at === this.rowsToken ? answer : this.rows.reduce(upsert, answer);
  }

  async loadFailed(error: unknown, run: number): Promise<boolean> {
    if (!isNoConversation(error)) return false;
    await this.adoptEmpty(run);
    return true;
  }

  private async adoptEmpty(run: number): Promise<void> {
    const rowsAt = ++this.rowsToken;
    const rows = await this.deps.api.rows(this.win.key, this.win.signal).catch((): ChatRow[] => []);
    if (this.win.isStale(run)) return;
    this.win.adoptEmptyWindow();
    this.rows = this.freshRows(rows, rowsAt);
    this.win.adoptUuid(rows[0]?.session_uuid);
    this.conv = null;
    this.noConversation = true;
  }

  loadSettled(): boolean {
    if (this.retryAfterFailure) {
      this.retryAfterFailure = false;
      if (this.phase === 'error') {
        void this.win.load();
        return true;
      }
    }
    if (this.rowsMoved) {
      this.rowsMoved = false;
      void this.refreshRows();
    }
    return false;
  }

  afterMissed(): Promise<void> {
    return this.frameConv !== null && this.frameConv !== this.conv ? this.win.load() : this.win.readForward();
  }

  frameDeferred(frame: DeltaFrame): void {
    this.frameConv = frame.conv;
  }

  noCursor(): Promise<void> {
    return this.win.load();
  }

  forwardRead(sawPrompt: boolean): void {
    if (sawPrompt) void this.refreshRows();
  }

  trimmedPlace(kept: readonly TimelineEvent[], _dropped: readonly TimelineEvent[]): OlderPlace | null {
    const first = kept.find((event) => event.turn !== null);
    return first ? { conv: first.pos.conv, before: first.turn! + 1 } : null;
  }

  private async readState(): Promise<StateAnswer> {
    const { state, key } = await stateWithFallback(this.deps.api, this.win.key, this.win.uuid, this.win.signal);
    if (key !== this.win.key) {
      this.win.useKey(key);
      void this.refreshRows();
    }
    return state;
  }

  heal(frame: DeltaFrame): Promise<void> {
    return this.healFrom(frame.moved['main']?.[0]);
  }

  private async healFrom(frameMain?: number): Promise<void> {
    const run = this.win.runId;
    try {
      const state = await this.readState();
      if (this.win.isStale(run)) return;
      this.asleep = state.live === null;
      if (state.conv !== this.conv) return void (await this.win.load());
      this.win.adoptCounters(state, true);
      this.win.clearFailures();
      const main = state.files['main'] ?? state.pos.main;
      if (Math.max(main?.[0] ?? 0, frameMain ?? 0) > this.win.offset) await this.win.readForward();
    } catch (error) {
      if (this.win.isStale(run)) return;
      if (isNoConversation(error)) await this.win.load();
      else this.win.fail(error);
    }
  }

  alsoReload(): boolean {
    return this.noConversation;
  }

  refreshAll(): void {
    void this.healFrom();
    void this.refreshRows();
    this.win.refreshSteps();
  }

  noteListingConversation(conv: string | null | undefined): void {
    const moved = this.listingConv !== undefined && conv !== undefined && conv !== this.listingConv;
    const left = this.listingConv !== undefined && conv === undefined;
    const changed = moved || left;
    const listed = this.listingConv === undefined && conv !== undefined;
    const appeared = listed && this.phase === 'error';
    if (listed && this.win.isLoading) this.retryAfterFailure = true;
    this.listingConv = conv;
    if (changed && this.win.isStarted && !this.win.isDisposed) this.catchUp();
    else if (appeared && this.win.isStarted && !this.win.isDisposed && !this.win.isLoading) void this.win.load();
  }

  onTopics(topics: string[]): void {
    if (this.win.isDisposed) return;
    const ours = topics.some((topic) => isRowsTopic(topic, this.win.uuid)) || isLiveness(topics);
    if (this.win.isLoading) {
      if (ours) this.rowsMoved = true;
      return;
    }
    if (this.phase === 'blocked' || this.phase === 'error') {
      if ((ours || isFeatureTopic(topics)) && this.shown) void this.win.load();
      return;
    }
    if (this.phase === 'loading') return;
    if (isFeatureTopic(topics)) this.catchUp();
    else if (ours) {
      if (this.shown) void this.refreshRows();
      else this.win.markMissed();
    }
  }

  olderWhenNone(events: readonly TimelineEvent[]): OlderPlace | null {
    const oldest = events[0]?.pos.conv ?? this.conv;
    const place = oldest === null ? null : olderPlace(null, oldest, this.convOrder, null, null);
    if (place === null && oldest !== null && !this.discovered) void this.discoverEarlier();
    return place;
  }

  private async discoverEarlier(): Promise<void> {
    if (this.discovered || this.win.uuid === null) return;
    this.discovered = true;
    const run = this.win.runId;
    try {
      const list = await this.deps.api.conversations(this.win.uuid, this.win.signal);
      if (this.win.isStale(run)) {
        if (!this.win.isDisposed) {
          this.discovered = false;
          this.win.settleOlder();
        }
        return;
      }
      const ids = list.previous.filter((one) => one.transcript_on_disk).map((one) => one.conversation_id).reverse();
      this.convOrder = [...ids.filter((id) => !this.convOrder.includes(id)), ...this.convOrder];
      this.win.resetOlder();
    } catch (error) {
      if (!this.win.isDisposed) console.debug('sessionchat.earlier_conversations_unavailable', messageOf(error));
    }
  }

  olderTarget(held: OlderPlace | null): OlderPlace | null {
    if (held !== null) return held;
    if (this.indexingPct === null) return null;
    return olderPlace(null, this.events[0]?.pos.conv ?? this.conv, this.convOrder, oldestTurn(this.events), this.indexingPct);
  }

  olderRead(page: EventsPage): void {
    this.indexingPct = indexingOf(page);
  }

  olderFailed(error: unknown, target: OlderPlace): boolean {
    if (target.conv === this.conv || !(error instanceof ApiError) || error.status !== 404) return false;
    this.convOrder = this.convOrder.filter((one) => one !== target.conv);
    this.win.dropOlder();
    return true;
  }

  async refreshRows(): Promise<void> {
    const token = ++this.rowsToken;
    try {
      const rows = await this.deps.api.rows(this.win.key, this.win.signal);
      if (this.win.isDisposed || token !== this.rowsToken) return;
      this.rows = rows;
      this.win.adoptUuid(rows[0]?.session_uuid);
      this.win.clearError();
      this.sends.noteRows(this.session, this.deps.api, rows);
    } catch (error) {
      if (!this.win.isDisposed) this.win.fail(error);
    }
  }

  private takeRow(row: ChatRow): void {
    this.rowsToken += 1;
    this.rows = upsert(this.rows, row);
    // no transcript yet
    this.win.adoptUuid(row.session_uuid);
  }

  /* a refusal comes back as its sentence */
  send(text: string): Promise<SendResult> {
    if (this.capped) void this.load();
    return this.sends.submit(this.session, this.deps.api, text);
  }

  retrySend(): Promise<SendResult> {
    return this.sends.retry(this.session, this.deps.api);
  }

  discardSend(): void {
    this.sends.discard(this.session);
  }

  private restoreDropped(row: Pick<ChatRow, 'id' | 'body'>): void {
    if (restoredDrops.has(row.id)) return;
    restoredDrops.add(row.id);
    const kept = pageDrafts.get(this.session);
    pageDrafts.set(this.session, kept === '' ? row.body : `${kept}${kept.endsWith('\n') ? '' : '\n'}${row.body}`);
  }

  async act(rowId: string, action: RowAction): Promise<void> {
    const signOuts = signOutCount();
    try {
      const row = await this.deps.api.action(rowId, action);
      if (action === 'drop' && signOuts === signOutCount()) this.restoreDropped(row);
      if (this.win.isDisposed) return;
      this.takeRow(row);
      this.rowErrors = Object.fromEntries(Object.entries(this.rowErrors).filter(([id]) => id !== rowId));
      await this.refreshRows();
    } catch (error) {
      if (!this.win.isDisposed) this.rowErrors = { ...this.rowErrors, [rowId]: messageOf(error) };
    }
  }
}
