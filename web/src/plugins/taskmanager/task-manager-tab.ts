import { lazyComponent, type DynamicTabDef } from '../sdk';
import { swarmIsOn } from '../../lib/swarm-switch/control.svelte';
import { huddle } from './huddle.svelte';
import { taskManagerPrefs } from './task-manager-prefs.svelte';
import { LIST_PARAM } from './huddle-model';
import { TASK_MANAGER_TAB } from './huddle-tab-id';

const HuddleBody = lazyComponent(() => import('./HuddleBody.svelte'), 'taskmanager');
const SwarmTitleActions = lazyComponent(() => import('./swarm/SwarmTitleActions.svelte'), 'taskmanager');

export const taskManagerTab: DynamicTabDef = {
  id: TASK_MANAGER_TAB,
  labelKey: 'cplug.taskmanager.tab',
  icon: 'swarm',
  order: 35,
  persist: false,
  present: () => taskManagerPrefs.showTab && swarmIsOn(),
  focusOnAppear: false,
  open: () => taskManagerPrefs.showTab && swarmIsOn(),
  widgetArea: 'glance',
  popout: true,
  popoutMulti: true,
  popoutParams: () => ({ [LIST_PARAM]: huddle.selected }),
  body: { component: HuddleBody, titleKey: 'cplug.taskmanager.title', titleActions: SwarmTitleActions },
};
