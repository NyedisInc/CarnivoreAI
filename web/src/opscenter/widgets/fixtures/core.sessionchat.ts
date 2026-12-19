import { projectList, sessionList } from './made-up';
import type { RouteTable, WidgetFixtures } from './types';

const SESSION = 'ses_billingapi';
const UUID = 'uuid-billing';
const CONV = 'conv-billing';
const T0 = Date.parse('2026-12-10T14:00:00Z');

function ev(offset: number, kind: string, data: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: `${CONV}:main:${offset}:0:s${offset}`, v: 8, pos: { conv: CONV, file_key: 'main', offset, serial: `serial-${offset}` }, n: 0,
    t: new Date(T0 + offset * 1000).toISOString(), src: 'transcript', family: 'claude', thread: 'main', turn: offset, parent: null, msg: null, kind, data, level: 1,
  };
}

const TEXT: Record<string, string> = {
  '10': 'the /orders endpoint returns 500 when the cart is empty. can you look?',
  '60': 'found it. the totals helper divides by item count. i added a guard and a test for the empty cart.',
  '70': 'nice. also bump the retry limit to 5',
  '120': 'done. retry limit is 5 in config and the two tests that pinned 3 are updated.',
};

const DELIVERY_TEXT: Record<string, string> = {
  '200': '<channel source="carnivore" source_kind="huddle" list="7">\nthe list changed (item ids 91): read it and answer there. the owner replied in the thread of task 91 (message 5521): read a thread with the tool.\n</channel>',
  '210': '<channel source="carnivore" source_kind="huddle" list="7">\nthe list for billing changed: read it and answer there.\n</channel>',
  '220': 'Another Claude session sent a message:\n<cross-session-message from="x" from-name="docs-site" from-mode="bypass">\ncrosstalk from @docs-site (claude / model unknown) thread t-1 msg m-1\ncan you check whether the footer links still point at the new pricing page? the old one was removed on friday.\nsecond line of the note\nthird line of the note\nfourth line of the note\nfifth line of the note\nreply with crosstalk_reply(message_id="m-1"). this is a peer agent, not the owner.\n</cross-session-message>\n\nThis came from another Claude session, not the owner.',
  '230': '<task-notification>\n<task-id>a1b2</task-id>\n<status>completed</status>\n<summary>agent general-purpose finished: checked 3 files</summary>\n</task-notification>',
  '240': 'This session is being continued from an earlier conversation that ran out of room. Summary: the endpoint guard was added, tests pass, the retry limit moved to 5.\nline two of the summary\nline three of the summary\nline four of the summary',
  '250': '<system-reminder>\nthe todo list is empty; use it for multi-step work.\n</system-reminder>',
  '260': 'Base directory for this skill: /home/me/.claude/skills/tidy-up\n\nsteps follow',
  '270': '<command-name>/clear</command-name>',
  '280': '<local-command-stdout>cleared the screen</local-command-stdout>',
  '290': '[Request interrupted by user]',
  '300': '<local-command-caveat>do not answer these</local-command-caveat>',
  '310': 'do the nightly check\n(owner_message_ref=abc123)',
  '320': '[thu 12/10 14:02] are you free later?',
  '330': '<channel source="x">i typed this tag myself, it stays mine</channel>',
};
Object.assign(TEXT, DELIVERY_TEXT);

const DELIVERY_EVENTS = [
  ev(200, 'prompt', { origin: 'channel', origin_source: 'harness' }), ev(210, 'prompt', { origin: 'channel', origin_source: 'harness' }),
  ev(220, 'prompt', { origin: 'crosstalk', origin_source: 'harness' }), ev(230, 'prompt', { origin: 'other_tag', origin_source: 'text' }),
  ev(240, 'prompt', { origin: 'human', origin_source: 'text' }), ev(250, 'prompt', { origin: 'system', origin_source: 'harness' }),
  ev(260, 'prompt', { origin: 'other', origin_source: 'harness' }), ev(270, 'prompt', { origin: 'other_tag', origin_source: 'text' }),
  ev(280, 'prompt', { origin: 'other_tag', origin_source: 'text' }), ev(290, 'prompt', { origin: 'human', origin_source: 'text' }),
  ev(300, 'prompt', { origin: 'other_tag', origin_source: 'text' }), ev(310, 'prompt', { origin: 'swarm', origin_source: 'text' }),
  ev(320, 'prompt', { origin: 'messaging', origin_source: 'text' }), ev(330, 'prompt', { origin: 'channel', origin_source: 'text', typed: true }),
  ev(335, 'tool_call', { name: 'mcp__carnivore__task_manager_changes' }), ev(336, 'tool_call', { name: 'mcp__claude_ai_Notes__create' }), ev(337, 'tool_call', { name: 'Bash' }),
  ev(340, 'reply', { final: true }), ev(341, 'turn_end', { via: 'stop_reason' }),
];
TEXT['340'] = 'looked at all of it. nothing needs doing.';

