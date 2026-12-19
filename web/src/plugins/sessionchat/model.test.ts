import { describe, expect, test } from 'vitest';
import { buildConversation } from './model';
import { mergeEvents, trimFront } from './events';
import { ev, row } from './fixtures/chat';
import type { ChatItem } from './types';

const kinds = (items: ChatItem[]): string[] => items.map((item) => (item.kind === 'message' ? `${item.side}${item.row ? ':row' : ''}` : item.kind));

describe('a sent message and its own transcript prompt', () => {
  test('are ONE bubble: the prompt event draws as the row, and the row draws nowhere else', () => {
    const prompt = ev(10, 'prompt', { origin: 'human' });
    const { items } = buildConversation([prompt, ev(20, 'reply')], [row('r1', 'delivered', { bound_event: prompt.id })], 'work');
    expect(kinds(items)).toEqual(['owner:row', 'claude']);
    expect(items.filter((item) => item.kind === 'message' && item.row?.id === 'r1')).toHaveLength(1);
  });

  test('a row that is not bound yet draws once, after the conversation, in send order', () => {
    const { items } = buildConversation([ev(10, 'prompt')], [row('a', 'queued'), row('b', 'sending')], 'work');
    expect(kinds(items)).toEqual(['owner', 'owner:row', 'owner:row']);
    expect(items.slice(1).map((item) => (item.kind === 'message' ? item.row?.id : null))).toEqual(['a', 'b']);
  });

  test('a row bound to a prompt not read yet still draws (it does not blink out between the receipt and the read)', () => {
    const { items } = buildConversation([ev(10, 'prompt')], [row('r', 'delivered', { bound_event: ev(900, 'prompt').id })], 'work');
    expect(kinds(items)).toEqual(['owner', 'owner:row']);
  });

  test('a row bound to a prompt older than the window waits for its page instead of drawing twice', () => {
    const { items } = buildConversation([ev(500, 'prompt')], [row('r', 'answered', { bound_event: ev(10, 'prompt').id })], 'work');
    expect(kinds(items)).toEqual(['owner']);
  });

  test('a message replaced by "send again" is history only', () => {
    const { items } = buildConversation([], [row('old', 'superseded'), row('new', 'queued', { replaces: 'old' })], 'work');
    expect(items.map((item) => (item.kind === 'message' ? item.row?.id : ''))).toEqual(['new']);
  });
});

describe('levels', () => {
  const events = [
    ev(10, 'prompt'), ev(20, 'tool_call', { name: 'Bash' }), ev(30, 'tool_call', { name: 'Bash' }), ev(40, 'tool_call', { name: 'Edit' }),
    ev(50, 'reply'), ev(60, 'turn_end'),
  ];

  test('work folds a run of tool calls into one line with counts', () => {
    const { items } = buildConversation(events, [], 'work');
    expect(kinds(items)).toEqual(['owner', 'tools', 'claude']);
    const run = items[1];
    expect(run?.kind === 'tools' && run.calls).toBe(3);
    expect(run?.kind === 'tools' && run.byTool).toEqual([['Bash', 2], ['Edit', 1]]);
    expect(run?.kind === 'tools' && run.seconds).toBe(20);
  });

  test('talk has no tool line', () => {
    expect(kinds(buildConversation(events, [], 'talk').items)).toEqual(['owner', 'claude']);
  });

  test('two runs split by a reply are two lines', () => {
    const { items } = buildConversation([ev(1, 'tool_call', { name: 'A' }), ev(2, 'reply'), ev(3, 'tool_call', { name: 'B' })], [], 'work');
    expect(kinds(items)).toEqual(['tools', 'claude', 'tools']);
  });

  test('the newest run of an open turn is open', () => {
    const { items } = buildConversation([ev(1, 'prompt'), ev(2, 'tool_call', { name: 'A' })], [], 'work', { working: true });
    expect(items.at(-1)?.kind === 'tools' && items.at(-1)).toMatchObject({ open: true });
  });
});

