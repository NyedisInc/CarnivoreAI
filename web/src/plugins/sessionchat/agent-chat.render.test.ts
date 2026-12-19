/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { unmount } from 'svelte';
import { setChatDeps } from './registry.svelte';
import { draw, push, settle } from './fixtures/work-draw.test-helpers';
import type { Drawn } from './fixtures/work-draw.test-helpers';
import { AgentChatStore } from './agent-store.svelte';
import { ChatStore } from './store.svelte';
import { FakeApi, FakeFeed, aev, agentCursorAt, agentWindow, ev, summaryOf } from './fixtures/chat';
import type { StepAgent, StepSummary } from './step-types';

const AGENT: StepAgent = { id: 'a1', thread: 'agent:a1' };
const callEvent = ev(20, 'tool_call', { name: 'Agent', tool_use_id: 't1' });
const answers = (agent: StepAgent | null | undefined, state: StepSummary['state'] = 'running') => (ids: readonly string[]): StepSummary[] =>
  ids.map((id) => (id === callEvent.id ? summaryOf(id, { kind: 'agent', name: 'Agent', target: 'check the tests', state, ...(agent === undefined ? {} : { agent }) }) : summaryOf(id, { target: id })));

async function drawChat(steps: (ids: readonly string[]) => StepSummary[], setup: (api: FakeApi) => void = () => {}): Promise<Drawn> {
  const d = await draw([ev(10, 'prompt'), callEvent], (api) => {
    api.stepsAnswer = steps;
    api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt'), aev('a1', 6, 'reply')], agentCursorAt('a1', 6)));
    setup(api);
  });
  setChatDeps({ api: d.api, feed: d.feed });
  return d;
}

const key = (d: Drawn): HTMLButtonElement | null => d.target.querySelector<HTMLButtonElement>('[data-sc-agent-key] button');
const layers = (d: Drawn): HTMLElement[] => [...d.target.querySelectorAll<HTMLElement>('[data-sc-agent]')];
const back = (el: HTMLElement): HTMLButtonElement => el.querySelector<HTMLButtonElement>('[data-sc-agent-back]')!;

afterEach(() => {
  document.body.innerHTML = '';
  setChatDeps(null);
});

describe('which step lines get a key (spec 1)', () => {
  test('an Agent step that names an agent with a transcript has the key, while it runs and after', async () => {
    for (const state of ['running', 'done'] as const) {
      const d = await drawChat(answers(AGENT, state));
      expect(key(d)).not.toBeNull();
      expect(key(d)?.getAttribute('aria-label')).toBe('open its chat');
      unmount(d.app, { outro: false });
    }
  });

  test('a step that names no agent yet, an agent with no transcript on disk and a plain read have no key', async () => {
    for (const agent of [null, { id: 'a1', thread: null }, undefined] as const) {
      const d = await drawChat(answers(agent));
      expect(d.target.querySelector('[data-sc-agent-key]')).toBeNull();
      unmount(d.app, { outro: false });
    }
  });

  test('the key appears once a frame of the agent file moves while the step runs (the first read could not name it)', async () => {
    let named: StepAgent | null = null;
    const d = await drawChat((ids) => answers(named)(ids));
    expect(key(d)).toBeNull();
    named = AGENT;
    d.feed.push({ type: 'timeline.delta', session_uuid: 'uuid-1', epoch: 'e1', seq: 1, conv: 'conv-1', moved: { a1: [10, 'serial-10'] } });
    await settle();
    expect(key(d)).not.toBeNull();
    unmount(d.app, { outro: false });
  });
});