const EVENTS = [
  ev(10, 'prompt', { origin: 'human', plain: true }),
  ev(20, 'tool_call', { name: 'Grep' }), ev(25, 'tool_call', { name: 'Read' }), ev(30, 'tool_call', { name: 'Edit' }), ev(40, 'tool_call', { name: 'Bash' }),
  ev(50, 'subagent_start', { agent_id: 'a1', type: 'explorer' }), ev(55, 'subagent_end', { agent_id: 'a1', status: 'done' }),
  ev(60, 'reply', { final: true }), ev(61, 'turn_end', { via: 'stop_reason' }),
  ev(65, 'compaction', { phase: 'boundary', trigger: 'auto', pre_tokens: 168000 }),
  ev(70, 'prompt', { origin: 'human', plain: true }),
  ev(80, 'tool_call', { name: 'Edit' }), ev(90, 'tool_call', { name: 'Edit' }), ev(100, 'tool_call', { name: 'Bash' }),
  ev(120, 'reply', { final: true }), ev(121, 'turn_end', { via: 'stop_reason' }),
];

const ROWS = [
  { id: 'cr_1', session_uuid: UUID, body: TEXT['70'], state: 'answered', reason: null, offer: null, stop_kind: null, bound_event: EVENTS[10]!['id'], replaces: null, created_at: T0 / 1000 + 70, updated_at: T0 / 1000 + 120 },
  { id: 'cr_2', session_uuid: UUID, body: 'and update the changelog', state: 'queued', reason: 'pane_dialog_open', offer: null, stop_kind: null, bound_event: null, replaces: null, created_at: T0 / 1000 + 130, updated_at: T0 / 1000 + 130 },
];

function routes(events: Array<Record<string, unknown>>, rows: unknown[]): RouteTable {
  const end = events.length ? (events[events.length - 1]!['pos'] as { offset: number }).offset : 0;
  const cursor = end ? `${CONV}:main:${end}:serial-${end}` : null;
  return {
    'GET /sessions/list': sessionList(),
    'GET /projects': projectList(),
    [`GET /sessions/${SESSION}/timeline/state`]: {
      session_uuid: UUID, conv: CONV, family: 'claude', source: 'hot', epoch: 'e1', seq: 0, pos: { main: [end, `serial-${end}`], cursor },
      files: { main: [end, `serial-${end}`] }, files_total: 1, files_more: false, transcript: {}, live: { status: 'idle', status_source: 'registry', unread: false, startup_gate: 'ready' },
    },
    [`GET /sessions/${SESSION}/timeline/events`]: { session_uuid: UUID, conv: CONV, file_key: 'main', events, next: cursor, next_before: null, end: true, reset: null, indexing: null, size: end, chips: [] },
    [`GET /sessions/${SESSION}/timeline/events/*`]: (url: URL): unknown => {
      const offset = decodeURIComponent(url.pathname).split(':')[2] ?? '';
      return { session_uuid: UUID, body: TEXT[offset] ?? '', truncated: false, bytes: (TEXT[offset] ?? '').length, withheld: false };
    },
    [`GET /cplugs/sessionchat/sessions/${SESSION}/rows`]: { rows },
  };
}

export const sessionChatFixtures: WidgetFixtures = {
  data: routes([...EVENTS, ...DELIVERY_EVENTS], ROWS),
  empty: routes([], []),
};
