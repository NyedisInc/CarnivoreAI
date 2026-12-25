import manifest from '../../../../src/plugins/messaging/carnivore.toml';
import type { CplugManifest, CplugWeb } from '../sdk';

export const messagingCplug: CplugWeb = {
  id: 'messaging',
  manifest: manifest as CplugManifest,
};
