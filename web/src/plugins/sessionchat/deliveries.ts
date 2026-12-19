
import { isCarnivoreSource, taskManagerDelivery } from './task-delivery';

const OWNER_ORIGINS: ReadonlySet<string> = new Set(['human', 'queued']);

export type DeliveryKind =
  | 'task_manager' | 'peer' | 'channel' | 'swarm' | 'messaging' | 'task' | 'system' | 'other'
  | 'summary' | 'reminder' | 'skill' | 'command' | 'output' | 'interrupt' | 'hidden';

export interface Delivery {
  kind: DeliveryKind;
  from: string | null;
  what: 'replied' | 'changed' | 'items' | 'scheduled' | 'nudge' | 'added' | null;
  itemId: number | null;
  listKey: string | null;
  named: string | null;
  body: string;
}

export interface PromptOrigin {
  origin: string | null;
  source: string | null;
  typed: boolean | null;
}

export function originOf(data: Readonly<Record<string, unknown>>): PromptOrigin {
  const pick = (key: string): string | null => (typeof data[key] === 'string' && data[key] ? (data[key] as string) : null);
  return { origin: pick('origin'), source: pick('origin_source'), typed: data['typed'] === true ? true : null };
}

export function isDelivery(facts: PromptOrigin): boolean {
  if (facts.origin === null || OWNER_ORIGINS.has(facts.origin)) return false;
  if (facts.source === 'harness') return true;
  return facts.typed !== true;
}

function attribute(tag: string, name: string): string | null {
  const found = new RegExp(`\\b${name}="([^"]*)"`).exec(tag);
  return found && found[1] ? found[1] : null;
}

function channelParts(text: string): { tag: string; inner: string } | null {
  const found = /^\s*(<channel\b[^>]*>)([\s\S]*?)(?:<\/channel>\s*)?$/.exec(text);
  return found ? { tag: found[1]!, inner: found[2]!.trim() } : null;
}

function fromChannel(text: string): Delivery {
  const parts = channelParts(text);
  if (!parts) return { kind: 'channel', from: null, what: null, itemId: null, listKey: null, named: null, body: text.trim() };
  if (attribute(parts.tag, 'list') !== null && isCarnivoreSource(attribute(parts.tag, 'source'))) return taskManagerDelivery(attribute(parts.tag, 'list'), parts.inner);
  const source = attribute(parts.tag, 'source') ?? attribute(parts.tag, 'source_kind');
  return { kind: 'channel', from: source, what: null, itemId: null, listKey: null, named: null, body: parts.inner };
}

const PEER_FOOTER = /^(?:reply with crosstalk_reply\b|this is your parent agent)/i;

/* the same words */
function peerBody(lines: string[]): string {
  const first = lines.findIndex((line) => line.trim() !== '');
  const start = first >= 0 && /^crosstalk from @/i.test(lines[first]!.trim()) ? first + 1 : 0;
  const rest = lines.slice(start);
  const end = rest.map((line) => PEER_FOOTER.test(line.trim())).lastIndexOf(true);
  return (end < 0 ? rest : rest.slice(0, end)).join('\n').trim();
}

const PEER_WRAPPERS: ReadonlyArray<{ open: RegExp; close: string }> = [
  { open: /^\s*(?:Another Claude session sent a message:\s*\n)?<cross-session-message\b([^>]*)>/, close: '</cross-session-message>' },
  { open: /^\s*(?:Another Claude session sent a message:\s*\n)?<agent-message\b([^>]*)>/, close: '</agent-message>' },
];

function fromPeer(text: string): Delivery {
  for (const { open, close } of PEER_WRAPPERS) {
    const found = open.exec(text);
    if (!found) continue;
    const after = text.slice(found[0].length);
    const end = after.lastIndexOf(close);
    const inner = end < 0 ? after : after.slice(0, end);
    const from = attribute(found[1]!, 'from-name') ?? (close.startsWith('</cross') ? attribute(found[1]!, 'from') : null);
    return { kind: 'peer', from, what: null, itemId: null, listKey: null, named: null, body: peerBody(inner.split('\n')) };
  }
  return { kind: 'peer', from: null, what: null, itemId: null, listKey: null, named: null, body: text.trim() };
}

const PASTE_WRAPPER = /^\n*<pasted_content id=\x22([^\x22]*)\x22>\n([\s\S]*)\n<\/pasted_content id=\x22\1\x22>\n?$/;

export function pastedPeer(from: string, text: string): Delivery {
  const pasted = PASTE_WRAPPER.exec(text);
  return { kind: 'peer', from, what: null, itemId: null, listKey: null, named: null, body: peerBody((pasted ? pasted[2]! : text).split('\n')) };
}

export const OVERSIZE = 'oversize';

const KIND_OF_ORIGIN: Readonly<Record<string, DeliveryKind>> = { swarm: 'swarm', messaging: 'messaging', system: 'system', other: 'other', other_tag: 'other' };

const SWARM_REF = /\n?\(owner_message_ref=[^)]*\)/g;

