import { t, type TaskClock } from '../../sdk/index';
import { markerKey, markerOf } from '../task-manager-markers';
import { closerText, runWords } from '../task-manager-design/when';

export interface DetailSource {
  readonly created_by: string;
  readonly created_at?: number;
  readonly marker?: string | null;
  readonly perceived_ask?: string | null;
  readonly review_summary?: string | null;
  readonly start_trigger?: { readonly fire_at?: number; readonly paused?: boolean } | null;
  readonly closure?: { readonly closed_at: number | null; readonly closed_by: string | null; readonly outcome: 'completed' | 'cancelled' } | null;
}

export interface DetailRow {
  readonly id: string;
  readonly labelKey: string;
  readonly value: string;
}

export function stateWords(closed: boolean, outcome: 'completed' | 'cancelled' | undefined, chip: string): string {
  return closed ? t(`opscenter.cell.task_manager_closed.outcome.${outcome ?? 'completed'}`) : chip;
}

function when(at: number, clock: TaskClock | null): string {
  return clock ? runWords(at, clock.nowSec, clock.zone) : new Date(at * 1000).toISOString();
}

const dot = (...parts: (string | null | undefined)[]): string => parts.filter(Boolean).join(' \u00b7 ');

export function detailRowsOf(item: DetailSource, ctx: { clock: TaskClock | null; group: string; state: string }): DetailRow[] {
  const rows: DetailRow[] = [{ id: 'state', labelKey: 'cplug.taskmanager.tm.detail_state', value: ctx.state }];
  if (ctx.group) rows.push({ id: 'group', labelKey: 'cplug.taskmanager.tm.detail_group', value: ctx.group });
  const by = item.created_by === 'joe' ? t('cplug.taskmanager.tm.you') : item.created_by;
  if (item.created_at) rows.push({ id: 'created', labelKey: 'cplug.taskmanager.tm.detail_created', value: dot(when(item.created_at, ctx.clock), by) });
  const closure = item.closure;
  if (closure) {
    const at = closure.closed_at ? when(closure.closed_at, ctx.clock) : t('cplug.taskmanager.tm.closure_time_unknown');
    rows.push({ id: 'closed', labelKey: 'cplug.taskmanager.tm.detail_closed', value: dot(at, closerText({ closedBy: closure.closed_by ?? undefined })) });
  }
  const trigger = item.start_trigger;
  if (trigger?.fire_at) rows.push({ id: 'schedule', labelKey: 'cplug.taskmanager.schedule.label', value: dot(when(trigger.fire_at, ctx.clock), trigger.paused ? t('cplug.taskmanager.schedule.paused') : '') });
  const marker = markerOf(item);
  if (marker) rows.push({ id: 'marker', labelKey: 'cplug.taskmanager.tm.detail_marker', value: t(markerKey(marker)) });
  const understood = (item.perceived_ask ?? '').trim();
  if (understood) rows.push({ id: 'understood', labelKey: 'cplug.taskmanager.tm.detail_understood', value: understood });
  const summary = (item.review_summary ?? '').trim();
  if (summary) rows.push({ id: 'review', labelKey: 'cplug.taskmanager.review.label', value: summary });
  return rows;
}
