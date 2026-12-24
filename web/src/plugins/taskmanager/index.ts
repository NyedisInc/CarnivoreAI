import manifest from '../../../../src/plugins/taskmanager/carnivore.toml';
import type { Component } from 'svelte';
import type { CplugManifest, CplugWeb, Contribution } from '../sdk';
import { publishActiveProject, registerMarkdown, registerViewedMarker, registerTaskLargeView, registerSwarmAgentActions, registerSwarmFace, registerSwarmRoster, unregisterSwarmAgentActions, unregisterSwarmFace, unregisterSwarmRoster } from '../sdk';
import HuddleSwarmSettings from './HuddleSwarmSettings.svelte';
import SwarmMemberFace from './swarm/SwarmMemberFace.svelte';
import { registerSwarmFlyout } from './swarm-flyout';
import { taskManagerTab } from './task-manager-tab';
import { largeTab } from './large/large-tab';
import { largeViewDoor } from './large/large-door';
import { startTaskManager } from './huddle.svelte';
import { openAgentTerminal } from './agents/agent-terminal';
import { renameAgent, turnOffAgent, wakeAgent } from './chat/chat-api';
import { refreshRoster, startSwarmRoster, swarmRoster } from './agents/agent-roster.svelte';
import { startFocus } from './task-manager-focus.svelte';
import { startViewCommands } from './task-manager-view-commands';
import TaskManagerMarkdown from './TaskManagerMarkdown.svelte';
import { mdPlain } from './task-manager-markdown';
import { startProgress } from './task-manager-progress.svelte';
import { startSwarmSwitch } from '../../lib/swarm-switch/control.svelte';
import { startSendQueue } from './task-manager-send-queue.svelte';
import { chatWidget } from './chat';
import { taskManagerCells } from './cells';
import { registerPeek } from './peek/peek';
import { unregisterToastFocus } from './reveal/toast-focus';
import { markViewed } from './viewed/viewed-api';
import { roleActions } from './session-roles-action';
import { startSessionNudge } from './task-manager-session-prefs';
import './swarm/characters/characters.css';

export const SETTINGS_PANEL_ID = 'taskmanager';

const settingsPanel: Contribution<'settings-panel'> = {
  id: SETTINGS_PANEL_ID,
  surface: 'settings-panel',
  enabled: () => true,
  payload: { Panel: HuddleSwarmSettings as unknown as Component<Record<string, never>> },
};

export const taskmanagerCplug: CplugWeb = {
  id: 'taskmanager',
  manifest: manifest as CplugManifest,
  tabs: [taskManagerTab, largeTab],
  widgets: [chatWidget],
  cells: taskManagerCells,
  plugins: [...roleActions, settingsPanel as unknown as Contribution],
  stop: () => {
    unregisterSwarmFace();
    unregisterSwarmRoster();
    unregisterSwarmAgentActions();
    unregisterToastFocus();
  },
  start: () => {
    startSwarmSwitch();
    registerSwarmFlyout();
    registerSwarmFace(SwarmMemberFace);
    startTaskManager();
    registerSwarmRoster({ agents: () => swarmRoster.agents, refresh: refreshRoster });
    registerPeek();
    registerTaskLargeView(largeViewDoor);
    registerViewedMarker(markViewed); // the Task Manager
    registerSwarmAgentActions({ wake: wakeAgent, rename: renameAgent, turnOff: turnOffAgent, openTerminal: openAgentTerminal });
    startSwarmRoster();
    startFocus();
    registerMarkdown({ Block: TaskManagerMarkdown, plain: mdPlain });
    startViewCommands();
    startSessionNudge();
    startSendQueue();
    startProgress();
    publishActiveProject();
  },
};