describe('dividers, agents and background jobs', () => {
  test('compaction, clear, continued and rewind each make a divider at work and none at talk', () => {
    const events = [
      ev(1, 'compaction', { phase: 'boundary', trigger: 'auto', pre_tokens: 168000 }), ev(2, 'compaction', { phase: 'summary' }),
      ev(3, 'command', { name: '/clear', part: 'invocation' }), ev(4, 'conversation_switch', { how: 'continued' }), ev(5, 'rewind', {}),
    ];
    const work = buildConversation(events, [], 'work').items;
    expect(work.map((item) => (item.kind === 'divider' ? item.what : item.kind))).toEqual(['compaction', 'clear', 'continued', 'rewind']);
    expect(work[0]).toMatchObject({ detail: 'auto 168k' });
    expect(buildConversation(events, [], 'talk').items).toEqual([]);
  });

  test('an agent end names the agent its start named', () => {
    const { items } = buildConversation([ev(1, 'subagent_start', { agent_id: 'a1', type: 'explorer' }), ev(2, 'subagent_end', { agent_id: 'a1', status: 'completed' })], [], 'work');
    expect(items.map((i) => (i.kind === 'agent' ? `${i.phase} ${i.agentType} ${i.status ?? ''}`.trim() : ''))).toEqual(['start explorer', 'end explorer completed']);
  });

  test('an Agent call and its own start line are ONE step in ONE run: the start neither splits the run nor draws twice', () => {
    const events = [ev(1, 'tool_call', { name: 'Bash', tool_use_id: 'b1' }), ev(2, 'tool_call', { name: 'Agent', tool_use_id: 't9' }),
      ev(3, 'subagent_start', { tool_use_id: 't9', agent_id: 'a9', type: 'builder' }), ev(4, 'tool_call', { name: 'Read', tool_use_id: 'r1' }),
      ev(5, 'subagent_end', { tool_use_id: 't9', agent_id: 'a9', status: 'completed' })];
    const { items } = buildConversation(events, [], 'work');
    expect(items.map((i) => i.kind)).toEqual(['tools', 'agent']);
    expect(items[0]).toMatchObject({ calls: 3 });
    expect(items[1]).toMatchObject({ phase: 'end', agentType: 'builder', status: 'completed' });
  });

  test('background start and end are lines', () => {
    const { items } = buildConversation([ev(1, 'bg_start', { bg_kind: 'shell' }), ev(2, 'bg_end', { bg_kind: 'shell', status: 'stopped' })], [], 'work');
    expect(items.map((i) => i.kind)).toEqual(['background', 'background']);
  });

  test('an api error shows at talk', () => {
    expect(buildConversation([ev(1, 'notice', { what: 'api_error' }), ev(2, 'notice', { what: 'hook' })], [], 'talk').items.map((i) => i.kind)).toEqual(['notice']);
  });
});

describe('what the session is doing', () => {
  test('a tool run is open only while the listing says the session works (a transcript tail alone never says it)', () => {
    const events = [ev(1, 'prompt'), ev(2, 'tool_call', { name: 'A' })];
    expect(buildConversation(events, [], 'work').items.at(-1)).toMatchObject({ kind: 'tools', open: false });
    expect(buildConversation(events, [], 'work', { working: true }).items.at(-1)).toMatchObject({ kind: 'tools', open: true });
  });

  test('a turn end closes the run even while working', () => {
    expect(buildConversation([ev(1, 'tool_call', { name: 'A' }), ev(2, 'turn_end')], [], 'work', { working: true }).items.at(-1)).toMatchObject({ open: false });
  });
});

describe('the window', () => {
  test('merge keeps file order whatever order pages arrive in, and drops repeats, other threads and abandoned lines', () => {
    const merged = mergeEvents([ev(30, 'reply')], [ev(10, 'prompt'), ev(30, 'reply'), ev(20, 'reply', {}, { thread: 'agent:x' }), ev(25, 'reply', {}, { abandoned: true }), ev(5, 'prompt')]);
    expect(merged.map((e) => e.pos.offset)).toEqual([5, 10, 30]);
  });

  test('events of one line keep their index order', () => {
    const merged = mergeEvents([], [ev(10, 'reply', {}, { n: 1 }), ev(10, 'prompt', {}, { n: 0 })]);
    expect(merged.map((e) => e.n)).toEqual([0, 1]);
  });

  test('trimming drops the oldest and counts them', () => {
    const { kept, dropped } = trimFront([ev(1, 'prompt'), ev(2, 'prompt'), ev(3, 'prompt')], 2);
    expect([kept.map((e) => e.pos.offset), dropped]).toEqual([[2, 3], 1]);
  });
});

describe('a prompt the owner did not type is not his bubble', () => {
  const deliveries = (data: Record<string, unknown>) => buildConversation([ev(10, 'prompt', data)], [], 'talk').items;

  test('a recorded channel or peer origin is a delivery row, on nobody\'s side', () => {
    for (const origin of ['channel', 'crosstalk', 'system', 'other']) {
      const [item] = deliveries({ origin, origin_source: 'harness', plain: false });
      expect(item).toMatchObject({ kind: 'message', side: 'delivery', origin });
    }
  });

  test('what the owner typed stays his, even when his words contain a tag', () => {
    expect(deliveries({ origin: 'human', origin_source: 'harness', typed: true })[0]).toMatchObject({ side: 'owner' });
    expect(deliveries({ origin: 'channel', origin_source: 'text', typed: true })[0]).toMatchObject({ side: 'owner', origin: null });
  });

  test('a sent message (a chat row) is his whatever the transcript guessed about its words', () => {
    const prompt = ev(10, 'prompt', { origin: 'channel', origin_source: 'text' });
    expect(kinds(buildConversation([prompt], [row('r1', 'delivered', { bound_event: prompt.id })], 'work').items)).toEqual(['owner:row']);
  });
});
