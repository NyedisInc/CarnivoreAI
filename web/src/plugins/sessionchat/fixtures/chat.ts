import { ApiError } from '../../sdk';
import type { ChatApi, ConversationList, EventsQuery } from '../api';
import type { ChatFeed } from '../feed';
import type { StepAnswer, StepsAnswer, StepSummary } from '../step-types';
import type { BodyAnswer, ChatRow, DeltaFrame, EventKind, EventsPage, StateAnswer, TimelineEvent } from '../types';

export const CONV = 'conv-1';
export const UUID = 'uuid-1';

export function ev(offset: number, kind: EventKind, data: Record<string, unknown> = {}, extra: Partial<TimelineEvent> = {}): TimelineEvent {
  const n = extra.n ?? 0;
  return {
    id: `${CONV}:main:${offset}:${n}:s${String(offset).padStart(7, '0')}`.slice(0, 80),
    pos: { conv: CONV, file_key: 'main', offset, serial: `serial-${offset}` },
    n, t: new Date(1_700_000_000_000 + offset * 1000).toISOString(), thread: 'main', turn: extra.turn ?? offset, kind, data, level: 1, ...extra,
  };
}

export function row(id: string, state: ChatRow['state'], fields: Partial<ChatRow> = {}): ChatRow {
  return { id, session_uuid: UUID, body: `message ${id}`, state, reason: null, offer: null, stop_kind: null, bound_event: null, replaces: null, created_at: 1_700_000_100, updated_at: 1_700_000_100, ...fields };
}

export function page(events: TimelineEvent[], extra: Partial<EventsPage> = {}): EventsPage {
  return { session_uuid: UUID, conv: CONV, file_key: 'main', events, next: null, next_before: null, end: true, reset: null, indexing: null, ...extra };
}

export function state(offset: number, extra: Partial<StateAnswer> = {}): StateAnswer {
  const cursor = `${CONV}:main:${offset}:serial-${offset}`;
  return { session_uuid: UUID, conv: CONV, family: 'claude', epoch: 'e1', seq: 0, pos: { main: [offset, `serial-${offset}`], cursor }, files: { main: [offset, `serial-${offset}`] }, live: { status: 'idle', startup_gate: 'ready' }, ...extra };
}

export function frame(seq: number, offset: number, extra: Partial<DeltaFrame> = {}): DeltaFrame {
  return { type: 'timeline.delta', session_uuid: UUID, epoch: 'e1', seq, conv: CONV, moved: { main: [offset, `serial-${offset}`] }, ...extra };
}

export const cursorAt = (offset: number): string => `${CONV}:main:${offset}:serial-${offset}`;

export class FakeApi implements ChatApi {
  calls: string[] = [];
  stateAnswer: StateAnswer = state(100);
  newest: EventsPage = page([], { next: cursorAt(100) });
  forward: EventsPage[] = [];
  older: EventsPage[] = [];
  earlier: Record<string, EventsPage[]> = {};
  rowsAnswer: ChatRow[] = [];
  gates: Array<Promise<void>> = [];
  sendError: Error | null = null;
  goneKey: string | null = null;
  noTranscript = false;

  private async gate(): Promise<void> {
    const next = this.gates.shift();
    if (next) await next;
  }

  async state(session: string): Promise<StateAnswer> {
    this.calls.push(`state ${session}`);
    await this.gate();
    if (this.noTranscript) throw new ApiError('no conversation yet', 404, 'not_found');
    if (session === this.goneKey) throw new ApiError('that session was not found.', 404, 'session_not_found');
    return this.stateAnswer;
  }

  agentNewest = new Map<string, EventsPage>();
  agentOlder = new Map<string, EventsPage[]>();
  agentForward = new Map<string, EventsPage[]>();
  agentCalls: EventsQuery[] = [];

  private agentOf(query: EventsQuery): string | null {
    const key = query.thread ? query.thread.replace(/^agent:/, '') : query.after ? query.after.split(':')[1] ?? 'main' : 'main';
    return key === 'main' ? null : key;
  }

  async events(session: string, query: EventsQuery): Promise<EventsPage> {
    const agent = this.agentOf(query);
    if (agent !== null) {
      this.agentCalls.push(query);
      if (query.fromEnd) return this.agentNewest.get(agent) ?? page([], { file_key: agent });
      if (query.before) return this.agentOlder.get(agent)?.shift() ?? page([], { file_key: agent });
      return this.agentForward.get(agent)?.shift() ?? page([], { next: query.after ?? null, file_key: agent });
    }
    this.calls.push(query.after ? `events after ${query.after}` : query.beforeTurn !== undefined && query.beforeTurn !== null ? `events before ${query.beforeTurn}` : 'events newest');
    if (query.conv) this.calls.push(`events conv ${query.conv}`);
    await this.gate();
    if (query.conv && this.earlier[query.conv]) return this.earlier[query.conv]!.shift() ?? page([]);
    if (query.after) return this.forward.shift() ?? page([], { next: query.after });
    if (query.beforeTurn !== undefined && query.beforeTurn !== null) return this.older.shift() ?? page([]);
    return this.newest;
  }

