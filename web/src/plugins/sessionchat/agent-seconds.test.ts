import { describe, expect, test } from 'vitest';
import { agentSeconds } from './agent-ref.svelte';
import { aev } from './fixtures/chat';
import type { TimelineEvent } from './types';

const at = (event: TimelineEvent, seconds: number): TimelineEvent => ({ ...event, t: new Date(1_700_000_000_000 + seconds * 1000).toISOString() });
const launch = { state: 'done' as const, started: new Date(1_700_000_000_000).toISOString(), ended: new Date(1_700_000_000_100).toISOString() };
const endNotice = (seconds: number): TimelineEvent => at({ ...aev('x', 1, 'subagent_end', { agent_id: 'a1', status: 'completed' }), thread: 'main' }, seconds);

describe('agent run time', () => {
  test('the agent view measures its own first to last event, not the 0.1 s launch call', () => {
    const own = [at(aev('a1', 10, 'prompt'), 1), at(aev('a1', 20, 'tool_call'), 3), at(aev('a1', 30, 'reply'), 7)];
    expect(agentSeconds(launch, [], 'a1', { events: own, complete: true })).toBe(6);
  });

  test('a window that does not reach the file start begins at the launch instead of its first held event', () => {
    const own = [at(aev('a1', 20, 'tool_call'), 5), at(aev('a1', 30, 'reply'), 9)];
    expect(agentSeconds(launch, [], 'a1', { events: own, complete: false })).toBe(9);
  });

  test('without the agent file the end notice in the chat above ends it', () => {
    expect(agentSeconds(launch, [endNotice(12)], 'a1')).toBe(12);
  });

  test('a launch with no end yet has no time (never the 0.1 s of the launch call)', () => {
    expect(agentSeconds(launch, [], 'a1')).toBeNull();
    expect(agentSeconds(launch, [], 'a1', { events: [], complete: true })).toBeNull();
  });
});
