import { tick } from 'svelte';
import { switchTiming } from '../../lib/switch-timing';
import { activePaneFace } from '../../lib/session-faces/pane-face.svelte';
import { terminalContext } from '../cells/terminal-live/actions';
import { layoutZoom } from '../engine/layout-zoom.svelte';
import { terminalLayout } from '../engine/layout.svelte';
import { PRIMARY_SLOT } from '../engine/model';
import { rowIdOfSlot } from '../engine/slot-identity';
import { activeTabFor } from '../engine/tab-groups.svelte';
import { layoutMode } from './mode.svelte';
import { liveMemberRowFor } from './names';
import { terminalComponents } from './shape';

const PHONE_QUERY = '(max-width: 1023.98px)';

export function reportPanes(nav: unknown, inPlace: boolean): void {
  void tick().then(() => {
    const timing = switchTiming();
    if (!timing) return;
    const tabs = globalThis.matchMedia?.(PHONE_QUERY).matches
      ? [layoutMode.phoneTab]
      : terminalComponents(terminalLayout.state.layout)
        .filter((slot) => !layoutZoom.isCovered(slot))
        .map((slot) => activeTabFor(terminalLayout, slot));
    const shown = tabs.filter((tab) => {
      const row = liveMemberRowFor(tab === PRIMARY_SLOT ? layoutMode.anchorRowId : rowIdOfSlot(tab));
      return row !== null && activePaneFace(row) === null;
    });
    const there = shown.filter((tab) => tab !== PRIMARY_SLOT || inPlace).flatMap((tab) => terminalContext(tab)?.controller ?? []);
    timing.panes(nav, shown.length, there);
  });
}
