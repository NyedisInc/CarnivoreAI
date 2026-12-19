import type { TimelineEvent } from './types';

export const MAX_EVENTS = 3000;

const MAIN = 'main';

export function isMainLine(event: TimelineEvent): boolean {
  return event.thread === MAIN && event.pos.file_key === MAIN && event.abandoned !== true;
}

export type ConvRank = (conv: string) => number;

const SAME_RANK: ConvRank = () => 0;

function byOrder(rank: ConvRank, a: TimelineEvent, b: TimelineEvent): number {
  return rank(a.pos.conv) - rank(b.pos.conv) || a.pos.offset - b.pos.offset || a.n - b.n;
}

export function mergeEvents(held: readonly TimelineEvent[], incoming: readonly TimelineEvent[], rank: ConvRank = SAME_RANK,
  keep: (event: TimelineEvent) => boolean = isMainLine): TimelineEvent[] {
  const have = new Set(held.map((event) => event.id));
  const fresh: TimelineEvent[] = [];
  for (const event of incoming) {
    if (!keep(event) || have.has(event.id)) continue;
    have.add(event.id);
    fresh.push(event);
  }
  if (fresh.length === 0) return held.slice();
  const merged = [...held, ...fresh];
  const last = held[held.length - 1];
  const inOrder = fresh.every((event, at) => (at === 0 ? last === undefined || byOrder(rank, last, event) < 0 : byOrder(rank, fresh[at - 1]!, event) < 0));
  return inOrder ? merged : merged.sort((a, b) => byOrder(rank, a, b));
}

export function trimFront(events: readonly TimelineEvent[], max: number = MAX_EVENTS): { kept: TimelineEvent[]; dropped: number } {
  const dropped = Math.max(0, events.length - max);
  return { kept: dropped ? events.slice(dropped) : events.slice(), dropped };
}

export function trimBack(events: readonly TimelineEvent[], max: number = MAX_EVENTS): { kept: TimelineEvent[]; dropped: TimelineEvent[] } {
  return events.length <= max ? { kept: events.slice(), dropped: [] } : { kept: events.slice(0, max), dropped: events.slice(max) };
}

export function oldestTurn(events: readonly TimelineEvent[]): number | null {
  for (const event of events) if (event.turn !== null) return event.turn;
  return null;
}

export interface IdPlace {
  conv: string;
  offset: number;
}

export function placeOfId(id: string): IdPlace | null {
  const parts = id.split(':');
  if (parts.length < 5) return null;
  const offset = Number(parts[parts.length - 3]);
  return Number.isInteger(offset) && offset >= 0 ? { conv: parts.slice(0, -4).join(':'), offset } : null;
}

export function offsetOfCursor(cursor: string | null): number | null {
  if (!cursor) return null;
  const offset = Number(cursor.split(':')[2]);
  return Number.isInteger(offset) && offset >= 0 ? offset : null;
}

export function isAgentLine(agentId: string): (event: TimelineEvent) => boolean {
  const thread = `agent:${agentId}`;
  return (event) => event.thread === thread && event.pos.file_key === agentId;
}
