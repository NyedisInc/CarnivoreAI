import manifest from '../../../../src/plugins/argent/carnivore.toml';
import type { Component } from 'svelte';
import { lazyComponent, type CplugManifest, type CplugWeb, type Contribution } from '../sdk';

const ArgentSettings = lazyComponent(() => import('./ArgentSettings.svelte'), 'argent');

export const SETTINGS_PANEL_ID = 'argent';

const settingsPanel: Contribution<'settings-panel'> = {
  id: SETTINGS_PANEL_ID,
  surface: 'settings-panel',
  enabled: () => true,
  payload: { Panel: ArgentSettings as unknown as Component<Record<string, never>> },
};

export const argentCplug: CplugWeb = {
  id: 'argent',
  manifest: manifest as CplugManifest,
  plugins: [settingsPanel as unknown as Contribution],
};
