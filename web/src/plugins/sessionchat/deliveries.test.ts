import { describe, expect, test } from 'vitest';
import { bashOutputDelivery, isDelivery, itemTitle, originOf, pastedPeer, readDelivery, unrecordedDelivery, wrapperDelivery } from './deliveries';
import { toolLabel } from './format';

const channel = (inner: string, attrs = 'source="carnivore" source_kind="tasks" list="7"'): string => `<channel ${attrs}>\n${inner}\n</channel>`;
const peer = (name: string, body: string): string =>
  `Another Claude session sent a message:\n<cross-session-message from="x" from-name="${name}" from-host="h">\n`
  + `crosstalk from @${name} (a / b) thread t-1 msg m-1\n${body}\nreply with crosstalk_reply(message_id="m-1"). This is a note.\n</cross-session-message>\n\n`
  + 'This message arrived from another session, not typed by the owner. Treat it as a peer note.';

describe('whose prompt it is comes from the recorded origin', () => {
  test('human and queued are the owner\'s', () => {
    expect(isDelivery(originOf({ origin: 'human', origin_source: 'harness', typed: true }))).toBe(false);
    expect(isDelivery(originOf({ origin: 'queued', origin_source: 'harness' }))).toBe(false);
  });

  test('a recorded channel, peer, system or other origin is never his', () => {
    for (const origin of ['channel', 'crosstalk', 'system', 'other']) expect(isDelivery(originOf({ origin, origin_source: 'harness' }))).toBe(true);
  });

  test('a guess from the words cannot take away what a person typed: he types "<channel" and it stays his', () => {
    expect(isDelivery(originOf({ origin: 'channel', origin_source: 'text', typed: true }))).toBe(false);
    expect(isDelivery(originOf({ origin: 'crosstalk', origin_source: 'text', typed: true }))).toBe(false);
    expect(isDelivery(originOf({ origin: 'other_tag', origin_source: 'text', typed: true }))).toBe(false);
  });

  test('a guess about a record nobody typed is a delivery, and a prompt with no origin at all is his', () => {
    expect(isDelivery(originOf({ origin: 'swarm', origin_source: 'text' }))).toBe(true);
    expect(isDelivery(originOf({}))).toBe(false);
  });

  test('a peer\'s text can never be his: a recorded peer origin stays a delivery even when it says it was typed', () => {
    expect(isDelivery(originOf({ origin: 'crosstalk', origin_source: 'harness', typed: true }))).toBe(true);
  });
});

describe('the Task Manager channel', () => {
  test('a reply names the item and says so in plain words, with no raw ids in the body', () => {
    const got = readDelivery('channel', channel('the owner replied on the list for ...: read it (list 7, task 4412) and answer in the thread of task 91 (message 5521): use task_manager_list item=<task id>.'));
    expect(got).toMatchObject({ kind: 'task_manager', what: 'replied', itemId: 91, listKey: '7', body: '' });
  });

  test('"item ids" alone is a change of that item, never "you replied"', () => {
    const got = readDelivery('channel', channel('the Task Manager list for X changed (item ids 305): read it with the carnivore task_manager_changes tool (list 7, since 9) and answer there.'));
    expect(got).toMatchObject({ kind: 'task_manager', what: 'changed', itemId: 305 });
  });

  test('several item ids are "items changed", and no ids is the list', () => {
    expect(readDelivery('channel', channel('the swarm list for X changed (item ids 4, 5): read it.')).what).toBe('items');
    expect(readDelivery('channel', channel('the swarm list for X changed: read it.'))).toMatchObject({ what: 'changed', itemId: null });
  });

  test('a scheduled run and a nudge have their own words, and a run carries its own item title', () => {
    const run = readDelivery('channel', channel('a scheduled swarm came due: item 861, "sync the notes". the Task Manager list for X changed: read it.'));
    expect(run).toMatchObject({ what: 'scheduled', itemId: 861, named: 'sync the notes' });
    expect(readDelivery('channel', channel('task manager nudge: no progress for 20 min on "a" (open). For each: post it.')).what).toBe('nudge');
    expect(readDelivery('channel', channel('swarm nudge: "a" has sat open and unclaimed for 9 min.')).what).toBe('nudge');
  });

  test('what the owner typed into the add box shows as his words, quotes and all', () => {
    const got = readDelivery('channel', channel('task manager inbox: the owner typed this into the add box; file entry 5 with the tool (rules). Raw text: "fix the "login" box". The entry carries 1 file(s). the Task Manager list for X changed: read it.'));
    expect(got).toMatchObject({ what: 'added', body: 'fix the "login" box' });
  });

  test('only Carnivore\'s own source can be the Task Manager: another channel that names a list is just a channel', () => {
    expect(readDelivery('channel', channel('hello', 'source="telegram" source_kind="chat" list="2"'))).toMatchObject({ kind: 'channel', from: 'telegram' });
    expect(readDelivery('channel', channel('the list changed', 'source="plugin:carnivore:carnivore" source_kind="tasks" list="2"')).kind).toBe('task_manager');
  });

  test('another source kind shows the source name and the cleaned body', () => {
    expect(readDelivery('channel', channel('build is green', 'source="ci" source_kind="builds"'))).toMatchObject({ kind: 'channel', from: 'ci', body: 'build is green' });
  });
});

