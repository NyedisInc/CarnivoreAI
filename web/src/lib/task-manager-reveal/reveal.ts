import { focusTaskManagerItem } from './task-manager-open';
import { isDrawn, waitUntilDrawn } from './drawn';
import {
  clearTaskManagerViewFilter, peekTaskManagerItem, taskManagerListHolds, taskManagerPeekOn, taskManagerViewFilterOn, taskManagerViewHides,
} from '../../plugins/sdk/task-manager-peek';
import { t } from '../i18n/index.svelte';
import { revealWish } from '../../plugins/sdk/task-manager-reveal.svelte';
import { resolvePlacement } from '../../opscenter/widgets/placement-resolve';
import { zoneItemKey, type ZoneItem } from '../drawer-zone/zone-model';
import { drawerZone } from '../drawer-zone/zone-store.svelte';
import { showDrawerForPage } from '../drawer/show-drawer';
import { barLead } from '../widget-bars/bar-lead.svelte';
import { widgetBars } from '../widget-bars/bar-settings.svelte';
import { RAIL_EDGES, type RailEdge } from '../session-rail/rail-model';
import { railSlideout } from '../session-rail/slideout.svelte';
import { railStores } from '../session-rail/rail-store.svelte';

/* the Task Manager */
export const ALL_WIDGET = 'core.task-manager-mk2-all';

const ALL_SELECTOR = '[data-task-manager-all-cell]';
const PROJECT_SELECTOR = '[data-task-manager-cell]';

export type RevealOutcome = 'shown' | 'raised' | 'missing' | 'refused';

export const ROW_WAIT_MS = 1500;

export interface RevealResult {
  outcome: RevealOutcome | 'hidden';
  reason: string | null;
  gone?: boolean;
}

export interface RevealOptions {
  clearFilter?: boolean;
}

const ROW_SELECTOR = `${ALL_SELECTOR} [data-task-manager-row], ${PROJECT_SELECTOR} [data-task-manager-row]`;

export function rowIsDrawn(id: number, doc: Document = document): boolean {
  return [...doc.querySelectorAll<HTMLElement>(ROW_SELECTOR)].some((row) => row.getAttribute('data-task-manager-row') === String(id) && isDrawn(row));
}

export function mountedWidget(list: string, doc: Document = document): HTMLElement | null {
  const all = [...doc.querySelectorAll<HTMLElement>(ALL_SELECTOR)].find(isDrawn);
  if (all) return all;
  return [...doc.querySelectorAll<HTMLElement>(PROJECT_SELECTOR)].find((el) => isDrawn(el) && el.dataset['taskManagerCell'] === list) ?? null;
}

function drawsAllProjects(item: ZoneItem): boolean {
  return resolvePlacement({ widget: item.widget, view: item.view })?.iconWidget === ALL_WIDGET;
}

export function railHoldingTaskManager(): { edge: RailEdge; key: string } | null {
  for (const edge of RAIL_EDGES) {
    const item = railStores[edge].items.find(drawsAllProjects);
    if (item) return { edge, key: zoneItemKey(item) };
  }
  return null;
}

async function raiseInRail(edge: RailEdge, key: string): Promise<void> {
  if (!widgetBars.view[edge].show) await widgetBars.set(edge, { show: true });
  if (!railSlideout.shown(edge).includes(key)) railSlideout.press(edge, key);
  barLead.take(edge);
}

function focusWidget(el: HTMLElement): void {
  el.scrollIntoView?.({ block: 'nearest' });
  if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
  el.focus({ preventScroll: true });
}

/* the Task Manager */
interface BroughtUp {
  outcome: 'shown' | 'raised' | 'missing';
  seen: HTMLElement | null;
}

async function bringUp(list: string): Promise<BroughtUp> {
  const seen = mountedWidget(list);
  const rail = seen ? null : railHoldingTaskManager();
  const inDrawer = !seen && !rail && drawerZone.items.some(drawsAllProjects);
  if (!seen && !rail && !inDrawer) return { outcome: 'missing', seen: null };
  if (rail) await raiseInRail(rail.edge, rail.key);
  else if (inDrawer) showDrawerForPage();
  return { outcome: seen ? 'shown' : 'raised', seen };
}

/* the Task Manager */
export async function showTaskManager(): Promise<RevealOutcome> {
  const { outcome, seen } = await bringUp('');
  if (seen) focusWidget(seen);
  return outcome;
}

export async function revealInTaskManager(list: string, id: number, options: RevealOptions = {}): Promise<RevealResult> {
  if (!options.clearFilter && taskManagerViewHides(id) && mountedWidget(list)) return { outcome: 'hidden', reason: null };
  const { outcome, seen } = await bringUp(list);
  if (outcome === 'missing') return { outcome, reason: null };
  revealWish.id = id;
  const refusal = await focusTaskManagerItem(list, id);
  if (refusal !== null) {
    revealWish.id = null;
    return { outcome: 'refused', reason: refusal.reason, gone: refusal.gone };
  }
  let there = await waitUntilDrawn(() => rowIsDrawn(id), ROW_WAIT_MS);
  if (!there && options.clearFilter && taskManagerViewFilterOn()) {
    clearTaskManagerViewFilter();
    there = await waitUntilDrawn(() => rowIsDrawn(id), ROW_WAIT_MS);
  }
  if (!there) {
    revealWish.id = null;
    return { outcome: 'hidden', reason: null };
  }
  const widget = seen ?? mountedWidget(list);
  if (widget) focusWidget(widget);
  return { outcome, reason: null };
}

/* the Task Manager */
export async function openTaskManagerItem(list: string, id: number): Promise<string | null> {
  const popOver = taskManagerPeekOn();
  if (!popOver || taskManagerListHolds(id)) {
    const result = await revealInTaskManager(list, id);
    if (!popOver) return result.outcome === 'missing' ? t('opscenter.cell.task_list.no_tm') : result.outcome === 'hidden' ? t('cplug.taskmanager.peek.hidden') : result.reason;
    if (result.outcome !== 'missing' && result.outcome !== 'hidden' && !(result.gone && popOver)) return result.reason;
  }
  return peekTaskManagerItem(list, id);
}
