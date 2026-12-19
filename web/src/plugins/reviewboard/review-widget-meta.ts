import type { CplugWidget } from '../sdk';

export const reviewWidgetMeta: CplugWidget['meta'] = {
  id: 'reviewboard.review' as CplugWidget['meta']['id'],
  titleKey: 'cplug.reviewboard.widget.title',
  icon: 'eye',
  iconTone: 'oc-orange',
  showCount: false,
  chrome: 'card',
  titleHeight: 31,
  defaultRow: 'r1',
  defaultIndex: 0,
  defaultFr: 1,
  defaultHeight: 320,
  minPx: 220,
  minHeight: 140,
  widthStates: [{ name: 'narrow', min: 0 }, { name: 'wide', min: 480 }],
  heightStates: [{ name: 'strip', min: 0 }, { name: 'pane', min: 140 }],
  phoneOrder: 23,
};
