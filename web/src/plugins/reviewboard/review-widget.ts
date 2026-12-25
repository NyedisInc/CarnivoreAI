import { lazyComponent, type CplugWidget } from '../sdk';
import { reviewWidgetMeta } from './review-widget-meta';

const ReviewWidget = lazyComponent(() => import('./ReviewWidget.svelte'), 'reviewboard');

export const reviewWidget: CplugWidget = {
  name: 'review',
  component: ReviewWidget,
  meta: reviewWidgetMeta,
  extras: {
    category: 'tools',
    type: 'list',
    scope: 'session',
    capabilities: ['server-write', 'navigate'],
  },
  infoKeys: {
    about: 'cplug.reviewboard.widget.about',
    data: 'cplug.reviewboard.widget.data',
  },
};