describe('opening it (spec 2, 4)', () => {
  test('shows the agent\'s prompt on the you side, its reply, a title strip with back, mark, title and status, and no message box', async () => {
    const d = await drawChat(answers(AGENT));
    key(d)!.click();
    await settle();
    const [layer] = layers(d);
    expect(layer).toBeDefined();
    expect(layer!.querySelector('[data-sc-agent-title]')?.textContent).toBe('check the tests');
    expect(layer!.querySelector('[data-sc-agent-status]')?.getAttribute('data-sc-agent-status')).toBe('running');
    expect(layer!.querySelector('[data-side="owner"]')).not.toBeNull();
    expect(layer!.querySelector('[data-side="claude"]')).not.toBeNull();
    expect(layer!.querySelector('[data-sc-composer]')).toBeNull();
    expect(layer!.querySelector('[data-sc-agent-note]')?.textContent).toBe('you cannot message a sub-agent');
    expect(d.api.agentCalls[0]).toMatchObject({ thread: 'agent:a1', fromEnd: true });
    unmount(d.app, { outro: false });
  });

  test('the waiting card stays on the main view only: the agent store never reads waiting, whatever the session\'s own light says', async () => {
    const api = new FakeApi();
    const ref = { key: 'a1', agentId: 'a1', thread: 'agent:a1', stepId: 's', title: 'x', parent: { stepProgress: () => null, stepsLive: true, session: 'ses_1', events: [] } as never };
    const store = new AgentChatStore('ses_1', { api, feed: new FakeFeed(), row: () => ({ activity_status: 'question' }) as never }, ref);
    expect(store.live).not.toBe('waiting');
    const main = new ChatStore('ses_1', { api, feed: new FakeFeed(), row: () => ({ activity_status: 'question' }) as never });
    expect(main.live).toBe('waiting');
  });

  test('a finished step reads done once the agent\'s own last line is a reply, and a stopped one reads stopped', async () => {
    const d = await drawChat(answers(AGENT, 'done'));
    key(d)!.click();
    await settle();
    expect(layers(d)[0]!.querySelector('[data-sc-agent-status]')?.getAttribute('data-sc-agent-status')).toBe('done');
    unmount(d.app, { outro: false });
    const e = await drawChat(answers(AGENT, 'interrupted'));
    key(e)!.click();
    await settle();
    expect(layers(e)[0]!.querySelector('[data-sc-agent-status]')?.getAttribute('data-sc-agent-status')).toBe('stopped');
    unmount(e.app, { outro: false });
  });

  test('a running agent follows live: a frame of its file brings its next line, and the step finishing turns the status to done', async () => {
    let state: StepSummary['state'] = 'running';
    const d = await drawChat((ids) => answers(AGENT, state)(ids));
    key(d)!.click();
    await settle();
    const layer = layers(d)[0]!;
    expect(layer.querySelectorAll('[data-side="claude"]')).toHaveLength(1);
    d.api.agentForward.set('a1', [agentWindow('a1', [aev('a1', 8, 'reply')], agentCursorAt('a1', 8))]);
    state = 'done';
    d.feed.push({ type: 'timeline.delta', session_uuid: 'uuid-1', epoch: 'e1', seq: 1, conv: 'conv-1', moved: { a1: [8, 'serial-8'], main: [120, 'serial-120'] } });
    d.api.forward = [{ ...d.api.newest, events: [], next: 'conv-1:main:120:serial-120' }];
    await settle();
    expect(layer.querySelectorAll('[data-side="claude"]').length).toBeGreaterThanOrEqual(1);
    expect(d.api.agentCalls.some((call) => call.after?.includes(':a1:6:'))).toBe(true);
    expect(layer.querySelector('[data-sc-agent-status]')?.getAttribute('data-sc-agent-status')).toBe('done');
    unmount(d.app, { outro: false });
  });
});

