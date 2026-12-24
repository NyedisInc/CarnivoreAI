import { describe, expect, test } from 'vitest';
import { largeTab } from './large-tab';
import { taskManagerPrefs } from '../task-manager-prefs.svelte';
import { swarmSwitch } from '../../../lib/swarm-switch/control.svelte';

describe('the large view is on offer whatever the Swarm switch and the Swarm tab say (#3586)', () => {
  test('present with the Swarm off and the Swarm tab hidden, so its open button never falls back silently', () => {
    swarmSwitch.data = { enabled: false };
    taskManagerPrefs.showTab = false;
    expect(largeTab.present?.() ?? true).toBe(true);
    swarmSwitch.data = { enabled: true };
    taskManagerPrefs.showTab = true;
    expect(largeTab.present?.() ?? true).toBe(true);
  });
});
