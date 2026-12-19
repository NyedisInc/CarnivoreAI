import { isDelivery, originOf, OVERSIZE } from './deliveries';
import { placeOfId } from './events';
import type { ChatItem, ChatLevel, ChatRow, TimelineEvent, ToolRun } from './types';

const OWNER_ORIGINS: ReadonlySet<string> = new Set(['human', 'queued']);
const TALK_NOTICES: ReadonlySet<string> = new Set(['api_error', 'usage_limit']);
const CLEAR_COMMAND = 'clear';

export interface Conversation {
  items: ChatItem[];
}

export interface FoldOptions {
  order?: readonly string[];
  working?: boolean;
  capped?: boolean;
  asking?: string | null;
}

function timeOf(event: TimelineEvent): number | null {
  if (!event.t) return null;
  const ms = Date.parse(event.t);
  return Number.isNaN(ms) ? null : ms / 1000;
}

function text(event: TimelineEvent, key: string): string | null {
  const value = event.data[key];
  return typeof value === 'string' && value ? value : null;
}

function commandName(event: TimelineEvent): string | null {
  return text(event, 'name')?.replace(/^\//, '') ?? null;
}

function num(event: TimelineEvent, key: string): number | null {
  const value = event.data[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

class RunBuilder {
  private calls = 0;
  private counts = new Map<string, number>();
  private first: number | null = null;
  private last: number | null = null;
  private firstId = '';
  private ids: string[] = [];
  private callIds = new Set<string>();

  add(event: TimelineEvent): void {
    if (this.calls === 0) this.firstId = event.id;
    this.calls += 1;
    this.ids.push(event.id);
    const callId = text(event, 'tool_use_id');
    if (callId !== null) this.callIds.add(callId);
    const name = text(event, 'name') ?? 'tool';
    this.counts.set(name, (this.counts.get(name) ?? 0) + 1);
    const at = timeOf(event);
    if (at !== null) {
      this.first = this.first === null ? at : Math.min(this.first, at);
      this.last = this.last === null ? at : Math.max(this.last, at);
    }
  }

  has(callId: string | null): boolean {
    return callId !== null && this.callIds.has(callId);
  }

  get empty(): boolean {
    return this.calls === 0;
  }

  build(open: boolean): ToolRun {
    const byTool = [...this.counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const seconds = this.first !== null && this.last !== null ? Math.round(this.last - this.first) : null;
    return { kind: 'tools', key: `tools:${this.firstId}`, calls: this.calls, stepIds: [...this.ids], byTool, seconds, open };
  }
}

interface Walk {
  level: ChatLevel;
  items: ChatItem[];
  run: RunBuilder;
  agents: Map<string, string>;
  ended: Map<string, ChatItem>;
  conv: string | null;
}

function agentIds(event: TimelineEvent): string[] {
  return [text(event, 'agent_id'), text(event, 'tool_use_id')].filter((id): id is string => id !== null);
}

function flushRun(walk: Walk, open: boolean): void {
  if (walk.run.empty) return;
  if (walk.level === 'work') walk.items.push(walk.run.build(open));
  walk.run = new RunBuilder();
}

function recordedOwner(event: TimelineEvent): boolean {
  const origin = text(event, 'origin');
  return text(event, 'origin_source') === 'harness' && origin !== null && OWNER_ORIGINS.has(origin);
}

function messageOf(event: TimelineEvent, row: ChatRow | null): ChatItem {
  const prompt = event.kind === 'prompt';
  const origin = prompt ? text(event, 'origin') : null;
  const delivery = prompt && row === null && (event.data['oversize'] === true || isDelivery(originOf(event.data)));
  return {
    kind: 'message', key: `m:${event.id}`, side: !prompt ? 'claude' : delivery ? 'delivery' : 'owner', eventId: event.id, row,
    origin: prompt && event.data['oversize'] === true ? OVERSIZE : origin && !OWNER_ORIGINS.has(origin) && event.data['typed'] !== true ? origin : null,
    untyped: prompt && row === null && event.data['typed'] !== true && !recordedOwner(event), unrecorded: prompt && row === null && !recordedOwner(event), time: timeOf(event),
  };
}

function dividerOf(event: TimelineEvent): ChatItem | null {
  const time = timeOf(event);
  if (event.kind === 'compaction' && text(event, 'phase') === 'boundary') {
    const tokens = num(event, 'pre_tokens');
    const detail = [text(event, 'trigger'), tokens === null ? null : `${Math.round(tokens / 1000)}k`].filter(Boolean).join(' ');
    return { kind: 'divider', key: `d:${event.id}`, what: 'compaction', detail: detail || null, time };
  }
  if (event.kind === 'conversation_switch') return { kind: 'divider', key: `d:${event.id}`, what: 'continued', detail: null, time };
  if (event.kind === 'command' && commandName(event) === CLEAR_COMMAND && text(event, 'part') !== 'output') {
    return { kind: 'divider', key: `d:${event.id}`, what: 'clear', detail: null, time };
  }
  if (event.kind === 'rewind') return { kind: 'divider', key: `d:${event.id}`, what: 'rewind', detail: null, time };
  return null;
}

function taskLineOf(walk: Walk, event: TimelineEvent): ChatItem | null {
  const time = timeOf(event);
  if (event.kind === 'subagent_start') {
    const agentType = text(event, 'type') ?? '';
    for (const id of agentIds(event)) {
      walk.agents.set(id, agentType);
      walk.ended.delete(id);
    }
    return { kind: 'agent', key: `a:${event.id}`, phase: 'start', agentType, status: null, time };
  }
  if (event.kind === 'subagent_end') {
    if (event.data['parked'] === true) return null;
    const ids = agentIds(event);
    const agentType = ids.map((id) => walk.agents.get(id)).find((one) => one !== undefined) ?? '';
    const line: ChatItem = { kind: 'agent', key: `a:${event.id}`, phase: 'end', agentType, status: text(event, 'status'), time };
    const earlier = ids.map((id) => walk.ended.get(id)).find((at) => at !== undefined);
    const at = earlier === undefined ? -1 : walk.items.indexOf(earlier);
    for (const id of ids) walk.ended.set(id, line);
    if (at < 0) return line;
    walk.items[at] = line;
    return null;
  }
  if (event.kind === 'bg_start' || event.kind === 'bg_end') {
    const end = event.kind === 'bg_end';
    return { kind: 'background', key: `b:${event.id}`, phase: end ? 'end' : 'start', bgKind: text(event, 'bg_kind') ?? 'job', status: end ? text(event, 'status') : null, time };
  }
  return null;
}

function visit(walk: Walk, event: TimelineEvent, level: ChatLevel, rowFor: (id: string) => ChatRow | null): void {
  if (walk.conv !== null && event.pos.conv !== walk.conv) {
    flushRun(walk, false);
    walk.items.push({ kind: 'divider', key: `d:conv:${event.pos.conv}`, what: 'conversation', detail: null, time: timeOf(event) });
  }
  walk.conv = event.pos.conv;
  if (event.kind === 'tool_call') {
    walk.run.add(event);
    return;
  }
  if (event.kind === 'turn_end') {
    flushRun(walk, false);
    return;
  }
  if (event.kind === 'subagent_start' && walk.run.has(text(event, 'tool_use_id'))) {
    taskLineOf(walk, event);
    return;
  }
  let item: ChatItem | null = null;
  if (event.kind === 'prompt' || event.kind === 'reply') item = messageOf(event, event.kind === 'prompt' ? rowFor(event.id) : null);
  else if (event.kind === 'notice') item = TALK_NOTICES.has(text(event, 'what') ?? '') ? { kind: 'notice', key: `n:${event.id}`, what: text(event, 'what') ?? '', time: timeOf(event) } : null;
  else if (level === 'work') item = dividerOf(event) ?? taskLineOf(walk, event);
  if (item === null) return;
  flushRun(walk, false);
  walk.items.push(item);
}

function loose(rows: readonly ChatRow[], events: readonly TimelineEvent[], order: readonly string[], capped: boolean): ChatRow[] {
  const onScreen = new Set(events.map((event) => event.id));
  const firstOffset = new Map<string, number>();
  const lastOffset = new Map<string, number>();
  for (const event of events) {
    if (!firstOffset.has(event.pos.conv)) firstOffset.set(event.pos.conv, event.pos.offset);
    lastOffset.set(event.pos.conv, event.pos.offset);
  }
  const newest = events.length ? events[events.length - 1]!.pos.conv : null;
  return rows.filter((row) => {
    if (row.state === 'superseded') return false;
    if (row.bound_event === null || onScreen.has(row.bound_event)) return row.bound_event === null;
    const place = placeOfId(row.bound_event);
    if (place === null || newest === null) return true;
    const first = firstOffset.get(place.conv);
    if (first !== undefined) return place.offset >= first && !(capped && place.offset > (lastOffset.get(place.conv) ?? place.offset));
    return !capped && order.indexOf(place.conv) > order.indexOf(newest);
  });
}

function itemTime(item: ChatItem): number | null {
  return item.kind === 'tools' ? null : item.time;
}

function placeRow(items: ChatItem[], row: ChatRow): void {
  const sent = typeof row.created_at === 'number' ? row.created_at : null;
  let at = items.length;
  for (let i = items.length - 1; sent !== null && i >= 0; i -= 1) {
    const time = itemTime(items[i]!);
    if (time === null) continue;
    if (time <= sent) {
      at = i + 1;
      break;
    }
    at = i;
  }
  items.splice(at, 0, { kind: 'message', key: `r:${row.id}`, side: 'owner', eventId: null, row, origin: null, untyped: false, unrecorded: false, time: sent });
}

function askedCall(events: readonly TimelineEvent[], tool: string | null): TimelineEvent | null {
  const last = events[events.length - 1];
  return tool !== null && last !== undefined && last.kind === 'tool_call' && text(last, 'name') === tool ? last : null;
}

export function buildConversation(events: readonly TimelineEvent[], rows: readonly ChatRow[], level: ChatLevel, options: FoldOptions = {}): Conversation {
  const byEvent = new Map(rows.filter((row) => row.bound_event !== null && row.state !== 'superseded').map((row) => [row.bound_event as string, row] as const));
  const walk: Walk = { level, items: [], run: new RunBuilder(), agents: new Map(), ended: new Map(), conv: null };
  const asked = askedCall(events, options.asking ?? null);
  for (const event of events) if (event !== asked) visit(walk, event, level, (id) => byEvent.get(id) ?? null);
  flushRun(walk, options.working === true);
  for (const row of loose(rows, events, options.order ?? [], options.capped === true)) placeRow(walk.items, row);
  return { items: walk.items };
}

export function newestRun(events: readonly TimelineEvent[]): ToolRun | null {
  const items = buildConversation(events, [], 'work').items;
  for (let at = items.length - 1; at >= 0; at -= 1) {
    const item = items[at]!;
    if (item.kind === 'tools') return item;
  }
  return null;
}
