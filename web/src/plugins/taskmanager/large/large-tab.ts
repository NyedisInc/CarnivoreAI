/* the Task Manager */
import { lazyComponent, type DynamicTabDef } from '../../sdk';
import { LARGE_TAB } from './large-tab-id';

const LargeRail = lazyComponent(() => import('./LargeRail.svelte'));
const LargeReader = lazyComponent(() => import('./LargeReader.svelte'));

export const largeTab: DynamicTabDef = {
  id: LARGE_TAB,
  labelKey: 'cplug.taskmanager.large.tab',
  icon: 'expand',
  order: 36,
  persist: false,
  focusOnAppear: false,
  widgetArea: 'closed',
  mainView: LargeReader,
  mainViewOnPhone: false,
  body: { component: LargeRail, titleKey: 'cplug.taskmanager.large.title' },
};
