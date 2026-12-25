import { untrack } from 'svelte';
import { holdAggregate, huddle, startTaskManager } from '../../plugins/taskmanager/huddle.svelte';
import { taskManagerAddonOn } from '../task-manager-schedules/task-manager-addon.svelte';
import type { PlacementOptions } from '../../opscenter/widgets/placement-options';
import { listRows, type ListRow } from './model';

/* the Task Manager */
export function holdList(): () => void {
  return $effect.root(() => {
    const on = $derived(taskManagerAddonOn());
    $effect(() => {
      if (!on) return;
      return untrack(() => {
        startTaskManager();
        return holdAggregate();
      });
    });
  });
}

export function listRowsFor(options?: PlacementOptions): ListRow[] {
  return listRows(huddle.groups, options);
}

export function listCount(options?: PlacementOptions): number | null {
  return huddle.groups === null ? null : listRowsFor(options).length;
}
