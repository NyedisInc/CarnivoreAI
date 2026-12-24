import { describe, expect, it } from 'vitest';
import {
  EMPTY_FILTERS, buildTree, chipCounts, firstLeaf, nextRun, nextRunLines, projectFoldKey, sessionFoldKey, stateFoldKey, visibleEntries, visibleRows,
  type RailEntry, type RailFold, type RailLeaf, type RailNames, type RailRow, type SlippedRow,
} from './rail-model';

const row = (id: number, over: Partial<RailRow> = {}): RailRow => ({
  id, list: '12', title: `task ${id}`, text: `text ${id}`, status: 'open', needs_you: false, unread: false, created_at: id, updated_at: id, ...over,
});
const tr = (key: string): string => key.split('.').pop() ?? key;

describe('rail model', () => {
  const needy = row(1, { status: 'review', needs_you: true });
  const timed = row(4, { status: 'scheduled', start_trigger: { kind: 'at', fire_at: 4_000_000_000, fired_at: null, last_error: null } });
  const live = [needy, row(2, { status: 'done' }), row(3, { title: 'alpha', updated_at: 99 }), timed];
  const slipped: SlippedRow[] = [{ ...row(2, { status: 'done' }), slipped: ['thin_review'] }];

  it('hides done by default and sorts newest activity first', () => {
    expect(visibleRows(live, slipped, EMPTY_FILTERS, 'activity').map((r) => r.id)).toEqual([3, 4, 1]);
    expect(visibleRows(live, slipped, EMPTY_FILTERS, 'oldest').map((r) => r.id)).toEqual([1, 4, 3]);
    expect(visibleRows(live, slipped, EMPTY_FILTERS, 'title').map((r) => r.id)[0]).toBe(3);
    expect(visibleRows(live, slipped, EMPTY_FILTERS, 'status').map((r) => r.id)).toEqual([1, 3, 4]);
  });

  it('filters by status including scheduled, needs you and search words', () => {
    expect(visibleRows(live, slipped, { ...EMPTY_FILTERS, statuses: new Set(['scheduled']) }, 'activity').map((r) => r.id)).toEqual([4]);
    expect(visibleRows(live, slipped, { ...EMPTY_FILTERS, needsYou: true }, 'activity').map((r) => r.id)).toEqual([1]);
    expect(visibleRows(live, slipped, { ...EMPTY_FILTERS, query: 'alpha text' }, 'activity').map((r) => r.id)).toEqual([3]);
  });

  it('draws the slipped read, closed rows included, when the chip is on, and counts the chips', () => {
    expect(visibleRows(live, slipped, { ...EMPTY_FILTERS, slipped: true }, 'activity').map((r) => r.id)).toEqual([2]);
    expect(chipCounts(live, slipped, EMPTY_FILTERS)).toEqual({ needsYou: 1, unread: 0, scheduled: 1, slipped: 1 });
  });

  it('filters to unread tasks and counts them', () => {
    const news = [row(7, { unread: true }), row(8)];
    expect(visibleRows(news, [], { ...EMPTY_FILTERS, unread: true }, 'activity').map((r) => r.id)).toEqual([7]);
    expect(chipCounts(news, [], EMPTY_FILTERS).unread).toBe(1);
  });

  it('labels a pending schedule and nothing else', () => {
    const next = nextRun(timed, new Date(0), tr);
    expect(next?.repeat).toBe('');
    expect(next && nextRunLines(next, tr)).toHaveLength(1);
    expect(nextRun(needy, new Date(0), tr)).toBeNull();
  });
});

describe('rail tree', () => {
  const names: RailNames = {
    project: (list) => `project ${list}`,
    session: (key) => (key ? `session ${key}` : 'no session'),
    state: (group) => `state ${group}`,
  };
  const rows: RailRow[] = [
    row(1, { list: 'A', owner_session_key: 's1', status: 'working' }),
    row(2, { list: 'B', owner_session_key: 's9', status: 'open', unread: true }),
    row(3, { list: 'A', owner_session_key: 's2', status: 'review', unread: true }),
    row(4, { list: 'A', owner_session_key: 's1', status: 'open', needs_you: true, unread: true }),
    row(5, { list: 'A', status: 'waiting' }),
  ];
  const shape = (entries: RailEntry<RailRow>[]): string[] => entries.map((e) => (e.kind === 'fold' ? `${'-'.repeat(e.depth)}${e.label} ${e.count}/${e.unread}` : `${'-'.repeat(e.depth)}#${e.row.id}`));
  const folds = (entries: RailEntry<RailRow>[]): RailFold[] => entries.filter((e): e is RailFold => e.kind === 'fold');

  it('by session: project, then session, then task, groups in order of first appearance, no session last as it appears', () => {
    expect(shape(buildTree(rows, 'session', names))).toEqual([
      'project A 4/2', '-session s1 2/1', '--#1', '--#4', '-session s2 1/1', '--#3', '-no session 1/0', '--#5',
      'project B 1/1', '-session s9 1/1', '--#2',
    ]);
  });

  it('compact: project, then task, the session riding on the task for its tooltip', () => {
    const tree = buildTree(rows, 'compact', names);
    expect(shape(tree)).toEqual(['project A 4/2', '-#1', '-#3', '-#4', '-#5', 'project B 1/1', '-#2']);
    expect((tree[1] as RailLeaf<RailRow>).session).toBe('session s1');
    expect((tree[4] as RailLeaf<RailRow>).session).toBe('no session');
  });

  it('by state: project, then state in the fixed order with needs you first, whatever the sort', () => {
    expect(shape(buildTree(rows, 'state', names))).toEqual([
      'project A 4/2', '-state needs_you 1/1', '--#4', '-state working 1/0', '--#1', '-state review 1/1', '--#3', '-state waiting 1/0', '--#5',
      'project B 1/1', '-state open 1/1', '--#2',
    ]);
  });

  it('an unlisted status follows the listed ones', () => {
    const odd = [row(1, { status: 'mystery' }), row(2, { status: 'open' })];
    expect(folds(buildTree(odd, 'state', names)).map((f) => f.label)).toEqual(['project 12', 'state open', 'state mystery']);
  });

  it('a shut fold hides what lies under it and only that, and still counts it', () => {
    const tree = buildTree(rows, 'session', names);
    const shut = visibleEntries(tree, new Set([sessionFoldKey('A', 's1')]));
    expect(shape(shut)).toEqual(['project A 4/2', '-session s1 2/1', '-session s2 1/1', '--#3', '-no session 1/0', '--#5', 'project B 1/1', '-session s9 1/1', '--#2']);
    expect(shape(visibleEntries(tree, new Set([projectFoldKey('A')])))).toEqual(['project A 4/2', 'project B 1/1', '-session s9 1/1', '--#2']);
    expect(shape(visibleEntries(buildTree(rows, 'state', names), new Set([stateFoldKey('A', 'review')]))).includes('--#3')).toBe(false);
  });

  it('keys are unique across the tree, and the first task is the first one drawn', () => {
    for (const view of ['session', 'compact', 'state'] as const) {
      const keys = buildTree(rows, view, names).map((e) => e.key);
      expect(new Set(keys).size).toBe(keys.length);
    }
    expect(firstLeaf(buildTree(rows, 'state', names))?.row.id).toBe(4);
    expect(firstLeaf(buildTree([], 'session', names))).toBeUndefined();
  });
});
