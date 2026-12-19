import { createOverlayHost } from '../manager-frame/overlay-host';

export const RUNS_SCREEN_CONTAINER = 'runs-screen';
export const RUNS_HASH = '#runs';

const runsHost = createOverlayHost(RUNS_SCREEN_CONTAINER, { load: () => import('./RunsScreen.svelte') }, RUNS_HASH);

export const openRunsScreen = (): boolean => runsHost.open();

export const closeRunsScreen = (): boolean => runsHost.close();

export function wireRunsDeepLink(target?: Window | null): () => void {
  return runsHost.wireDeepLink(target);
}
