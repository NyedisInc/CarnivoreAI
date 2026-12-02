/* is gone with */
import type { BadgeStatus } from './task-manager-prefs.svelte';

export function badgeLabelKey(status: BadgeStatus): string {
  return `cplug.taskmanager.badge_menu.${status}`;
}
