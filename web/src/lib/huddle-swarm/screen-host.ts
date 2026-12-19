/* the Task Manager */
import { createOverlayHost } from '../manager-frame/overlay-host';
import { closeMenuPagesExcept } from '../menu-page/menu-page-shell.svelte';
import { panelInstance } from '../mount';
import { registerCplugPage } from '../../plugins/sdk/pages';
import { SWARM_BOARD_PAGE, SWARM_HASH, SWARM_PAGE } from '../../plugins/taskmanager/swarm/swarm-page';

export const HUDDLE_SWARM_CONTAINER = 'huddle-swarm-screen';
const CONTAINER = HUDDLE_SWARM_CONTAINER;

const host = createOverlayHost(CONTAINER, { load: () => import('./SwarmScreen.svelte') }, SWARM_HASH);

export function openHuddleSwarmScreen(): boolean {
  closeMenuPagesExcept(null);
  return host.open({ boardOnly: false });
}

export function toggleSwarmBoardScreen(): boolean {
  const handle = panelInstance(CONTAINER) as { isBoardOnly?: () => boolean } | null;
  if (handle?.isBoardOnly?.()) {
    host.close();
    return false;
  }
  closeMenuPagesExcept(null);
  return host.open({ boardOnly: true });
}

export const closeHuddleSwarmScreen = (): boolean => host.close();

export const wireHuddleSwarmDeepLink = (target?: Window | null): (() => void) => host.wireDeepLink(target);

registerCplugPage(SWARM_PAGE, openHuddleSwarmScreen);
registerCplugPage(SWARM_BOARD_PAGE, toggleSwarmBoardScreen);
