/* the Task Manager */
import { SvelteMap } from 'svelte/reactivity';

export interface CommandAction {
  plugin: string;
  id: string;
  label: () => string;
  mark?: () => string;
  enabled: () => boolean;
  targetOf: (text: string) => string | null;
  run: (target: string) => Promise<void> | void;
}

export interface OfferedCommandAction {
  action: CommandAction;
  target: string;
}

export class CommandActionConflict extends Error {}

const actions = new SvelteMap<string, CommandAction>();

export function registerCommandAction(action: CommandAction): void {
  const owner = [...actions.values()].find((held) => held.id === action.id && held.plugin !== action.plugin);
  if (owner) throw new CommandActionConflict(`command action "${action.id}" is already registered by plugin "${owner.plugin}"`);
  actions.set(`${action.plugin}:${action.id}`, action);
}

export function unregisterCommandAction(plugin: string, id: string): void {
  actions.delete(`${plugin}:${id}`);
}

export function commandActionsFor(text: string): OfferedCommandAction[] {
  const offered: OfferedCommandAction[] = [];
  for (const action of actions.values()) {
    if (!action.enabled()) continue;
    const target = action.targetOf(text);
    if (target !== null) offered.push({ action, target });
  }
  return offered;
}

export function resetCommandActions(): void {
  actions.clear();
}
