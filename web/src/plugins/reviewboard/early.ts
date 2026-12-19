import type { CplugWidget } from '../sdk';
import { reviewWidgetMeta } from './review-widget-meta';

export const earlyKinds: readonly { readonly kind: string; readonly meta: CplugWidget['meta'] }[] = [
  { kind: 'reviewboard.review', meta: reviewWidgetMeta },
];