export function readDelivery(origin: string, text: string): Delivery {
  if (origin === OVERSIZE) return plain('other', null, '');
  if (origin === 'channel') return fromChannel(text);
  if (origin === 'crosstalk') return fromPeer(text);
  const kind = KIND_OF_ORIGIN[origin] ?? 'other';
  const wrapped = kind === 'swarm' || kind === 'messaging' ? null : wrapperDelivery(text);
  if (wrapped) return wrapped;
  const body = kind === 'swarm' ? text.replace(SWARM_REF, '').trim() : text.trim();
  return { kind, from: null, what: null, itemId: null, listKey: null, named: null, body };
}

function plain(kind: DeliveryKind, from: string | null, body: string): Delivery {
  return { kind, from, what: null, itemId: null, listKey: null, named: null, body };
}

function innerOf(head: string, tag: string): string | null {
  const found = new RegExp(`^<${tag}>([\\s\\S]*?)(?:</${tag}>|$)`).exec(head);
  return found ? found[1]!.trim() : null;
}

function taskNotice(head: string): Delivery | null {
  if (!head.startsWith('<task-notification>') || !/<task-id>[^<]+<\/task-id>/.test(head) || !/<status>[^<]*<\/status>/.test(head)) return null;
  const summary = /<summary>([\s\S]*?)<\/summary>/.exec(head);
  return plain('task', null, summary ? summary[1]!.trim() : '');
}

function skillName(head: string): string | null {
  const first = head.split('\n', 1)[0]!;
  const path = first.slice(first.indexOf(':') + 1).trim().replace(/\/+$/, '');
  return path.slice(path.lastIndexOf('/') + 1) || null;
}

const NOTES: ReadonlyArray<(head: string) => Delivery | null> = [
  taskNotice,
  (head) => (/^This session is being continued/.test(head) ? plain('summary', null, head) : null),
  (head) => { const inner = innerOf(head, 'system-reminder'); return inner === null ? null : plain('reminder', null, inner); },
  (head) => (/^Base directory for this skill/.test(head) ? plain('skill', skillName(head), '') : null),
  (head) => {
    const name = /^(?:<command-message>[^<]*<\/command-message>\s*)?<command-name>\s*([^<\s]+)\s*<\/command-name>/.exec(head);
    return name ? plain('command', name[1]!, '') : null;
  },
  (head) => { const inner = innerOf(head, 'local-command-stdout'); return inner === null ? null : plain('output', null, inner); },
  (head) => (head.startsWith('<local-command-caveat>') ? plain('hidden', null, '') : null),
  (head) => (/^\[Request interrupted by user[^\]]*\]\s*$/.test(head) ? plain('interrupt', null, '') : null),
];

const BASH_OUTPUT = /^\s*(?:<bash-stdout>[\s\S]*?<\/bash-stdout>\s*)?(?:<bash-stderr>[\s\S]*?<\/bash-stderr>\s*)?$/;

export function bashOutputDelivery(text: string): Delivery | null {
  if (!/^\s*<bash-(?:stdout|stderr)>/.test(text) || !BASH_OUTPUT.test(text)) return null;
  const parts = ['stdout', 'stderr'].map((tag) => new RegExp(`<bash-${tag}>([\\s\\S]*?)</bash-${tag}>`).exec(text)?.[1]?.trim() ?? '');
  return plain('output', null, parts.filter(Boolean).join('\n'));
}

export function wrapperDelivery(text: string): Delivery | null {
  const head = text.trimStart();
  for (const note of NOTES) {
    const found = note(head);
    if (found) return found;
  }
  return null;
}

/* the Task Manager */
export function itemTitle(groups: ReadonlyArray<{ list: string; items?: ReadonlyArray<{ id: number; title?: string | null; text?: string | null }> }> | null,
  listKey: string | null, itemId: number | null): string | null {
  if (!groups || listKey === null || itemId === null) return null;
  return itemWords(groups.find((group) => String(group.list) === listKey)?.items?.find((entry) => entry.id === itemId));
}

export function itemWords(item: { title?: string | null; text?: string | null } | undefined | null): string | null {
  const words = (item?.title || item?.text || '').split('\n', 1)[0]!.trim();
  return words ? (words.length > TITLE_MAX ? `${words.slice(0, TITLE_MAX).trimEnd()}...` : words) : null;
}

const TITLE_MAX = 60;

const SCHEDULED_TASK = /^\s*<scheduled-task\b([^>]*)>([\s\S]*?)(?:<\/scheduled-task>\s*)?$/;

export function unrecordedDelivery(text: string): Delivery | null {
  const bash = bashOutputDelivery(text);
  if (bash) return bash;
  const stderr = /^\s*<local-command-stderr>([\s\S]*?)<\/local-command-stderr>\s*$/.exec(text);
  if (stderr) return plain('output', null, stderr[1]!.trim());
  const task = SCHEDULED_TASK.exec(text);
  if (!task || /<\/scheduled-task>[\s\S]*?\S/.test(task[2]!)) return null;
  return plain('system', attribute(task[1]!, 'name'), task[2]!.trim());
}
