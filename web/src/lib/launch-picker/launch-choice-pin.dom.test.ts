/** @vitest-environment jsdom */
import { afterEach, beforeAll, expect, test } from 'vitest';

import { mountLaunchChoice } from './open';
import type { PickerRow } from './picker-model';
import type { LaunchProfilesApi } from '../launch-profiles-page/api';

const api = {
    list: async () => ({ revision: 1, profiles: [] }),
    accounts: async () => [],
} as unknown as LaunchProfilesApi;
const rows = [{ value: '', label: 'as launched', harness: 'claude', icon: null, account: 'active account', model: 'default model', modelMode: 'default', badge: '', permissions: 'harness_default', isDefault: false, connectionId: null, tags: [], detail: '', data: { family: '' }, disabled: false }] as unknown as PickerRow[];
const accounts = { options: [{ id: 'work', name: 'work' }, { id: 'play', name: 'play' }], selected_id: 'work', pinned: true };

async function settle(): Promise<void> { for (let i = 0; i < 20; i += 1) await Promise.resolve(); }
const CLASSIC_SCRIPTS = import.meta.glob(['../../../../client/js/agent-family-icon.js', '../../../../client/js/wrapper-mark.js']);
beforeAll(async () => { for (const path of Object.keys(CLASSIC_SCRIPTS)) await CLASSIC_SCRIPTS[path]!(); });
afterEach(() => { document.body.innerHTML = ''; });

test('unticking the saved-account box survives the host re-deriving its rows', async () => {
    document.body.innerHTML = '<div id="pin-host"></div>';
    const choice = mountLaunchChoice('pin-host', { rows, value: '', accounts, api })!;
    await settle();
    const box = document.querySelector('[id$="-pin"]') as HTMLElement;
    expect(choice.account()).toMatchObject({ accountId: 'work', pinned: true });
    box.click(); await settle();
    choice.setEnabled(() => true); await settle();
    expect(choice.account()).toMatchObject({ accountId: 'work', pinned: false });
    choice.destroy();
});