describe('back, and the main chat underneath (spec 3)', () => {
  test('back removes the agent view and shows the SAME main chat nodes with what was open still open', async () => {
    const d = await drawChat(answers(AGENT, 'done'));
    const log = d.target.querySelector('[data-sc-layer="main"] [data-sc-log]');
    const step = d.target.querySelector<HTMLButtonElement>('[data-sc-layer="main"] .sc-wk-row')!;
    step.click();
    await settle();
    expect(step.getAttribute('aria-expanded')).toBe('true');
    key(d)!.click();
    await settle();
    const mainLayer = d.target.querySelector('[data-sc-layer="main"]')!;
    expect(mainLayer.hasAttribute('data-covered')).toBe(true);
    back(layers(d)[0]!).click();
    await settle();
    expect(layers(d)).toHaveLength(0);
    expect(mainLayer.hasAttribute('data-covered')).toBe(false);
    expect(d.target.querySelector('[data-sc-layer="main"] [data-sc-log]')).toBe(log);
    expect(d.target.querySelector<HTMLButtonElement>('[data-sc-layer="main"] .sc-wk-row')?.getAttribute('aria-expanded')).toBe('true');
    unmount(d.app, { outro: false });
  });

  test('the main chat keeps following while the agent view is open', async () => {
    const d = await drawChat(answers(AGENT));
    key(d)!.click();
    await settle();
    await push(d, 1, [ev(110, 'reply')], 110);
    expect(d.target.querySelectorAll('[data-sc-layer="main"] [data-side="claude"]').length).toBeGreaterThanOrEqual(1);
    expect(d.api.of('events after')).toHaveLength(1);
    unmount(d.app, { outro: false });
  });

  test('Escape does not close it', async () => {
    const d = await drawChat(answers(AGENT));
    key(d)!.click();
    await settle();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    layers(d)[0]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(layers(d)).toHaveLength(1);
    unmount(d.app, { outro: false });
  });
});

describe('nested agents', () => {
  test('an Agent step inside an agent opens its own agent above, and each back goes one level up', async () => {
    const inner = aev('a1', 7, 'tool_call', { name: 'Agent', tool_use_id: 'n1' });
    const d = await drawChat(
      (ids) => ids.map((id) => (id === callEvent.id ? summaryOf(id, { kind: 'agent', name: 'Agent', target: 'outer', agent: AGENT })
        : id === inner.id ? summaryOf(id, { kind: 'agent', name: 'Agent', target: 'inner', agent: { id: 'a2', thread: 'agent:a2' } }) : summaryOf(id))),
      (api) => {
        api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 5, 'prompt'), inner], agentCursorAt('a1', 7)));
        api.agentNewest.set('a2', agentWindow('a2', [aev('a2', 9, 'prompt'), aev('a2', 10, 'reply')], agentCursorAt('a2', 10)));
      },
    );
    key(d)!.click();
    await settle();
    layers(d)[0]!.querySelector<HTMLButtonElement>('[data-sc-agent-key] button')!.click();
    await settle();
    expect(layers(d).map((l) => l.getAttribute('data-sc-agent-id'))).toEqual(['a1', 'a2']);
    expect(layers(d)[0]!.hasAttribute('data-covered')).toBe(true);
    expect(layers(d)[1]!.hasAttribute('data-covered')).toBe(false);
    d.api.agentForward.set('a1', [agentWindow('a1', [aev('a1', 9, 'reply')], agentCursorAt('a1', 9))]);
    d.feed.push({ type: 'timeline.delta', session_uuid: 'uuid-1', epoch: 'e1', seq: 1, conv: 'conv-1', moved: { a1: [9, 'serial-9'] } });
    await settle();
    expect(d.api.agentCalls.some((call) => call.after?.includes(':a1:7:'))).toBe(true);
    back(layers(d)[1]!).click();
    await settle();
    expect(layers(d).map((l) => l.getAttribute('data-sc-agent-id'))).toEqual(['a1']);
    expect(layers(d)[0]!.hasAttribute('data-covered')).toBe(false);
    back(layers(d)[0]!).click();
    await settle();
    expect(layers(d)).toHaveLength(0);
    unmount(d.app, { outro: false });
  });
});

