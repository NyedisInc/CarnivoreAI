import type { AttachedCounts } from '../../viewed/attach-model';
import { dueLabel, dueState, repeatLabel } from '../../task-manager-schedule';

type ScheduleTrigger = NonNullable<Parameters<typeof dueState>[0]['start_trigger']>;

export interface RailRow {
  id: number;
  list: string;
  title?: string | null;
  text: string;
  note?: string;
  status: string;
  needs_you: boolean;
  unread: boolean;
  created_at: number;
  updated_at: number;
  group?: number | null;
  owner_session_key?: string;
  tagged_session_key?: string;
  start_trigger?: ScheduleTrigger | null;
  attached?: AttachedCounts;
}

export type SlippedCode = 'question' | 'thin_review' | 'late_wait';
export type SlippedRow = RailRow & { slipped: SlippedCode[] };

export type RailSort = 'activity' | 'oldest' | 'title' | 'status';
export const RAIL_SORTS: readonly RailSort[] = ['activity', 'oldest', 'title', 'status'];

export interface RailFilters {
  statuses: ReadonlySet<string>;
  needsYou: boolean;
  unread: boolean;
  slipped: boolean;
  project: string;
  group: number | null;
  session: string;
  query: string;
}

export const EMPTY_FILTERS: RailFilters = { statuses: new Set(), needsYou: false, unread: false, slipped: false, project: '', group: null, session: '', query: '' };

export const RAIL_STATUSES: readonly string[] = ['question', 'review', 'working', 'open', 'waiting', 'scheduled', 'todo', 'done'];
const STATUS_RANK: Readonly<Record<string, number>> = Object.fromEntries(RAIL_STATUSES.map((status, rank) => [status, rank]));
const UNRANKED = RAIL_STATUSES.length;

export function railTitle(row: Pick<RailRow, 'title' | 'text'>): string {
  return (row.title ?? '').trim() || (row.text.split('\n', 1)[0] ?? '').trim();
}

export function matchesFilters(row: RailRow, filters: RailFilters, skip: 'status' | 'needsYou' | 'unread' | '' = ''): boolean {
  if (skip !== 'status') {
    if (filters.statuses.size > 0 ? !filters.statuses.has(row.status) : row.status === 'done' && !filters.slipped) return false;
  }
  if (skip !== 'needsYou' && filters.needsYou && !row.needs_you) return false;
  if (skip !== 'unread' && filters.unread && !row.unread) return false;
  if (filters.project && row.list !== filters.project) return false;
  if (filters.group !== null && row.group !== filters.group) return false;
  if (filters.session && row.owner_session_key !== filters.session && row.tagged_session_key !== filters.session) return false;
  const words = filters.query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const hay = `${row.id} ${railTitle(row)} ${row.text} ${row.note ?? ''}`.toLowerCase();
  return words.every((word) => hay.includes(word));
}

const byActivity = (a: RailRow, b: RailRow): number => b.updated_at - a.updated_at || b.id - a.id;

const COMPARE: Readonly<Record<RailSort, (a: RailRow, b: RailRow) => number>> = {
  activity: byActivity,
  oldest: (a, b) => a.updated_at - b.updated_at || a.id - b.id,
  title: (a, b) => railTitle(a).localeCompare(railTitle(b)) || byActivity(a, b),
  status: (a, b) => (STATUS_RANK[a.status] ?? UNRANKED) - (STATUS_RANK[b.status] ?? UNRANKED) || byActivity(a, b),
};

export function visibleRows<T extends RailRow>(live: readonly T[], slippedRows: readonly T[], filters: RailFilters, sort: RailSort): T[] {
  const pool = filters.slipped ? slippedRows : live;
  return pool.filter((row) => matchesFilters(row, filters)).sort(COMPARE[sort]);
}

export interface ChipCounts { needsYou: number; unread: number; scheduled: number; slipped: number }

export function chipCounts(live: readonly RailRow[], slippedRows: readonly RailRow[], filters: RailFilters): ChipCounts {
  return {
    needsYou: live.filter((row) => matchesFilters(row, filters, 'needsYou') && row.needs_you).length,
    unread: live.filter((row) => matchesFilters(row, filters, 'unread') && row.unread).length,
    scheduled: live.filter((row) => matchesFilters(row, filters, 'status') && row.status === 'scheduled').length,
    slipped: slippedRows.filter((row) => matchesFilters(row, { ...filters, slipped: true })).length,
  };
}

export const SLIPPED_LABEL_KEYS: Readonly<Record<SlippedCode, string>> = {
  question: 'cplug.taskmanager.large.slipped.question',
  thin_review: 'cplug.taskmanager.large.slipped.thin_review',
  late_wait: 'cplug.taskmanager.large.slipped.late_wait',
};

export const SORT_LABEL_KEY = 'cplug.taskmanager.large.rail.sort_label';
export const SORT_KEYS: Readonly<Record<RailSort, string>> = {
  activity: 'cplug.taskmanager.large.rail.sort.activity',
  oldest: 'cplug.taskmanager.large.rail.sort.oldest',
  title: 'cplug.taskmanager.large.rail.sort.title',
  status: 'cplug.taskmanager.large.rail.sort.status',
};

export const CHIP_KEYS: Readonly<Record<keyof ChipCounts, string>> = {
  needsYou: 'cplug.taskmanager.large.rail.chip.needs_you',
  unread: 'cplug.taskmanager.large.rail.chip.unread',
  scheduled: 'cplug.taskmanager.large.rail.chip.scheduled',
  slipped: 'cplug.taskmanager.large.rail.chip.slipped',
};

export type Translate = (key: string, params?: Record<string, string | number>) => string;

export interface NextRun { when: string; repeat: string }

