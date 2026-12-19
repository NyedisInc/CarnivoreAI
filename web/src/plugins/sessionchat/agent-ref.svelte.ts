import { getContext, setContext } from 'svelte';
import type { ChatView } from './chat-view';
import type { StepAgent } from './step-types';
import type { StepProgress } from './steps.svelte';
import type { TimelineEvent } from './types';

export interface AgentRef {
  key: string;
  agentId: string;
  thread: string;
  stepId: string;
  title: string;
  parent: ChatView;
}

export type AgentStatus = 'running' | 'done' | 'failed' | 'stopped';

export class AgentNav {
  stack = $state.raw<AgentRef[]>([]);
  private session: string | null = null;
  private readonly openers = new Map<string, HTMLElement | null>();
  private returnTo: { opener: HTMLElement | null; stepId: string } | null = null;

  get depth(): number {
    return this.stack.length;
  }

  follow(session: string): void {
    if (this.session !== null && this.session !== session) this.clear();
    this.session = session;
  }

  open(ref: AgentRef, opener: HTMLElement | null = null): void {
    if (this.stack.some((one) => one.key === ref.key)) return;
    this.openers.set(ref.key, opener);
    this.stack = [...this.stack, ref];
  }

  back(): void {
    const top = this.stack[this.stack.length - 1];
    if (top === undefined) return;
    this.returnTo = { opener: this.openers.get(top.key) ?? null, stepId: top.stepId };
    this.openers.delete(top.key);
    this.stack = this.stack.slice(0, -1);
  }

  takeReturn(): { opener: HTMLElement | null; stepId: string } | null {
    const held = this.returnTo;
    this.returnTo = null;
    return held;
  }

  clear(): void {
    this.openers.clear();
    this.returnTo = null;
    if (this.stack.length > 0) this.stack = [];
  }
}

const KEY = Symbol('sessionchat.agentnav');

export function provideAgentNav(nav: AgentNav | null): void {
  setContext(KEY, nav);
}

export function useAgentNav(): AgentNav | null {
  return getContext<AgentNav | null | undefined>(KEY) ?? null;
}

export function refOf(agent: StepAgent | null | undefined, stepId: string, title: string, parent: ChatView): AgentRef | null {
  if (!agent || agent.thread === null) return null;
  return { key: agent.id, agentId: agent.id, thread: agent.thread, stepId, title, parent };
}

export const STALE_RUNNING_MS = 15 * 60 * 1000;

function lastLine(events: readonly TimelineEvent[]): TimelineEvent | undefined {
  for (let at = events.length - 1; at >= 0; at -= 1) {
    const event = events[at]!;
    if (event.kind !== 'notice' && event.kind !== 'compaction') return event;
  }
  return undefined;
}

function endEvent(parentEvents: readonly TimelineEvent[], agentId: string): TimelineEvent | null {
  for (let at = parentEvents.length - 1; at >= 0; at -= 1) {
    const event = parentEvents[at]!;
    if (event.kind === 'subagent_end' && event.data['agent_id'] === agentId && event.data['parked'] !== true) return event;
  }
  return null;
}

export function endOf(parentEvents: readonly TimelineEvent[], agentId: string): string | null {
  const event = endEvent(parentEvents, agentId);
  if (event === null) return null;
  return typeof event.data['status'] === 'string' ? event.data['status'] : '';
}

export function agentSeconds(progress: Pick<StepProgress, 'started' | 'ended'> | null, parentEvents: readonly TimelineEvent[], agentId: string, own?: { events: readonly TimelineEvent[]; complete: boolean }): number | null {
  const stamp = (value: string | null | undefined): number => (value ? Date.parse(value) : NaN);
  const last = own ? lastLine(own.events) : undefined;
  const began = own?.complete && own.events[0] ? stamp(own.events[0].t) : stamp(progress?.started);
  const finished = last ? stamp(last.t) : stamp(endEvent(parentEvents, agentId)?.t);
  return Number.isFinite(began) && Number.isFinite(finished) && finished >= began ? (finished - began) / 1000 : null;
}

function endStatus(word: string): AgentStatus {
  if (word === 'failed' || word === 'error') return 'failed';
  return word === 'stopped' || word === 'cancelled' || word === 'canceled' || word === 'killed' ? 'stopped' : 'done';
}

export function statusOf(progress: StepProgress | null, events: readonly TimelineEvent[], opts: { ended?: string | null; now?: number } = {}): AgentStatus {
  if (progress?.state === 'failed') return 'failed';
  if (progress?.state === 'interrupted') return 'stopped';
  if (progress?.state === 'running') return 'running';
  if (opts.ended !== null && opts.ended !== undefined) return endStatus(opts.ended);
  const last = lastLine(events);
  if (progress?.state === 'done' && last === undefined) return 'running';
  if (last === undefined || last.kind === 'prompt' || last.kind === 'tool_call') {
    const at = last?.t ? Date.parse(last.t) : NaN;
    return opts.now !== undefined && Number.isFinite(at) && opts.now - at > STALE_RUNNING_MS ? 'stopped' : 'running';
  }
  return 'done';
}