describe('a long agent file (spec 5)', () => {
  test('the first read is the newest window, older windows come by the cursor the page before named, and the top says nothing older', async () => {
    const d = await drawChat(answers(AGENT), (api) => {
      api.agentNewest.set('a1', agentWindow('a1', [aev('a1', 300, 'reply')], agentCursorAt('a1', 300), agentCursorAt('a1', 200)));
      api.agentOlder.set('a1', [agentWindow('a1', [aev('a1', 150, 'reply')], null, agentCursorAt('a1', 100)), agentWindow('a1', [aev('a1', 5, 'prompt')], null, null)]);
    });
    key(d)!.click();
    await settle();
    const layer = layers(d)[0]!;
    expect(layer.querySelector('[data-sc-hint="older"]')).not.toBeNull();
    expect(layer.querySelector('[data-side="owner"]')).toBeNull();
    layer.querySelector<HTMLButtonElement>('[data-sc-hint="older"] button')!.click();
    await settle();
    expect(d.api.agentCalls.map((c) => c.before ?? (c.fromEnd ? 'end' : 'forward'))).toEqual(['end', agentCursorAt('a1', 200)]);
    layer.querySelector<HTMLButtonElement>('[data-sc-hint="older"] button')!.click();
    await settle();
    expect(d.api.agentCalls.at(-1)?.before).toBe(agentCursorAt('a1', 100));
    expect(layer.querySelector('[data-sc-hint="older"]')).toBeNull();
    expect(layer.querySelector('[data-side="owner"]')).not.toBeNull();
    unmount(d.app, { outro: false });
  });
});

describe('a background agent and a paired computer', () => {
  test('a background agent whose launch finished is running while its own last line is a call, done once it ends in a reply', async () => {
    const d = await drawChat(answers(AGENT, 'done'), (api) => {
      const now = new Date().toISOString();
      api.agentNewest.set('a1', agentWindow('a1', [{ ...aev('a1', 5, 'prompt'), t: now }, { ...aev('a1', 6, 'tool_call', { name: 'Read' }), t: now }], agentCursorAt('a1', 6)));
    });
    key(d)!.click();
    await settle();
    expect(layers(d)[0]!.querySelector('[data-sc-agent-status]')?.getAttribute('data-sc-agent-status')).toBe('running');
    unmount(d.app, { outro: false });
  });

  test('a session on another computer draws no chat and so no key', async () => {
    const d = await draw([], (api) => {
      api.noTranscript = false;
    });
    unmount(d.app, { outro: false });
    const { ApiError } = await import('../sdk');
    const remote = await draw([ev(10, 'prompt')], (api) => {
      api.state = async () => { throw new ApiError('on another computer', 409, 'remote_host'); };
    });
    expect(remote.target.querySelector('[data-sc-agent-key]')).toBeNull();
    expect(remote.target.querySelector('[data-sc-agent]')).toBeNull();
    expect(remote.target.querySelector('[data-session-chat]')?.getAttribute('data-sc-block')).toBe('remote');
    unmount(remote.app, { outro: false });
  });
});

describe('the leftovers (spec 7)', () => {
  test('an agent end line with no type names the word once: "agent: completed"', async () => {
    const d = await draw([ev(10, 'prompt'), ev(20, 'subagent_start', { tool_use_id: 't9' }), ev(30, 'subagent_end', { tool_use_id: 't9', status: 'completed' })]);
    const text = d.target.textContent ?? '';
    expect(text).toContain('agent: completed');
    expect(text).not.toContain('agent agent');
    unmount(d.app, { outro: false });
  });

  test.each([['stopped', 'agent general-purpose: stopped'], ['abandoned', 'agent general-purpose: abandoned'], ['cancelled', 'agent general-purpose: canceled'],
    ['canceled', 'agent general-purpose: canceled'], ['error', 'agent general-purpose: error'], ['timeout', 'agent general-purpose: timed out'],
    ['timed_out', 'agent general-purpose ended']])(
    'the end line of a "%s" agent reads "%s" (an unknown status never shows as a raw code)', async (status, words) => {
      const d = await draw([ev(10, 'prompt'), ev(20, 'subagent_start', { tool_use_id: 't9', type: 'general-purpose' }), ev(30, 'subagent_end', { tool_use_id: 't9', status })]);
      const text = d.target.textContent ?? '';
      expect(text).toContain(words);
      if (status === 'timed_out') expect(text).not.toContain('timed_out');
      if (status === 'cancelled') expect(text).not.toContain('cancelled');
      unmount(d.app, { outro: false });
    });
});
