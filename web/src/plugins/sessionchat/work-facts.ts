import type { StepEntry, StepProgress } from './steps.svelte';
import type { StepDetail, StepKind, StepSummary } from './step-types';

export type StepFamily = 'run' | 'look' | 'change' | 'hand';

export const FAMILIES: readonly StepFamily[] = ['run', 'look', 'change', 'hand'];

export const KIND_FAMILY: Readonly<Record<StepKind, StepFamily>> = {
  command: 'run', search: 'look', read: 'look', web: 'look', browser: 'look', edit: 'change', write: 'change',
  agent: 'hand', task: 'hand', message: 'hand', question: 'hand', skill: 'hand', other: 'hand',
};

export const KIND_ICON: Readonly<Record<StepKind, string>> = {
  command: 'terminal', search: 'search', read: 'docs', web: 'globe', browser: 'browser', edit: 'pencil', write: 'save',
  agent: 'bot', task: 'list', message: 'send', question: 'status-question', skill: 'skill', other: 'plug',
};

export const FAMILY_ICON: Readonly<Record<StepFamily, string>> = { run: 'terminal', look: 'search', change: 'pencil', hand: 'bot' };

export const PAGE_ROWS = 100;

export interface RunFacts {
  total: number;
  byFamily: Array<[StepFamily, number]>;
  failed: number;
  running: number;
  reading: number;
  unreadable: number;
  /* from the first */
  span: number | null;
}

export function runFacts(
  ids: readonly string[],
  summary: (id: string) => StepEntry<StepSummary> | undefined,
  progress: (id: string) => StepProgress | null,
): RunFacts {
  const counts = new Map<StepFamily, number>();
  let failed = 0;
  let running = 0;
  let reading = 0;
  let unreadable = 0;
  let latest: number | null = null;
  for (const id of ids) {
    const entry = summary(id);
    if (entry === undefined || entry.status === 'loading') reading += 1;
    else if (entry.status === 'failed') unreadable += 1;
    else if (entry.status === 'ready') counts.set(KIND_FAMILY[entry.value.kind], (counts.get(KIND_FAMILY[entry.value.kind]) ?? 0) + 1);
    const how = progress(id);
    if (how?.state === 'failed') failed += 1;
    else if (how?.state === 'running') running += 1;
    const ended = how?.ended ? Date.parse(how.ended) : NaN;
    if (Number.isFinite(ended) && (latest === null || ended > latest)) latest = ended;
  }
  const began = ids.length > 0 ? progress(ids[0]!)?.started : null;
  const start = began ? Date.parse(began) : NaN;
  const span = latest !== null && Number.isFinite(start) && latest >= start ? (latest - start) / 1000 : null;
  return { span, total: ids.length, byFamily: FAMILIES.filter((f) => counts.has(f)).map((f) => [f, counts.get(f)!]), failed, running, reading, unreadable };
}

export function stepSeconds(step: Pick<StepProgress, 'started' | 'ended'>): number | null {
  if (step.started === null || step.ended === null) return null;
  const span = (Date.parse(step.ended) - Date.parse(step.started)) / 1000;
  return Number.isFinite(span) && span >= 0 ? span : null;
}

export function isLaunched(step: Pick<StepDetail, 'state' | 'agent' | 'input'>): boolean {
  return step.state === 'done' && step.agent !== null && /^true$/i.test(step.input['run_in_background']?.trim() ?? '');
}
