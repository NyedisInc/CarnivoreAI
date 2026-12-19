import type { ComponentProps } from 'svelte';
import type Mk2TaskTabs from '../mk2/Mk2TaskTabs.svelte';

export type OpenTaskItem = ComponentProps<typeof Mk2TaskTabs>['item'];

export interface OpenTaskStore {
  find: (id: number) => OpenTaskItem | null;
  load: (id: number) => Promise<void>;
  start: () => void;
}

let store: OpenTaskStore | null = null;
let warned = false;

function bound(): OpenTaskStore | null {
  if (!store && !warned) {
    warned = true;
    console.warn('task manager: the open task store is not bound (bind it where the cells are listed, plugins/taskmanager/cells.ts)');
  }
  return store;
}

export function bindOpenTaskStore(next: OpenTaskStore): void {
  store = next;
}

export function heldTask(id: number): OpenTaskItem | null {
  return bound()?.find(id) ?? null;
}

export function loadWholeThread(id: number): Promise<void> {
  return bound()?.load(id) ?? Promise.resolve();
}

export function startOpenTaskStore(): void {
  bound()?.start();
}
