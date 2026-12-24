import { LIVENESS, familyOf, resourcePush } from '../../../sdk';
import { TASK_MANAGER_LIST_FAMILY, deltaLive, followTaskManagerDelta } from '../../../sdk/task-manager-delta';
import { PEEK_COALESCE_MS, PEEK_POLL_MS } from '../../peek/peek-feed.svelte';
import { EMPTY_FILTERS, RAIL_VIEWS, type RailFilters, type RailSort, type RailView, type SlippedRow } from './rail-model';
import { readSlipped } from './slipped-read';

export const SLIPPED_MIN_GAP_MS = 5000;

export function readDelay(now: number, lastReadAt: number): number {
  return Math.max(PEEK_COALESCE_MS, lastReadAt + SLIPPED_MIN_GAP_MS - now);
}

/* the Task Manager */
export const RAIL_VIEW_KEY = 'carnivore.taskmanager.large.view';

export function loadRailView(): RailView {
  try {
    const stored = globalThis.localStorage?.getItem(RAIL_VIEW_KEY);
    return RAIL_VIEWS.find((view) => view === stored) ?? 'session';
  } catch {
    return 'session';
  }
}

export function saveRailView(view: RailView): void {
  try {
    globalThis.localStorage?.setItem(RAIL_VIEW_KEY, view);
  } catch {
  }
}

export const RAIL_FOLDS_KEY = 'carnivore.taskmanager.large.folded';

export const RAIL_FOLDS_MAX = 500;

export function loadRailFolds(): string[] {
  try {
    const parsed: unknown = JSON.parse(globalThis.localStorage?.getItem(RAIL_FOLDS_KEY) ?? '[]');
    return Array.isArray(parsed) ? parsed.filter((key): key is string => typeof key === 'string').slice(-RAIL_FOLDS_MAX) : [];
  } catch {
    return [];
  }
}

export function saveRailFolds(folded: string[]): void {
  try {
    globalThis.localStorage?.setItem(RAIL_FOLDS_KEY, JSON.stringify(folded.slice(-RAIL_FOLDS_MAX)));
  } catch {
  }
}

export const rail = $state<{
  sort: RailSort;
  view: RailView;
  folded: string[];
  statuses: string[];
  needsYou: boolean;
  unread: boolean;
  slipped: boolean;
  project: string;
  group: string;
  session: string;
  query: string;
}>({ sort: 'activity', view: loadRailView(), folded: loadRailFolds(), statuses: [], needsYou: false, unread: false, slipped: false, project: '', group: '', session: '', query: '' });

export function railFilters(): RailFilters {
  return {
    ...EMPTY_FILTERS,
    statuses: new Set(rail.statuses),
    needsYou: rail.needsYou,
    unread: rail.unread,
    slipped: rail.slipped,
    project: rail.project,
    group: rail.project && rail.group !== '' ? Number(rail.group) : null,
    session: rail.session,
    query: rail.query,
  };
}

export function toggleFold(key: string): void {
  rail.folded = rail.folded.includes(key) ? rail.folded.filter((k) => k !== key) : [...rail.folded, key];
  saveRailFolds(rail.folded);
}

export function toggleStatus(status: string): void {
  rail.statuses = rail.statuses.includes(status) ? rail.statuses.filter((s) => s !== status) : [...rail.statuses, status];
}

export function chooseProject(list: string): void {
  rail.project = list;
  rail.group = '';
}

export interface SlippedFeed {
  readonly rows: readonly SlippedRow[];
  load(): Promise<void>;
  dispose(): void;
}

export function createSlippedFeed(): SlippedFeed {
  const s = $state({ rows: [] as SlippedRow[] });
  let ticket = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let lastReadAt = Number.NEGATIVE_INFINITY;

  /* an older answer */
  async function read(): Promise<void> {
    const mine = ++ticket;
    lastReadAt = Date.now();
    try {
      const rows = await readSlipped('all');
      if (mine === ticket) s.rows = rows;
    } catch (error) {
      console.warn('task manager large view: could not read the slipped tasks', error);
    }
  }

  function schedule(): void {
    if (timer) return;
    const wait = readDelay(Date.now(), lastReadAt);
    timer = setTimeout(() => {
      timer = null;
      void read();
    }, wait);
  }

  const push = resourcePush();
  let livenessMoved = false;
  const stopLiveness = push.onChange((topics) => { livenessMoved = topics.includes(LIVENESS); });
  const stopPoll = push.pushOrPoll(() => {
    if (!deltaLive() || livenessMoved) schedule();
  }, PEEK_POLL_MS, [`${TASK_MANAGER_LIST_FAMILY}:all`]);
  const stopDelta = followTaskManagerDelta({ touches: () => true, fallback: (topic) => familyOf(topic) === TASK_MANAGER_LIST_FAMILY, refresh: schedule });

  return {
    get rows() { return s.rows; },
    load: read,
    dispose(): void {
      stopLiveness();
      stopPoll();
      stopDelta();
      if (timer) clearTimeout(timer);
      timer = null;
      ticket += 1;
    },
  };
}
