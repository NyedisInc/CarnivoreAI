import type { HuddleItem, TaskManagerMessage } from '../huddle-model';
import { isApproved, isSystemLine, messageTime, stateKey } from '../huddle-model';
import { holdAggregate, huddle, itemsOnScreen } from '../huddle.svelte';
import { STATUS_ICON, statusIconColor, statusKey, statusOf, type TaskManagerStatus } from '../huddle-status';
import { reviewOf } from '../huddle-review';
import { wrapperParts } from '../huddle-density';

export { default as TaskReview } from '../HuddleReview.svelte';
export { default as TaskReply } from '../HuddleReply.svelte';
export { isApproved, isSystemLine, messageTime, stateKey, STATUS_ICON, statusIconColor, statusKey, statusOf, reviewOf, wrapperParts };

export type TaskItem = HuddleItem;
export type TaskMessage = TaskManagerMessage;
export type TaskStatus = TaskManagerStatus;
export const tasksOnScreen = itemsOnScreen;
export const holdTaskRows = holdAggregate;

export function taskGroups(): NonNullable<typeof huddle.groups> {
  return huddle.groups ?? [];
}

export function listNameOf(list: string): string | null {
  return huddle.lists.find((row) => row.key === list)?.name ?? null;
}