  async body(_session: string, eventId: string): Promise<BodyAnswer> {
    this.calls.push(`body ${eventId}`);
    return { body: `text of ${eventId}`, truncated: false, withheld: null };
  }

  stepsAnswer: ((ids: readonly string[]) => StepsAnswer['steps']) | null = null;
  stepAnswer: ((id: string) => StepAnswer) | null = null;

  async steps(_session: string, ids: readonly string[]): Promise<StepsAnswer> {
    this.calls.push(`steps ${ids.length}`);
    await this.gate();
    return { session_uuid: UUID, steps: this.stepsAnswer ? this.stepsAnswer(ids) : ids.map((id) => summaryOf(id, { target: id })) };
  }

  async step(_session: string, eventId: string): Promise<StepAnswer> {
    this.calls.push(`step ${eventId}`);
    await this.gate();
    if (this.stepAnswer) return this.stepAnswer(eventId);
    return { session_uuid: UUID, id: eventId, available: false, reason: 'stale' };
  }

  async rows(session: string): Promise<ChatRow[]> {
    this.calls.push(`rows ${session}`);
    await this.gate();
    return this.rowsAnswer;
  }

  sendIds: string[] = [];
  previous: Array<{ conversation_id: string; ended_reason: string | null; transcript_on_disk: boolean }> = [];

  async send(session: string, text: string, clientId: string): Promise<ChatRow> {
    this.calls.push(`send ${session} ${text}`);
    this.sendIds.push(clientId);
    if (this.sendError) throw this.sendError;
    return row('sent', 'queued', { body: text, client_id: clientId });
  }

  async conversations(): Promise<ConversationList> {
    this.calls.push('conversations');
    return { current: { conversation_id: CONV }, previous: this.previous };
  }

  async action(rowId: string, action: string): Promise<ChatRow> {
    this.calls.push(`action ${action} ${rowId}`);
    return row(rowId, 'queued');
  }

  of(prefix: string): string[] {
    return this.calls.filter((call) => call.startsWith(prefix));
  }
}

export class FakeFeed implements ChatFeed {
  frames: Array<(frame: DeltaFrame) => void> = [];
  topics: Array<(topics: string[]) => void> = [];
  fallbacks: Array<() => void> = [];
  isLive = true;

  onFrame(handler: (frame: DeltaFrame) => void): () => void {
    this.frames.push(handler);
    return () => { this.frames = this.frames.filter((one) => one !== handler); };
  }

  onTopics(handler: (topics: string[]) => void): () => void {
    this.topics.push(handler);
    return () => { this.topics = this.topics.filter((one) => one !== handler); };
  }

  live(): boolean {
    return this.isLive;
  }

  fallback(refresh: () => void): () => void {
    this.fallbacks.push(refresh);
    return () => { this.fallbacks = this.fallbacks.filter((one) => one !== refresh); };
  }

  push(delta: DeltaFrame): void {
    for (const handler of [...this.frames]) handler(delta);
  }

  moved(topics: string[]): void {
    for (const handler of [...this.topics]) handler(topics);
  }
}

export function summaryOf(id: string, over: Partial<StepSummary> = {}): StepSummary {
  return { id, available: true, kind: 'read', name: 'Read', target: '', state: 'done', started: null, ended: null, ...over };
}

export function aev(agent: string, offset: number, kind: EventKind, data: Record<string, unknown> = {}): TimelineEvent {
  return {
    id: `${CONV}:${agent}:${offset}:0:s${String(offset).padStart(7, '0')}`, pos: { conv: CONV, file_key: agent, offset, serial: `serial-${offset}` }, n: 0,
    t: new Date(1_700_000_000_000 + offset * 1000).toISOString(), thread: `agent:${agent}`, turn: offset, kind, data, level: 1,
  };
}

export function agentWindow(agent: string, events: TimelineEvent[], next: string | null, older: string | null = null): EventsPage {
  return { ...page(events, { next, file_key: agent }), older };
}

export const agentCursorAt = (agent: string, offset: number): string => `${CONV}:${agent}:${offset}:serial-${offset}`;
