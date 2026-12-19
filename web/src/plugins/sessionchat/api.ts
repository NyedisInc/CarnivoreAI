import { authFetch } from '../sdk';
import { MAX_STEP_IDS } from './step-types';
import type { StepAnswer, StepsAnswer } from './step-types';
import type { BodyAnswer, ChatRow, EventKind, EventsPage, StateAnswer } from './types';

const PLUGIN_ROUTES = '/cplugs/sessionchat';

export const CHAT_KINDS: readonly EventKind[] = [
  'prompt', 'reply', 'tool_call', 'subagent_start', 'subagent_end', 'bg_start', 'bg_end', 'turn_end', 'compaction', 'conversation_switch', 'rewind', 'command', 'notice',
];

const FETCH_LEVEL = 3;

export const TURNS_FIRST_PAGE = 12;
export const TURNS_OLDER_PAGE = 20;

function timelinePath(session: string, tail: string): string {
  return `/sessions/${encodeURIComponent(session)}/timeline${tail}`;
}

export function fetchState(session: string, signal?: AbortSignal): Promise<StateAnswer> {
  return authFetch<StateAnswer>(timelinePath(session, '/state'), { signal });
}

export interface EventsQuery {
  after?: string | null;
  beforeTurn?: number | null;
  limit?: number;
  conv?: string;
  thread?: string;
  fromEnd?: boolean;
  before?: string;
}

export function fetchEvents(session: string, query: EventsQuery, signal?: AbortSignal): Promise<EventsPage> {
  const params = new URLSearchParams({ level: String(FETCH_LEVEL), kinds: CHAT_KINDS.join(',') });
  if (query.after) params.set('after', query.after);
  if (query.beforeTurn !== undefined && query.beforeTurn !== null) params.set('before_turn', String(query.beforeTurn));
  if (query.limit) params.set('limit', String(query.limit));
  if (query.conv) params.set('conv', query.conv);
  if (query.thread) params.set('thread', query.thread);
  if (query.fromEnd) params.set('from_end', 'true');
  if (query.before) params.set('before', query.before);
  return authFetch<EventsPage>(timelinePath(session, `/events?${params.toString()}`), { signal });
}

export function fetchBody(session: string, eventId: string, signal?: AbortSignal): Promise<BodyAnswer> {
  return authFetch<BodyAnswer>(timelinePath(session, `/events/${encodeURIComponent(eventId)}`), { signal });
}

export function fetchSteps(session: string, ids: readonly string[], relative = false, signal?: AbortSignal): Promise<StepsAnswer> {
  if (ids.length > MAX_STEP_IDS) throw new RangeError(`at most ${MAX_STEP_IDS} step ids at a time`);
  const params = new URLSearchParams({ ids: ids.join(',') });
  if (relative) params.set('relative', 'true');
  return authFetch<StepsAnswer>(timelinePath(session, `/steps?${params.toString()}`), { signal });
}

export function fetchStep(session: string, eventId: string, relative = false, signal?: AbortSignal): Promise<StepAnswer> {
  const query = relative ? '?relative=true' : '';
  return authFetch<StepAnswer>(timelinePath(session, `/steps/${encodeURIComponent(eventId)}${query}`), { signal });
}

export async function fetchRows(session: string, signal?: AbortSignal): Promise<ChatRow[]> {
  const answer = await authFetch<{ rows: ChatRow[] }>(`${PLUGIN_ROUTES}/sessions/${encodeURIComponent(session)}/rows`, { signal });
  return answer.rows;
}

export async function fetchRowsQuietly(session: string, signal?: AbortSignal): Promise<ChatRow[]> {
  const answer = await authFetch<{ rows: ChatRow[] }>(`${PLUGIN_ROUTES}/sessions/${encodeURIComponent(session)}/rows?peek=true`, { signal });
  return answer.rows;
}

export function sendRow(session: string, text: string, clientId: string): Promise<ChatRow> {
  return authFetch<ChatRow>(`${PLUGIN_ROUTES}/sessions/${encodeURIComponent(session)}/rows`, {
    method: 'POST', body: JSON.stringify({ text, client_id: clientId }),
  });
}

/* while a dialog is open */
export async function pressKey(session: string, name: string, signal?: AbortSignal): Promise<void> {
  await authFetch<{ sent: boolean }>(`${PLUGIN_ROUTES}/sessions/${encodeURIComponent(session)}/keys`, { method: 'POST', body: JSON.stringify({ key: name }), signal });
}

export interface ItemWords {
  title?: string | null;
  text?: string | null;
}

export function fetchItemWords(itemId: number, signal?: AbortSignal): Promise<ItemWords> {
  return authFetch<ItemWords>(`/cplugs/huddle/items/${itemId}`, { signal });
}

export interface ConversationList {
  current: { conversation_id: string } | null;
  previous: Array<{ conversation_id: string; ended_reason: string | null; transcript_on_disk: boolean }>;
}

export function fetchConversations(sessionUuid: string, signal?: AbortSignal): Promise<ConversationList> {
  return authFetch<ConversationList>(`/sessions/${encodeURIComponent(sessionUuid)}/conversations`, { signal });
}

export type RowAction = 'leave-it' | 'send-it' | 'send-again' | 'send-now' | 'drop';

export function rowAction(row: string, action: RowAction): Promise<ChatRow> {
  return authFetch<ChatRow>(`${PLUGIN_ROUTES}/rows/${encodeURIComponent(row)}/${action}`, { method: 'POST', body: JSON.stringify({}) });
}

export interface ChatApi {
  state(session: string, signal?: AbortSignal): Promise<StateAnswer>;
  events(session: string, query: EventsQuery, signal?: AbortSignal): Promise<EventsPage>;
  body(session: string, eventId: string, signal?: AbortSignal): Promise<BodyAnswer>;
  steps(session: string, ids: readonly string[], relative?: boolean, signal?: AbortSignal): Promise<StepsAnswer>;
  step(session: string, eventId: string, relative?: boolean, signal?: AbortSignal): Promise<StepAnswer>;
  rows(session: string, signal?: AbortSignal): Promise<ChatRow[]>;
  send(session: string, text: string, clientId: string): Promise<ChatRow>;
  conversations(sessionUuid: string, signal?: AbortSignal): Promise<ConversationList>;
  action(row: string, action: RowAction): Promise<ChatRow>;
}

export const httpApi: ChatApi = {
  state: fetchState, events: fetchEvents, body: fetchBody, steps: fetchSteps, step: fetchStep, rows: fetchRows, send: sendRow, conversations: fetchConversations, action: rowAction,
};
