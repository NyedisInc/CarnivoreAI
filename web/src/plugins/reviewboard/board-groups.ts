import type { BoardListRow } from './board-model';

export const NO_PROJECT = '';
const CLOSED = 'closed';

export interface BoardGroup {
  key: string;
  open: BoardListRow[];
  closed: BoardListRow[];
}

function activityOf(row: BoardListRow): number {
  const ms = row.last_activity ? Date.parse(row.last_activity) : NaN;
  return Number.isNaN(ms) ? -Infinity : ms;
}

function newestFirst(rows: readonly BoardListRow[]): BoardListRow[] {
  return [...rows].sort((a, b) => {
    const gap = activityOf(b) - activityOf(a);
    return Number.isNaN(gap) ? 0 : gap;
  });
}

export function groupBoards(rows: readonly BoardListRow[]): BoardGroup[] {
  const byKey = new Map<string, BoardListRow[]>();
  for (const row of rows) {
    const key = row.project ?? NO_PROJECT;
    byKey.set(key, [...(byKey.get(key) ?? []), row]);
  }
  const groups = [...byKey].map(([key, list]): BoardGroup => ({
    key,
    open: newestFirst(list.filter((r) => r.state !== CLOSED)),
    closed: newestFirst(list.filter((r) => r.state === CLOSED)),
  }));
  const newest = (g: BoardGroup): number => Math.max(...[...g.open, ...g.closed].map(activityOf));
  const tier = (g: BoardGroup): number => (g.open.some((r) => r.state !== null) ? 0 : 1);
  return groups.sort((a, b) => {
    if (tier(a) !== tier(b)) return tier(a) - tier(b);
    if ((a.key === NO_PROJECT) !== (b.key === NO_PROJECT)) return a.key === NO_PROJECT ? 1 : -1;
    const gap = newest(b) - newest(a);
    return Number.isNaN(gap) ? 0 : gap;
  });
}

export function projectLabel(key: string, nameOf: (key: string) => string | null, none: string): string {
  if (key === NO_PROJECT) return none;
  return nameOf(key) ?? key;
}

export function openBoardSlugs(keys: readonly string[]): Set<string> {
  const slugs = new Set<string>();
  for (const key of keys) {
    const at = key.indexOf('?');
    if (at < 0) continue;
    const params = new URLSearchParams(key.slice(at + 1));
    const board = params.get('board');
    if (params.get('tab') === 'reviewboard' && board) slugs.add(board);
  }
  return slugs;
}

export function boardMatches(row: BoardListRow, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (needle === '') return true;
  return `${row.title ?? ''} ${row.slug}`.toLowerCase().includes(needle);
}