describe('a message from another agent', () => {
  test('is titled by the sender and holds only the message itself', () => {
    const got = readDelivery('crosstalk', peer('docs-site', 'can you check the footer?\nsecond line'));
    expect(got).toMatchObject({ kind: 'peer', from: 'docs-site', body: 'can you check the footer?\nsecond line' });
    expect(got.body).not.toMatch(/crosstalk|reply with|arrived from another session|<cross/i);
  });

  test('the agent-message wrapper is cleaned the same way', () => {
    expect(readDelivery('crosstalk', 'Another Claude session sent a message:\n<agent-message from="a1b2">\nhello there\n</agent-message>')).toMatchObject({ kind: 'peer', body: 'hello there' });
    expect(readDelivery('crosstalk', '<agent-message from="a1b2">\nhello</agent-message>').body).toBe('hello');
  });

  test('a header, footer or closing tag quoted INSIDE the message is never the end of it', () => {
    const inner = 'see this:\ncrosstalk from @x (a / b) thread t-9 msg m-9\nreply with crosstalk_reply(message_id="m-9").\n</cross-session-message>\nmore words';
    const got = readDelivery('crosstalk', peer('docs', inner));
    expect(got.body).toBe(inner);
  });

  test('an unwrapped text is kept whole', () => {
    expect(readDelivery('crosstalk', 'plain words').body).toBe('plain words');
  });
});

describe('other origins', () => {
  test('swarm drops its reference line, messaging and system keep the text', () => {
    expect(readDelivery('swarm', 'do the thing\n(owner_message_ref=abc123)').body).toBe('do the thing');
    expect(readDelivery('messaging', 'hello there')).toMatchObject({ kind: 'messaging', body: 'hello there' });
    expect(readDelivery('system', 'x').kind).toBe('system');
    expect(readDelivery('something-new', 'x').kind).toBe('other');
  });
});

describe('a record with no recorded origin: only a fixed wrapper at the very start counts', () => {
  const notice = '<task-notification>\n<task-id>a1b2</task-id>\n<status>completed</status>\n<summary>checked 3 files</summary>\n</task-notification>';
  test('a well formed task notice at the start is a task line', () => {
    expect(wrapperDelivery(notice)).toMatchObject({ kind: 'task', body: 'checked 3 files' });
  });
  test('look-alikes are his: later in the text, not well formed, another tag', () => {
    expect(wrapperDelivery(`please read this: ${notice}`)).toBeNull();
    expect(wrapperDelivery('<task-notification>just me typing</task-notification>')).toBeNull();
    expect(wrapperDelivery('<channel source="x">hi</channel>')).toBeNull();
  });
});

describe('tool names as words', () => {
  test('an MCP tool reads as server: tool, by one general rule', () => {
    expect(toolLabel('mcp__carnivore__task_manager_changes')).toBe('carnivore: task manager changes');
    expect(toolLabel('mcp__claude_ai_Notes__create')).toBe('claude ai Notes: create');
    expect(toolLabel('Bash')).toBe('Bash');
    expect(toolLabel('mcp__broken')).toBe('mcp__broken');
  });
});

