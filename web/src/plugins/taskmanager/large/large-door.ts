/* the Task Manager */
import { isTabFlyoutOpen, openTabFlyout } from '../../sdk/tab-flyout';
import { peekTaskManagerItem } from '../../sdk/task-manager-peek';
import type { TaskLargeView, TaskLargeViewOptions } from '../../sdk/task-manager-large';
import { selectTask } from './large-view-state.svelte';
import { LARGE_TAB } from './large-tab-id';

function isOpen(): boolean {
  return isTabFlyoutOpen(LARGE_TAB);
}

async function open(list: string, item: number, opts?: TaskLargeViewOptions): Promise<string | null> {
  selectTask(list, item, opts?.tab, opts?.message);
  if (isOpen() || openTabFlyout(LARGE_TAB)) return null;
  return peekTaskManagerItem(list, item);
}

export const largeViewDoor: TaskLargeView = { open, isOpen };