export function nextRun(row: RailRow, now: Date, tr: Translate, locale?: string): NextRun | null {
  const trigger = row.start_trigger;
  if (row.status !== 'scheduled' || !trigger || dueState(row) !== 'pending') return null;
  const words = { today: tr('cplug.taskmanager.schedule.today'), tomorrow: tr('cplug.taskmanager.schedule.tomorrow') };
  return { when: dueLabel(trigger.fire_at, now, words, locale), repeat: trigger.repeat ? repeatLabel(trigger.repeat, tr, locale) : '' };
}

export function nextRunLines(next: NextRun, tr: Translate): string[] {
  const lines = [tr('cplug.taskmanager.large.rail.next_run', { when: next.when })];
  if (next.repeat) lines.push(tr('cplug.taskmanager.large.rail.repeats', { repeat: next.repeat }));
  return lines;
}

export type RailView = 'session' | 'compact' | 'state';
export const RAIL_VIEWS: readonly RailView[] = ['session', 'compact', 'state'];

export const VIEW_LABEL_KEY = 'cplug.taskmanager.large.rail.view_label';
export const VIEW_KEYS: Readonly<Record<RailView, string>> = {
  session: 'cplug.taskmanager.large.rail.view.session',
  compact: 'cplug.taskmanager.large.rail.view.compact',
  state: 'cplug.taskmanager.large.rail.view.state',
};

export const NEEDS_YOU_GROUP = 'needs_you';
export const STATE_WORD_KEYS: Readonly<Record<string, string>> = {
  working: 'cplug.taskmanager.large.rail.state.working',
  review: 'cplug.taskmanager.large.rail.state.review',
  open: 'cplug.taskmanager.large.rail.state.open',
  waiting: 'cplug.taskmanager.large.rail.state.waiting',
  scheduled: 'cplug.taskmanager.large.rail.state.scheduled',
  question: 'cplug.taskmanager.large.rail.state.question',
  todo: 'cplug.taskmanager.large.rail.state.todo',
  done: 'cplug.taskmanager.large.rail.state.done',
};

export const STATE_ORDER: readonly string[] = [NEEDS_YOU_GROUP, 'working', 'review', 'open', 'waiting', 'scheduled', 'question', 'todo', 'done'];

export interface RailNames {
  project: (list: string) => string;
  session: (key: string) => string;
  state: (group: string) => string;
}

export interface RailFold {
  kind: 'fold';
  key: string;
  level: 'project' | 'session' | 'state';
  depth: number;
  label: string;
  count: number;
  unread: number;
  parents: readonly string[];
}

export interface RailLeaf<T> {
  kind: 'task';
  key: string;
  depth: number;
  row: T;
  session: string;
  parents: readonly string[];
}

export type RailEntry<T> = RailFold | RailLeaf<T>;

export const projectFoldKey = (list: string): string => `p:${list}`;
export const sessionFoldKey = (list: string, session: string): string => `s:${list}:${session}`;
export const stateFoldKey = (list: string, group: string): string => `t:${list}:${group}`;

export function stateGroupOf(row: Pick<RailRow, 'needs_you' | 'status'>): string {
  return row.needs_you ? NEEDS_YOU_GROUP : row.status;
}

function bucket<T, K>(rows: readonly T[], keyOf: (row: T) => K): Map<K, T[]> {
  const out = new Map<K, T[]>();
  for (const row of rows) {
    const key = keyOf(row);
    const held = out.get(key);
    if (held) held.push(row);
    else out.set(key, [row]);
  }
  return out;
}

const unreadIn = (rows: readonly RailRow[]): number => rows.filter((row) => row.unread).length;

const stateRank = (group: string): number => {
  const at = STATE_ORDER.indexOf(group);
  return at < 0 ? STATE_ORDER.length : at;
};

export function buildTree<T extends RailRow>(rows: readonly T[], view: RailView, names: RailNames): RailEntry<T>[] {
  const out: RailEntry<T>[] = [];
  const leaf = (row: T, depth: number, parents: readonly string[]): void => {
    out.push({ kind: 'task', key: `k:${row.id}`, depth, row, session: names.session(row.owner_session_key ?? ''), parents });
  };
  for (const [list, inProject] of bucket(rows, (row) => row.list)) {
    const pKey = projectFoldKey(list);
    out.push({ kind: 'fold', key: pKey, level: 'project', depth: 0, label: names.project(list), count: inProject.length, unread: unreadIn(inProject), parents: [] });
    if (view === 'compact') {
      for (const row of inProject) leaf(row, 1, [pKey]);
      continue;
    }
    const groups = view === 'session'
      ? [...bucket(inProject, (row) => row.owner_session_key ?? '')].map(([key, held]) => ({ key: sessionFoldKey(list, key), label: names.session(key), held, level: 'session' as const }))
      : [...bucket(inProject, stateGroupOf)].sort(([a], [b]) => stateRank(a) - stateRank(b)).map(([group, held]) => ({ key: stateFoldKey(list, group), label: names.state(group), held, level: 'state' as const }));
    for (const group of groups) {
      out.push({ kind: 'fold', key: group.key, level: group.level, depth: 1, label: group.label, count: group.held.length, unread: unreadIn(group.held), parents: [pKey] });
      for (const row of group.held) leaf(row, 2, [pKey, group.key]);
    }
  }
  return out;
}

export function visibleEntries<T>(entries: readonly RailEntry<T>[], folded: ReadonlySet<string>): RailEntry<T>[] {
  return entries.filter((entry) => !entry.parents.some((key) => folded.has(key)));
}

export function firstLeaf<T>(entries: readonly RailEntry<T>[]): RailLeaf<T> | undefined {
  return entries.find((entry): entry is RailLeaf<T> => entry.kind === 'task');
}