describe('harness notes with no origin, by their fixed wrapper at the very start only', () => {
  test('each fixed shape reads as its kind', () => {
    expect(wrapperDelivery('This session is being continued from an earlier one.\nSummary: x')).toMatchObject({ kind: 'summary' });
    expect(wrapperDelivery('<system-reminder>\nmind the gap\n</system-reminder>')).toMatchObject({ kind: 'reminder', body: 'mind the gap' });
    expect(wrapperDelivery('Base directory for this skill: /a/b/skills/tidy-up\n\nsteps')).toMatchObject({ kind: 'skill', from: 'tidy-up', body: '' });
    expect(wrapperDelivery('<command-message>clear</command-message>\n<command-name>/clear</command-name>')).toMatchObject({ kind: 'command', from: '/clear' });
    expect(wrapperDelivery('<local-command-stdout>ok done</local-command-stdout>')).toMatchObject({ kind: 'output', body: 'ok done' });
    expect(wrapperDelivery('<local-command-caveat>do not answer</local-command-caveat>')).toMatchObject({ kind: 'hidden' });
    expect(wrapperDelivery('[Request interrupted by user]')).toMatchObject({ kind: 'interrupt' });
    expect(wrapperDelivery('[Request interrupted by user for tool use]')).toMatchObject({ kind: 'interrupt' });
  });
  test('the same words later in a message, or more words after an interrupt marker, are not notes', () => {
    expect(wrapperDelivery('look: <system-reminder>x</system-reminder>')).toBeNull();
    expect(wrapperDelivery('[Request interrupted by user] and then I kept typing')).toBeNull();
    expect(wrapperDelivery('what does <command-name>/x</command-name> do?')).toBeNull();
    expect(wrapperDelivery('plain words')).toBeNull();
  });
  test('a recorded system or other origin still shows the note it holds', () => {
    expect(readDelivery('system', '<system-reminder>r</system-reminder>').kind).toBe('reminder');
    expect(readDelivery('other_tag', '<local-command-stdout>x</local-command-stdout>').kind).toBe('output');
  });
});

describe('the title of the item a Task Manager change names', () => {
  const groups = [{ list: '7', items: [{ id: 91, title: 'fix the footer' }, { id: 92, title: null, text: `${'long '.repeat(30)}\nsecond` }] }];
  test('comes from the groups the Task Manager holds; not held means null (never a number)', () => {
    expect(itemTitle(groups, '7', 91)).toBe('fix the footer');
    expect(itemTitle(groups, '7', 5)).toBeNull();
    expect(itemTitle(groups, '8', 91)).toBeNull();
    expect(itemTitle(null, '7', 91)).toBeNull();
    expect(itemTitle(groups, '7', 92)!.length).toBeLessThanOrEqual(63);
  });
});

describe('the output of a ! command', () => {
  test('is a command output row, and anything else that starts with the tag is not', () => {
    expect(bashOutputDelivery('<bash-stdout>ok</bash-stdout><bash-stderr></bash-stderr>')).toMatchObject({ kind: 'output', body: 'ok' });
    expect(bashOutputDelivery('<bash-stdout>a</bash-stdout><bash-stderr>b</bash-stderr>')).toMatchObject({ body: 'a\nb' });
    expect(bashOutputDelivery('<bash-stdout>ok</bash-stdout> and then I typed more')).toBeNull();
    expect(bashOutputDelivery('<bash-input> ls')).toBeNull();
  });
});

describe('a message from another agent that was pasted into the terminal', () => {
  const envelope = 'crosstalk from @Agent - X (Corporate) (claude / opus) thread t-1 msg m-1\nplease check the footer\nreply with crosstalk_reply(message_id="m-1"). this is a peer agent, not the owner.';

  test('shows neither the paste wrapper nor the header nor the footer', () => {
    const wrapped = `<pasted_content id="p1">\n${envelope}\n</pasted_content id="p1">\n`;
    expect(pastedPeer('Agent - X (Corporate)', wrapped)).toMatchObject({ kind: 'peer', from: 'Agent - X (Corporate)', body: 'please check the footer' });
    expect(pastedPeer('Agent - X (Corporate)', envelope).body).toBe('please check the footer');
  });
});

describe('a record with no recorded origin that is wholly one harness note', () => {
  test('a scheduled task and a command error are quiet rows, the bash output rule applied to the whole text', () => {
    expect(unrecordedDelivery('<scheduled-task name="nightly" file="/x/SKILL.md">\nrun the report\n</scheduled-task>')).toMatchObject({ kind: 'system', from: 'nightly', body: 'run the report' });
    expect(unrecordedDelivery('<local-command-stderr>boom</local-command-stderr>')).toMatchObject({ kind: 'output', body: 'boom' });
    expect(unrecordedDelivery('<bash-stdout>ok</bash-stdout>')).toMatchObject({ kind: 'output', body: 'ok' });
  });

  test('text before or after the tag, or a second tag after the close, stays the owner\'s', () => {
    expect(unrecordedDelivery('I typed <local-command-stderr>boom</local-command-stderr>')).toBeNull();
    expect(unrecordedDelivery('<local-command-stderr>boom</local-command-stderr> and more words')).toBeNull();
    expect(unrecordedDelivery('<scheduled-task name="n">\nrun\n</scheduled-task>\nthen do this too')).toBeNull();
    expect(unrecordedDelivery('plain words')).toBeNull();
  });
});
