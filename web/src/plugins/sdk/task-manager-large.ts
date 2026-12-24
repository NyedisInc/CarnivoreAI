/* the Task Manager */
import { peekTaskManagerItem } from './task-manager-peek';

export interface TaskLargeViewOptions {
  tab?: string;
  message?: number;
}

export interface TaskLargeView {
  open(list: string, item: number, opts?: TaskLargeViewOptions): Promise<string | null>;
  isOpen(): boolean;
}

let registered: TaskLargeView | null = null;

export function registerTaskLargeView(impl: TaskLargeView): void {
  registered = impl;
}

export async function openTaskLargeView(list: string, item: number, opts?: TaskLargeViewOptions): Promise<string | null> {
  return registered ? registered.open(list, item, opts) : peekTaskManagerItem(list, item);
}

export function isTaskLargeViewOpen(): boolean {
  return registered?.isOpen() ?? false;
}
