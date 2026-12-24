import { ApiError, authFetch, familyOf, LIVENESS, resourcePush } from '../../sdk';
import { TASK_MANAGER_LIST_FAMILY, deltaLive, deltaTouchesIds, followTaskManagerDelta } from '../../sdk/task-manager-delta';
import type { ActorEntry, BlockerEntry, LineageMove, WaitEntry } from './reader-model';

export const DOSSIER_COALESCE_MS = 250;
export const DOSSIER_POLL_MS = 10_000;

const ALL_LISTS_TOPIC = `${TASK_MANAGER_LIST_FAMILY}:all`;

export interface DossierFeed {
  readonly lineage: readonly LineageMove[];
  readonly actors: readonly ActorEntry[];
  readonly sourceItem: number | null;
  readonly waits: readonly WaitEntry[];
  readonly blockers: readonly BlockerEntry[];
  readonly ready: boolean;
  load(): Promise<void>;
  dispose(): void;
}

async function readOrNull<T>(path: string): Promise<T | null> {
  try {
    return await authFetch<T>(path);
  } catch (error) {
    if (!(error instanceof ApiError)) console.warn('task manager large view: a side read failed', path, error);
    return null;
  }
}

export function createDossierFeed(id: number): DossierFeed {
  const s = $state({
    lineage: [] as LineageMove[], actors: [] as ActorEntry[], sourceItem: null as number | null,
    waits: [] as WaitEntry[], blockers: [] as BlockerEntry[], ready: false,
  });
  let ticket = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  async function read(): Promise<void> {
    const mine = ++ticket;
    const [lineage, actors, waits] = await Promise.all([
      readOrNull<{ lineage: LineageMove[] }>(`/cplugs/huddle/items/${id}/lineage`),
      readOrNull<{ source_item_id: number | null; actors: ActorEntry[] }>(`/cplugs/huddle/items/${id}/actors`),
      readOrNull<{ waits: WaitEntry[]; blockers: BlockerEntry[] }>(`/cplugs/huddle/items/${id}/waits`),
    ]);
    if (mine !== ticket) return;
    if (lineage) s.lineage = lineage.lineage;
    if (actors) { s.actors = actors.actors; s.sourceItem = actors.source_item_id; }
    if (waits) { s.waits = waits.waits; s.blockers = waits.blockers; }
    s.ready = true;
  }

  function schedule(): void {
    if (timer) return;
    timer = setTimeout(() => { timer = null; void read(); }, DOSSIER_COALESCE_MS);
  }

  const push = resourcePush();
  let livenessMoved = false;
  const stopLiveness = push.onChange((topics) => { livenessMoved = topics.includes(LIVENESS); });
  const stopPoll = push.pushOrPoll(() => { if (!deltaLive() || livenessMoved) schedule(); }, DOSSIER_POLL_MS, [ALL_LISTS_TOPIC]);
  const ids: ReadonlySet<number> = new Set([id]);
  const stopDelta = followTaskManagerDelta({ touches: (delta) => deltaTouchesIds(delta, ids), fallback: (topic) => familyOf(topic) === TASK_MANAGER_LIST_FAMILY, refresh: schedule });

  return {
    get lineage() { return s.lineage; },
    get actors() { return s.actors; },
    get sourceItem() { return s.sourceItem; },
    get waits() { return s.waits; },
    get blockers() { return s.blockers; },
    get ready() { return s.ready; },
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
