/* the Task Manager */
import type { ComponentProps } from 'svelte';
import { ApiError, authFetch, familyOf, LIVENESS, refusalText, resourcePush } from '../../sdk';
import { TASK_MANAGER_LIST_FAMILY, deltaLive, deltaTouchesIds, followTaskManagerDelta } from '../../sdk/task-manager-delta';
import type OpenTask from '../screens/OpenTask.svelte';

export type PeekItem = ComponentProps<typeof OpenTask>['item'];

export const PEEK_COALESCE_MS = 250;

/* the Task Manager */
const ALL_LISTS_TOPIC = `${TASK_MANAGER_LIST_FAMILY}:all`;

export const PEEK_POLL_MS = 10_000;

export type PeekStatus = 'loading' | 'ready' | 'gone' | 'error';

export interface PeekFeed {
  readonly item: PeekItem | null;
  readonly status: PeekStatus;
  readonly error: string;
  load(): Promise<void>;
  landed(answer: unknown): void;
  dispose(): void;
}

export function createPeekFeed(id: number): PeekFeed {
  const s = $state({ item: null as PeekItem | null, status: 'loading' as PeekStatus, error: '' });
  let ticket = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  async function read(): Promise<void> {
    const mine = ++ticket;
    try {
      const item = await authFetch<PeekItem>(`/cplugs/huddle/items/${id}`);
      if (mine !== ticket) return;
      s.item = item;
      s.status = 'ready';
      s.error = '';
    } catch (error) {
      if (mine !== ticket) return;
      if (error instanceof ApiError && error.status === 404) {
        s.item = null;
        s.status = 'gone';
        s.error = '';
      } else if (s.item === null) {
        s.status = 'error';
        s.error = error instanceof ApiError ? refusalText(error) : String(error instanceof Error ? error.message : error);
      } else {
        console.warn('task manager pop-over: could not re-read the task', error);
      }
    }
  }

  function schedule(): void {
    if (timer) return;
    timer = setTimeout(() => {
      timer = null;
      void read();
    }, PEEK_COALESCE_MS);
  }

  const push = resourcePush();
  let livenessMoved = false;
  const stopLiveness = push.onChange((topics) => { livenessMoved = topics.includes(LIVENESS); });
  const stopPoll = push.pushOrPoll(() => {
    if (!deltaLive() || livenessMoved) schedule();
  }, PEEK_POLL_MS, [ALL_LISTS_TOPIC]);
  const ids: ReadonlySet<number> = new Set([id]);
  const stopDelta = followTaskManagerDelta({ touches: (delta) => deltaTouchesIds(delta, ids), fallback: (topic) => familyOf(topic) === TASK_MANAGER_LIST_FAMILY, refresh: schedule });

  return {
    get item() { return s.item; },
    get status() { return s.status; },
    get error() { return s.error; },
    load: read,
    landed(answer: unknown): void {
      const sent = (answer as { item?: PeekItem } | null)?.item;
      if (sent && sent.id === id && !sent.thread_slim) {
        ticket += 1;
        s.item = sent;
        s.status = 'ready';
        s.error = '';
        schedule();
      } else {
        void read();
      }
    },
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
