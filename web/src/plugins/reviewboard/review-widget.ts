import type { CplugWidget } from '../sdk';
import ReviewWidget from './ReviewWidget.svelte';
import { reviewWidgetMeta } from './review-widget-meta';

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
