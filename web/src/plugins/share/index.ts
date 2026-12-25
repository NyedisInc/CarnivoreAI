import manifest from '../../../../src/plugins/share/carnivore.toml';
import { lazyModule, openLazy, openModal, requireAccount, t } from '../sdk';
import type { CplugManifest, CplugWeb, Contribution } from '../sdk';

const shareWindow = lazyModule(() => import('./ShareModal.svelte'), 'share');

export const ACTION_ID = 'share-read-only';

const contribution: Contribution<'session-card-action'> = {
  id: ACTION_ID,
  surface: 'session-card-action',
  order: 260,
  feature: 'share_link',
  enabled: () => true,
  payload: {
    localOnly: true,
    label: () => t('cplug.share.item'),
    async run(row): Promise<void> {
      const sessionId = row.sessionId;
      if (!sessionId) {
        console.error('[share] row carries no session id');
        return;
      }
      const open = (): Promise<unknown> => openLazy(shareWindow, ({ default: ShareModal }) =>
        openModal<null, Record<string, unknown>>(ShareModal as never, { sessionId }));
      await requireAccount({ feature: 'share_link', src: 'share_link', resume: () => void open() });
    },
  },
};

export const shareCplug: CplugWeb = {
  id: 'share',
  manifest: manifest as CplugManifest,
  plugins: [contribution],
};
