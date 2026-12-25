import { faceFacts } from '../../../lib/sessions/agent-marks';
import { sessionBarTint } from '../../../lib/sidebar-shell/tint';
import { tick } from 'svelte';
import { terminalLayout } from '../../engine/layout.svelte';
import { activeTabFor, openTab, removeTab, replaceTab, selectTab, tabsFor } from '../../engine/tab-groups.svelte';
import { browserRunningHost, type RunningHost } from '../../../lib/launchpad/running-host';
import { ACTION_CLOSE, runRowAction } from '../../../lib/launchpad/running-actions';
import type { RunningSessionRow } from '../../../lib/sessions/types';
import { createAsTab } from '../../engine/tab-landing';
import { focusTab } from '../../engine/tab-drag';
import { buildTabMenu } from '../../shell/tab-menu';
import type { TabItem } from '../../shell/TabStrip.svelte';
import { t } from '../../../lib/i18n/index.svelte';
import type { ProjectResponse, SessionInfo } from '../../api/types';
import { inputFocus } from '../../lib/input-focus.svelte';
import { PRIMARY_SLOT } from '../../engine/model';
import { PRIMARY_BIND_EVENT } from '../../engine/primary-bind';
import {
  openHome, openSession as navigateTo, primarySessionId, primaryTmuxName, startNewSession, startNewSessionInProject,
} from '../../api/host';
import { sessions, asleep, recent, projects, wakeOrPick, openBlueprints } from '../../api';
import { shownRows, waitedRow } from '../../api/confirmed-rows.svelte';
import { openModal } from '../../../lib/modal';
import LaunchModal from '../../../lib/blueprints/LaunchModal.svelte';
import { listBlueprints } from '../../../lib/blueprints/api';
import type { Blueprint } from '../../../lib/blueprints/types';
import { asleepRows, isAsleepRow } from '../running-sessions/asleep';
import { rowFor, sessionIdOf } from '../terminal-viewer/meta';
import { takenSlots } from '../../engine/components-actions';
import { isTabSlot } from '../../engine/tabs';
import { pageIdOfTab, pageTabId } from '../../engine/page-tabs';
import { isNonSessionTab, isWidgetTab, widgetIdOfTab, widgetTabId } from '../../engine/widget-tabs';
import { pageMenuRows, pageTabItem } from './page-tab-item';
import { widgetMenuNodes, widgetTabItem } from './widget-tab-item';
import { moveWidgetTabOptions } from './widget-tab-source.svelte';
import { browsers, createBrowser } from '../../../lib/browser/api.svelte';
import { openPages } from '../../../lib/browser/pages.svelte';
import { openFiles } from '../../../lib/open-files/api.svelte';
import { rowIdOfSlot } from '../../engine/slot-identity';
import { showSessionTab, tabOfSession } from '../../engine/show-session-tab';
import { transportFor } from '../terminal-live/connection.svelte';
import { layoutActive } from '../../layouts/mode.svelte';
import { anchorGone, removeAnchor } from '../../layouts/page.svelte';
import type { TabSource } from '../../layouts/phone.svelte';
import { createTabContextMenu } from './tab-context-menu.svelte';
import { registerTabGroup } from './tab-step';
import { failureReason } from '../../../lib/errors/failure-reason';

function displayName(label: string | null, tmuxName: string | null): string | null {
  const resolver = (globalThis as {
    SessionLabel?: { resolve(row: { label: string | null; name: string | null }): string | null };
  }).SessionLabel;
  return resolver ? resolver.resolve({ label, name: tmuxName }) : (label ?? '').trim() || null;
}

export const PRIMARY_SESSION_GONE_EVENT = 'cloude:primary-session-gone';

interface ThemeRegistry {
  getSessionManifest?(context: { pinnedTheme: string | null }): { cssVars?: Record<string, string> } | null;
  onXtermThemeChange?(callback: () => void): () => void;
}

function themes(): ThemeRegistry | undefined {
  return (globalThis as { Themes?: ThemeRegistry }).Themes;
}

