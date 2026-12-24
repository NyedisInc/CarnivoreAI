/* the Task Manager */
import { cplugEnabled, openModal, registerTaskManagerPeek, type CplugManifest } from '../../sdk';
import manifest from '../../../../../src/plugins/taskmanager/carnivore.toml';
import { hiddenByView, inList } from '../screens/OpenTask.svelte';
import { clearViewFilter, viewFilterActive } from '../task-manager-view-filter.svelte';
import { registerToastFocus } from '../reveal/toast-focus';
import TaskPeek from './TaskPeek.svelte';
import { closeActivePeek, peekOpening } from './peek-active';

export async function peekItem(list: string, id: number): Promise<string | null> {
  closeActivePeek();
  peekOpening();
  void openModal(TaskPeek, { list, id });
  return null;
}

export function registerPeek(): void {
  registerTaskManagerPeek({ enabled: () => cplugEnabled(manifest as CplugManifest), peek: peekItem, holds: inList, viewHides: hiddenByView, viewFilterOn: viewFilterActive, clearViewFilter });
  registerToastFocus();
}
