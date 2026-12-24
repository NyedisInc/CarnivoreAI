/* the plugin's own */
import { resource, type Resource } from '../../opscenter/api/poll.svelte';
import { authFetch } from '../../opscenter/api/auth.svelte';
import { registerCommandAction, unregisterCommandAction, type CommandAction } from '../../plugins/sdk/command-actions';
import { t } from '../i18n/index.svelte';
import { failureReason } from '../errors/failure-reason';
import { announce, announceFailure } from '../sidebar-shell/interaction-globals';
import { addLocalToast } from '../toast-surface';
import { sidebarTabs } from '../dynamic-tabs/tab-store.svelte';
import { pluginTabs } from './plugin-tabs.svelte';
import { showDrawerForPage } from '../drawer/show-drawer';
import { openTabFlyout } from '../../plugins/sdk/tab-flyout';
import { openRunTerminal } from '../runs/run-panel';
import type { RunInfo } from '../runs/runs-api';

export const ACTIONS_ROUTE = '/cplug-owner/command-actions';
export const CLICK_ROUTE = '/cplug-owner/command-action';
export const CPLUGS_TOPIC = 'cplugs';
const POLL_MS = 30000;
const OWNER_PREFIX = 'cplug:';

export interface SidecarAction {
  cplug_id: string;
  name: string;
  unverified: boolean;
  id: string;
  label: string;
  starts_with: string[];
  contains: string[];
}

export interface ClickAnswer {
  run: RunInfo | null;
  notice: string | null;
  open?: 'tab' | null;
}

export const NOTICE_KIND = 'PluginCommandNotice';

export function openPluginTab(cplugId: string): boolean {
  const mine = pluginTabs.list.filter((e) => e.plugin.cplugId === cplugId);
  const entry = mine.find((e) => e.kind === 'sidebar_tab') ?? mine.find((e) => e.kind === 'page');
  if (!entry || !sidebarTabs.open(entry.tabId)) return false;
  showDrawerForPage();
  return openTabFlyout(entry.tabId);
}

function showNotice(name: string, notice: string): void {
  announce(`${name}: ${notice}`);
  if (!addLocalToast({ id: `cplug-notice:${Date.now()}`, session_id: null, kind: NOTICE_KIND, title: name, body: notice,
    session_label: t('cplug_ui.notice_surface'), local: true })) console.warn('[cplug-command-action] no toast surface for', notice);
}

export function claims(action: Pick<SidecarAction, 'starts_with' | 'contains'>, text: string): boolean {
  const trimmed = text.trim();
  return action.starts_with.some((p) => trimmed.startsWith(p)) || action.contains.some((c) => trimmed.includes(c));
}

export function clickAction(action: SidecarAction, text: string, fetcher: typeof authFetch = authFetch): Promise<ClickAnswer> {
  return fetcher<ClickAnswer>(CLICK_ROUTE, { method: 'POST', body: JSON.stringify({ cplug_id: action.cplug_id, action: action.id, text }) });
}

export function toCommandAction(action: SidecarAction, open: (runId: string) => void = openRunTerminal,
  fetcher: typeof authFetch = authFetch): CommandAction {
  return {
    plugin: `${OWNER_PREFIX}${action.cplug_id}`,
    id: `${action.cplug_id}.${action.id}`,
    label: () => action.label,
    mark: () => t(action.unverified ? 'cplug_ui.mark.unverified' : 'cplug_ui.mark.third_party'),
    enabled: () => true,
    targetOf: (text) => (claims(action, text) ? text : null),
    run: async (text) => {
      try {
        const answer = await clickAction(action, text, fetcher);
        if (answer.run) open(answer.run.id);
        else if (answer.notice) showNotice(action.name, answer.notice);
        if (answer.open === 'tab' && !openPluginTab(action.cplug_id)) showNotice(action.name, t('cplug_ui.open_unavailable', { name: action.name }));
      } catch (err) {
        announceFailure(t('cplug_ui.command_action_failed', { name: action.name, reason: failureReason(err) }));
      }
    },
  };
}

let current: Resource<{ actions: SidecarAction[] }> | null = null;
let stopSync: (() => void) | null = null;
let refs = 0;
const held = new Map<string, CommandAction>();

export function syncActions(actions: readonly SidecarAction[]): void {
  const next = new Map<string, SidecarAction>(actions.map((a) => [`${a.cplug_id}.${a.id}`, a]));
  for (const [key, entry] of held) {
    if (!next.has(key)) {
      unregisterCommandAction(entry.plugin, entry.id);
      held.delete(key);
    }
  }
  for (const [key, action] of next) {
    const entry = toCommandAction(action);
    registerCommandAction(entry);
    held.set(key, entry);
  }
}

export function acquireSidecarCommandActions(): void {
  refs += 1;
  if (current !== null) return;
  const read = resource<{ actions: SidecarAction[] }>(() => authFetch(ACTIONS_ROUTE), {
    intervalMs: POLL_MS, topics: [CPLUGS_TOPIC], name: 'sidecar-command-actions', demo: () => ({ actions: [] }),
  });
  current = read;
  stopSync = $effect.root(() => {
    $effect(() => syncActions(read.data?.actions ?? []));
  });
}

export function releaseSidecarCommandActions(): void {
  if (current === null) return;
  refs -= 1;
  if (refs > 0) return;
  current.stop();
  stopSync?.();
  current = null;
  stopSync = null;
  refs = 0;
  syncActions([]);
}