export function createTabController(instance: () => string, focusPane: (tab: string) => void, source?: TabSource) {
  const tabs = $derived(source ? source.tabs() : tabsFor(terminalLayout, instance()));
  const active = $derived(source ? source.active() : activeTabFor(terminalLayout, instance()));

  let boundSession = $state(primarySessionId());
  $effect(() => {
    boundSession = primarySessionId();
    const onBind = (event: Event): void => {
      const id = (event as CustomEvent<{ sessionId?: string }>).detail?.sessionId;
      if (id) boundSession = id;
    };
    globalThis.addEventListener(PRIMARY_BIND_EVENT, onBind);
    return () => globalThis.removeEventListener(PRIMARY_BIND_EVENT, onBind);
  });

  $effect(() => {
    if (instance() !== PRIMARY_SLOT) return;
    const onGone = (): void => {
      if (layoutActive()) void anchorGone();
      else close(PRIMARY_SLOT, true);
    };
    globalThis.addEventListener(PRIMARY_SESSION_GONE_EVENT, onGone);
    return () => globalThis.removeEventListener(PRIMARY_SESSION_GONE_EVENT, onGone);
  });

  $effect(() => (source ? undefined : registerTabGroup(instance(), { tabs: () => tabs, active: () => active, select })));

  let themeRevision = $state(0);
  $effect(() => themes()?.onXtermThemeChange?.(() => (themeRevision += 1)));

  function accentFor(pinnedTheme: string | null): string | null {
    void themeRevision;
    return themes()?.getSessionManifest?.({ pinnedTheme })?.cssVars?.['--color-accent'] ?? null;
  }

  function sessionOf(tab: string): string {
    if (tab !== PRIMARY_SLOT) return sessionIdOf(tab, shownRows());
    if (rowFor(shownRows(), boundSession)) return boundSession;
    const tmux = primaryTmuxName();
    const same = tmux ? shownRows()?.find((row) => row.tmux_session === tmux) : null;
    return same?.session?.id ?? boundSession;
  }

  function sleepingFor(rowId: number | null) {
    return rowId === null ? null : (asleep.data ?? []).find((rec) => rec.id === rowId && rec.asleep !== false) ?? null;
  }

  const items = $derived<TabItem[]>(
    tabs.map((id) => {
      const pageId = pageIdOfTab(id);
      if (pageId !== null) return pageTabItem(id, pageId);
      const widgetId = widgetIdOfTab(id);
      if (widgetId !== null) return widgetTabItem(id, widgetId);
      const sessionId = sessionOf(id);
      const row = rowFor(shownRows(), sessionId);
      const rowId = row ? null : rowIdOfSlot(id);
      const sleeping = sleepingFor(rowId);
      // neither live nor asleep
      const stored = row || sleeping || rowId === null
        ? null
        : (recent.data?.sessions ?? []).find((rec) => rec.id === rowId) ?? null;
      const waited = row || sleeping || stored ? null : waitedRow(rowId);
      return {
        id,
        name: displayName(
          row?.label ?? sleeping?.title ?? stored?.title ?? waited?.label ?? null,
          row?.tmux_session ?? sleeping?.tmux_name ?? stored?.tmux_name ?? waited?.tmux_session ?? (id === PRIMARY_SLOT ? primaryTmuxName() || null : null),
        ) || sessionId,
        family: row?.agent_family ?? sleeping?.agent_family ?? stored?.agent_family ?? null,
        tint: accentFor(row?.pinned_theme ?? sleeping?.pinned_theme ?? null),
        bar: sessionBarTint(row?.project_id ?? sleeping?.project_id ?? stored?.project_id ?? null, accentFor(row?.pinned_theme ?? sleeping?.pinned_theme ?? null)),
        face: row
          ? faceFacts(row, { transport: transportFor(sessionId) })
          : faceFacts(
              {
                agent_family: sleeping?.agent_family ?? stored?.agent_family ?? null,
                agent_wrapper_icon: sleeping?.agent_wrapper_icon ?? stored?.agent_wrapper_icon ?? null,
                unread: sleeping?.unread,
              },
              { lifecycle: sleeping ? 'asleep' : undefined, transport: transportFor(sessionId) },
            ),
        workflow: row?.workflow_active === true,
        agent: row ? (row as unknown as Record<string, unknown>) : null,
      };
    }),
  );

  const holdsInput = $derived(
    inputFocus.owner === active || (inputFocus.owner === null && inputFocus.selected === active),
  );

  const activePin = $derived.by(() => {
    if (isNonSessionTab(active)) return null;
    const row = rowFor(shownRows(), sessionOf(active));
    return row ? row.pinned_theme ?? null : sleepingFor(rowIdOfSlot(active))?.pinned_theme ?? null;
  });

  function select(tab: string): void {
    if (tab === active) {
      if (!isNonSessionTab(tab)) inputFocus.claim(tab);
      void tick().then(() => focusPane(tab));
      return;
    }
    if (!isNonSessionTab(tab)) inputFocus.claim(tab);
    if (source) source.select(tab);
    else selectTab(terminalLayout, instance(), tab);
    void tick().then(() => focusPane(tab));
  }

  function close(tab: string, automatic = false): void {
    if (tab === PRIMARY_SLOT && layoutActive()) {
      void removeAnchor();
      return;
    }
    const at = tabs.indexOf(tab);
    const next = tabs[at + 1] ?? tabs[at - 1];
    if (tab !== PRIMARY_SLOT) {
      if (tab === active && next && !isNonSessionTab(next)) inputFocus.claim(next);
      removeTab(terminalLayout, tab);
      if (isWidgetTab(tab)) moveWidgetTabOptions(tab, null);
      return;
    }
    if (!next) {
      openHome();
      return;
    }
    const id = sessionOf(next);
    navigateTo(id, rowFor(shownRows(), id)?.tmux_session ?? null, { gesture: automatic !== true });
  }

  async function kill(tab: string): Promise<void> {
    if (isNonSessionTab(tab)) {
      close(tab);
      return;
    }
    const sessionId = sessionOf(tab);
    const row = rowFor(shownRows(), sessionId);
    const tmuxName = row?.tmux_session ?? (tab === PRIMARY_SLOT ? primaryTmuxName() : '');
    if (!tmuxName) return;
    const real = browserRunningHost();
    let killed = false;
    const host: RunningHost = {
      ...real,
      async destroySession(id: string): Promise<unknown> {
        const result = await real.destroySession(id);
        killed = true;
        return result;
      },
      async destroyExternalSession(name: string): Promise<unknown> {
        const result = await real.destroyExternalSession(name);
        killed = true;
        return result;
      },
    };
    const target = { name: tmuxName, label: row?.label ?? null, session_id: sessionId } as RunningSessionRow;
    await runRowAction(target, ACTION_CLOSE, host, t);
    void sessions.refresh();
    if (killed) close(tab, true);
  }

  let newAnchor = $state<HTMLElement | null>(null);

  /* there is nothing */
  let blueprintRows = $state<Blueprint[]>([]);
  let blueprintsFailed = $state(false);
  $effect(() => {
    if (!newAnchor) return;
    void listBlueprints()
      .then((list) => {
        blueprintsFailed = list.status !== 'ok';
        if (list.status === 'ok') blueprintRows = list.blueprints;
      })
      .catch((error: unknown) => {
        blueprintsFailed = true;
        console.warn('terminal-group: the blueprint list could not be read', error);
      });
  });

  function launchBlueprintFromMenu(blueprint: Blueprint): void {
    closeMenu();
    void openModal(LaunchModal, { uuid: blueprint.blueprint_uuid, name: blueprint.name });
  }

  function openSession(sessionId: string): void {
    const tab = tabOfSession(sessionId, boundSession);
    showSessionTab(sessionId, instance(), boundSession);
    void tick().then(() => focusTab(tab));
  }

  function openPage(browserId: string): void {
    newAnchor = null;
    openTab(terminalLayout, instance(), pageTabId(browserId));
  }

  function swapWidgetTab(tab: string, to: string): void {
    if (replaceTab(terminalLayout, tab, to)) moveWidgetTabOptions(tab, to);
  }

  function openWidget(widgetId: string, target?: string): void {
    newAnchor = null;
    openTab(terminalLayout, instance(), widgetTabId(widgetId, target));
  }

  async function createBrowserTab(): Promise<void> {
    newAnchor = null;
    const layoutKey = terminalLayout.session;
    try {
      const made = await createBrowser();
      if (terminalLayout.session === layoutKey) openPage(made.id);
    } catch (err) {
      console.error('tab menu: browser create refused', err);
      terminalLayout.announce(t('browser.create_failed', { detail: failureReason(err) }));
    }
  }

  const pagesAllowed = $derived(!source);

  function landCreated(id: string): void {
    const layoutKey = terminalLayout.session;
    void Promise.resolve(sessions.refresh(true)).then(() => {
      if (terminalLayout.session === layoutKey) openSession(id);
    });
  }

  function activeTabAdjacentContext():
    | {
        project: {
          id: number;
          name: string;
          path: string;
          root: string;
          defaultLaunchProfile: string | null;
          companyId: number | null;
          color?: string | null;
        };
        tabLabel: string;
      }
    | null {
    if (!active || isNonSessionTab(active)) return null;
    const sessionId = sessionOf(active);
    const row = rowFor(shownRows(), sessionId);
    const list = projects.data ?? [];
    if (!row || list.length === 0) return null;
    const wd = (row.session?.working_dir ?? '').replace(/\/+$/, '');
    const match =
      (row.project_id != null ? list.find((p) => p.id === row.project_id) : undefined) ??
      (wd
        ? list.find((p) => {
            const pRec = p as unknown as { path?: string; root?: string };
            const pRoot = (pRec.root || pRec.path || '').replace(/\/+$/, '');
            return Boolean(pRoot) && (wd === pRoot || wd.startsWith(`${pRoot}/`));
          })
        : undefined);
    if (!match) return null;
    const pRec = match as unknown as {
      id: number;
      name: string;
      path?: string;
      root?: string;
      default_launch_profile?: string | null;
      company_id?: number | null;
      color?: string | null;
    };
    const tabLabel =
      displayName(row.label ?? null, row.tmux_session ?? null) || match.name;
    return {
      project: {
        id: pRec.id,
        name: pRec.name,
        path: pRec.path || pRec.root || '',
        root: pRec.root || pRec.path || '',
        defaultLaunchProfile: pRec.default_launch_profile ?? null,
        companyId: pRec.company_id ?? null,
        color: pRec.color ?? null,
      },
      tabLabel,
    };
  }

  function create(kind: 'agent' | 'terminal'): void {
    newAnchor = null;
    if (kind === 'agent') {
      const adjacent = activeTabAdjacentContext();
      const opts = adjacent ? { entryContext: 'tab_plus' as const, adjacent } : { entryContext: 'top_plus' as const };
      void createAsTab(() => startNewSession('agent', opts), landCreated);
      return;
    }
    void createAsTab(() => startNewSession(kind), landCreated);
  }

  function createInProject(project: ProjectResponse): void {
    newAnchor = null;
    void createAsTab(() => startNewSessionInProject(project as unknown as Record<string, unknown>), landCreated);
  }

  function closeMenu(): void {
    const anchor = newAnchor;
    newAnchor = null;
    anchor?.focus();
  }

  async function wakeAsleepRow(row: SessionInfo): Promise<void> {
    if (!isAsleepRow(row)) return;
    await wakeOrPick(row.session_uuid, row.tmux_session ?? '', displayName(row.label ?? null, row.tmux_session ?? null) || row.session.id);
    await Promise.all([asleep.refresh(), sessions.refresh()]);
  }

  const menuRows = $derived.by(() => {
    const live = (sessions.data ?? []) as SessionInfo[];
    const liveNames = new Set(live.map((row) => row.tmux_session).filter((n): n is string => !!n));
    return [...live, ...asleepRows(asleep.data ?? [], liveNames)];
  });

  const layoutTabs = $derived(source ? source.tabs() : takenSlots(terminalLayout).filter(isTabSlot).flatMap((slot) => tabsFor(terminalLayout, slot)));

  const layoutSessionIds = $derived(
    layoutTabs
      .filter((tab) => !isNonSessionTab(tab))
      .map(sessionOf),
  );

  const menu = $derived(
    newAnchor
      ? buildTabMenu({
          rows: menuRows,
          name: (row) => displayName(row.label ?? null, row.tmux_session ?? null) || row.session.id,
          open: (id) => {
            closeMenu();
            openSession(id);
          },
          wake: (row) => {
            closeMenu();
            void wakeAsleepRow(row);
          },
          newAgent: () => create('agent'),
          newAgentInProject: (project) => createInProject(project),
          newTerminal: () => create('terminal'),
          openBlueprints: () => {
            closeMenu();
            openBlueprints();
          },
          blueprints: blueprintRows,
          blueprintsFailed,
          launchBlueprint: launchBlueprintFromMenu,
          openSessionIds: new Set(tabs.filter((tab) => !isNonSessionTab(tab)).map(sessionOf)),
          pages: pagesAllowed
            ? pageMenuRows(openPages.data ?? [], openFiles.data ?? [], browsers.data ?? [], new Set(tabs))
            : null,
          openPage,
          newBrowser: () => void createBrowserTab(),
          widgets: pagesAllowed ? widgetMenuNodes(new Set(layoutTabs), openWidget, new Set(takenSlots(terminalLayout))) : null,
          layoutSessionIds,
          projects: projects.data ?? [],
        })
      : [],
  );

  const tabContext = createTabContextMenu({ sessionOf, sleepingFor, close });

  return {
    get tabs() {
      return tabs;
    },
    get active() {
      return active;
    },
    get holdsInput() {
      return holdsInput;
    },
    get items() {
      return items;
    },
    get activePin() {
      return activePin;
    },
    get menu() {
      return menu;
    },
    get newAnchor() {
      return newAnchor;
    },
    set newAnchor(anchor: HTMLElement | null) {
      newAnchor = anchor;
    },
    sessionOf,
    select,
    close,
    kill,
    openTabMenu: tabContext.open,
    swapWidgetTab,
    get tabMenuAnchor() {
      return tabContext.anchor;
    },
    get tabMenuNodes() {
      return tabContext.nodes;
    },
    closeTabMenu: tabContext.close,
  };
}
