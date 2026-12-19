import { openMenuPages } from '../menu-page/menu-page-shell.svelte';
import { rg } from './row-globals';

export function onHomeScreen(): boolean {
  return rg().App?.currentScreen === 'launchpad';
}

export function terminalScreenShowing(): boolean {
  return !onHomeScreen() && !rg().CloudeWeb?.browsers?.showing?.() && openMenuPages().length === 0;
}
