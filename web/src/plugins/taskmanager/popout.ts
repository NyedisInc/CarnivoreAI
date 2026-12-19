import manifest from '../../../../src/plugins/taskmanager/carnivore.toml';
import { registerMarkdown, type CplugManifest, type CplugPopout } from '../sdk';
import TaskManagerMarkdown from './TaskManagerMarkdown.svelte';
import { mdPlain } from './task-manager-markdown';
import { taskManagerTab } from './task-manager-tab';
import { chatWidget } from './chat';
import { taskManagerCells } from './cells';
import { registerPeek } from './peek/peek';

export const taskManagerPopout: CplugPopout = { id: 'taskmanager', manifest: manifest as CplugManifest, tabs: [taskManagerTab], widgets: [chatWidget], cells: taskManagerCells,
  start: () => { registerMarkdown({ Block: TaskManagerMarkdown, plain: mdPlain }); registerPeek(); } };
