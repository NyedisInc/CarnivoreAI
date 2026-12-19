import { describe, expect, test, vi } from 'vitest';
import { AgentNav, endOf, refOf, STALE_RUNNING_MS, statusOf, type AgentRef } from './agent-ref.svelte';
import { aev } from './fixtures/chat';
import { isAgentLine, mergeEvents } from './events';
import { ev } from './fixtures/chat';

const progress = (state: 'done' | 'failed' | 'running' | 'interrupted' | 'unknown') => ({ state, started: null, ended: null });
const parent = {} as never;

describe('statusOf', () => {
  test('failed and stopped come from the step, running while the step runs', () => {
    expect(statusOf(progress('failed'), [aev('a', 1, 'reply')])).toBe('failed');
    expect(statusOf(progress('interrupted'), [aev('a', 1, 'reply')])).toBe('stopped');
    expect(statusOf(progress('running'), [aev('a', 1, 'reply')])).toBe('running');
  });
  test('a finished step leaves it to the agent\'s own last line; nothing read yet is running, never a guess of done', () => {
    expect(statusOf(progress('done'), [])).toBe('running');
    expect(statusOf(progress('done'), [aev('a', 1, 'prompt'), aev('a', 2, 'tool_call')])).toBe('running');
    expect(statusOf(progress('done'), [aev('a', 1, 'prompt'), aev('a', 2, 'reply')])).toBe('done');
    expect(statusOf(progress('done'), [aev('a', 1, 'reply'), aev('a', 2, 'turn_end')])).toBe('done');
  });
});

describe('statusOf: a recorded end and a stale call', () => {
  const at = (ms: number): string => new Date(ms).toISOString();
  test('a background agent whose file has not changed for a long time and ends on a call stops reading running', () => {
    const now = Date.parse('2026-12-11T12:00:00Z');
    const quiet = [{ ...aev('a', 1, 'prompt'), t: at(now - STALE_RUNNING_MS - 1000) }, { ...aev('a', 2, 'tool_call'), t: at(now - STALE_RUNNING_MS - 500) }];
    expect(statusOf(progress('done'), quiet, { now })).toBe('stopped');
    const fresh = [{ ...aev('a', 1, 'prompt'), t: at(now - 1000) }, { ...aev('a', 2, 'tool_call'), t: at(now - 500) }];
    expect(statusOf(progress('done'), fresh, { now })).toBe('running');
    expect(statusOf(progress('done'), quiet)).toBe('running');
  });
  test('the end the chat above recorded says how it finished, over the agent\'s own last line', () => {
    const calls = [aev('a', 1, 'prompt'), aev('a', 2, 'tool_call')];
    expect(statusOf(progress('done'), calls, { ended: 'completed' })).toBe('done');
    expect(statusOf(progress('done'), calls, { ended: 'failed' })).toBe('failed');
    expect(statusOf(progress('done'), calls, { ended: 'killed' })).toBe('stopped');
    expect(statusOf(progress('running'), calls, { ended: 'completed' })).toBe('running');
  });
  test('endOf reads the newest end naming the agent and never a parked note', () => {
    const end = (id: string, data: Record<string, unknown>) => ({ ...ev(9, 'subagent_end'), id, data });
    expect(endOf([], 'a1')).toBeNull();
    expect(endOf([end('e1', { agent_id: 'a1', status: 'completed' }), end('e2', { agent_id: 'a2', status: 'failed' })], 'a1')).toBe('completed');
    expect(endOf([end('e1', { agent_id: 'a1', status: 'completed' }), end('e3', { agent_id: 'a1', parked: true, status: 'x' })], 'a1')).toBe('completed');
  });
});

describe('the stack follows a session, not a remount, and remembers what opened each view', () => {
  test('follow keeps the stack for the same session and clears it for another', () => {
    const nav = new AgentNav();
    nav.follow('ses_1');
    nav.open(refOf({ id: 'a1', thread: 'agent:a1' }, 's', 't', parent) as AgentRef);
    nav.follow('ses_1');
    expect(nav.depth).toBe(1);
    nav.follow('ses_2');
    expect(nav.depth).toBe(0);
  });
  test('back keeps the opener and the step once, for focus on the way back; clear forgets them', () => {
    const nav = new AgentNav();
    const opener = {} as HTMLElement;
    nav.open(refOf({ id: 'a1', thread: 'agent:a1' }, 'step-1', 't', parent) as AgentRef, opener);
    nav.back();
    expect(nav.takeReturn()).toEqual({ opener, stepId: 'step-1' });
    expect(nav.takeReturn()).toBeNull();
    nav.open(refOf({ id: 'a2', thread: 'agent:a2' }, 'step-2', 't', parent) as AgentRef, opener);
    nav.clear();
    expect(nav.takeReturn()).toBeNull();
  });
});

describe('refOf and the stack', () => {
  test('a step opens only an agent that is named and has a transcript', () => {
    expect(refOf(null, 's', 't', parent)).toBeNull();
    expect(refOf(undefined, 's', 't', parent)).toBeNull();
    expect(refOf({ id: 'a1', thread: null }, 's', 't', parent)).toBeNull();
    expect(refOf({ id: 'a1', thread: 'agent:a1' }, 's', 'title', parent)).toMatchObject({ agentId: 'a1', thread: 'agent:a1', stepId: 's', title: 'title' });
  });
  test('open stacks, an agent already open is not opened twice, back goes one level, clear empties', () => {
    const nav = new AgentNav();
    const a = refOf({ id: 'a1', thread: 'agent:a1' }, 's', 't', parent) as AgentRef;
    const b = refOf({ id: 'a2', thread: 'agent:a2' }, 's2', 't2', parent) as AgentRef;
    nav.open(a);
    nav.open(a);
    nav.open(b);
    expect(nav.stack.map((r) => r.agentId)).toEqual(['a1', 'a2']);
    nav.back();
    expect(nav.depth).toBe(1);
    nav.clear();
    expect(nav.depth).toBe(0);
  });
});

describe('the agent\'s own lines', () => {
  test('mergeEvents keeps only that agent\'s thread and file, never the main line or another agent', () => {
    const merged = mergeEvents([], [aev('a1', 5, 'prompt'), aev('a2', 6, 'reply'), ev(7, 'reply')], undefined, isAgentLine('a1'));
    expect(merged.map((e) => e.pos.file_key)).toEqual(['a1']);
  });
});

describe('the events query', () => {
  test('carries the thread, from_end and before only when asked', async () => {
    const seen: string[] = [];
    vi.doMock('../sdk', async (original) => ({ ...(await original<typeof import('../sdk')>()), authFetch: async (path: string) => { seen.push(path); return {}; } }));
    vi.resetModules();
    const { fetchEvents } = await import('./api');
    await fetchEvents('ses_1', { thread: 'agent:a1', fromEnd: true });
    await fetchEvents('ses_1', { thread: 'agent:a1', before: 'c:a1:5:x' });
    await fetchEvents('ses_1', { limit: 5 });
    expect(seen[0]).toContain('thread=agent%3Aa1');
    expect(seen[0]).toContain('from_end=true');
    expect(seen[1]).toContain('before=c%3Aa1%3A5%3Ax');
    expect(seen[2]).not.toContain('thread=');
    expect(seen[2]).not.toContain('from_end');
    vi.doUnmock('../sdk');
  });
});
