import { lazyComponent } from '../../sdk';
import { registerBoardHeaderKey } from '../board-header-keys';
import { publicLinksOn } from './public-links-on';
import { registerVisitorSource } from './visitor-source';

const ShareLinkKey = lazyComponent(() => import('./ShareLinkKey.svelte'), 'reviewboard');
const VisitorsKey = lazyComponent(() => import('./VisitorsKey.svelte'), 'reviewboard');

export function registerBoardKeys(): void {
  registerBoardHeaderKey({ id: 'reviewboard.share', component: ShareLinkKey, enabled: publicLinksOn });
  registerBoardHeaderKey({ id: 'reviewboard.visitors', component: VisitorsKey, enabled: publicLinksOn });
  registerVisitorSource(); // the history bar
}
