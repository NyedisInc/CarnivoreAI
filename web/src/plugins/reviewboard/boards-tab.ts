import { lazyComponent, type DynamicTabDef } from '../sdk';

const ReviewBoardsBody = lazyComponent(() => import('./ReviewBoardsBody.svelte'), 'reviewboard');

export const reviewboardsTab: DynamicTabDef = {
  id: 'reviewboard-boards',
  labelKey: 'cplug.reviewboard.list.tab',
  icon: 'eye',
  order: 42,
  persist: false,
  focusOnAppear: false,
  widgetArea: 'closed',
  body: { component: ReviewBoardsBody, titleKey: 'cplug.reviewboard.list.title' },
};
