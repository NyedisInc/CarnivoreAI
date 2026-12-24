import { activeFlyout, openFlyout } from '../../lib/sidebar-widgets/flyout.svelte';
import { tabFlyoutId } from '../../lib/sidebar-widgets/tab-flyouts';

export function openTabFlyout(tab: string): boolean {
  return openFlyout(tabFlyoutId(tab));
}

export function isTabFlyoutOpen(tab: string): boolean {
  return activeFlyout() === tabFlyoutId(tab);
}
