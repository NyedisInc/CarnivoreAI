/* the Task Manager */
import { t } from '../../lib/i18n/index.svelte';

export interface TaskManagerPeek {
  enabled?(): boolean;
  peek(list: string, id: number): Promise<string | null>;
  holds(id: number): boolean;
  viewHides(id: number): boolean;
  viewFilterOn(): boolean;
  clearViewFilter(): void;
}

let registered: TaskManagerPeek | null = null;

function active(): TaskManagerPeek | null {
  return registered !== null && (registered.enabled?.() ?? true) ? registered : null;
}

export function registerTaskManagerPeek(p: TaskManagerPeek): void {
  registered = p;
}

export function taskManagerPeekOn(): boolean {
  return active() !== null;
}

export async function peekTaskManagerItem(list: string, id: number): Promise<string | null> {
  const provider = active();
  return provider ? provider.peek(list, id) : t('opscenter.cell.task_list.no_tm');
}

/* the Task Manager */
export function taskManagerListHolds(id: number): boolean {
  return active()?.holds(id) ?? false;
}

export function taskManagerViewHides(id: number): boolean {
  return active()?.viewHides(id) ?? false;
}

export function taskManagerViewFilterOn(): boolean {
  return active()?.viewFilterOn() ?? false;
}

export function clearTaskManagerViewFilter(): void {
  active()?.clearViewFilter();
}
