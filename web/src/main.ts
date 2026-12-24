/* with a plain */
import { bootStep } from './lib/boot-step';
import { installScreenFlags } from './lib/page-flags/page-flags';
import { installResizeLineHover } from './lib/resize-line/resize-line';
import './plugins/host/early-kinds';
import './app.css';
import './opscenter/app.css';
import './lib/first-run/boot';
import './lib/manager-frame/manager-frame.css';
import './lib/manager-frame/manager-card.css';
import './lib/menu-page/menu-page.css';
import './lib/item-settings/settings-form.css';
import './lib/icon-picker/icon-picker.css';
import './lib/tooltip/tooltip.css';
import { mount, unmount } from 'svelte';
import StatusLed from './lib/StatusLed.svelte';
import * as led from './lib/led';
import { ledHtmlForStatus, labelFor, labelWithSource, normalizeStatus } from './lib/status-dot';
import type { StatusSignals } from './lib/status-dot';
import { ensurePanel, mountPanel } from './lib/mount';
import { openForkPicker } from './lib/crosstalk/fork-picker';
import { closeCatalogScreen, openCatalogScreen, wireCatalogDeepLink } from './lib/catalog/screen-host';
import { closeWarezScreen } from './lib/catalog/warez-host';
import { closeLedgerScreen, openLedgerScreen, wireLedgerDeepLink } from './lib/ledger/screen-host';
import { mountHelpReleases, unmountHelpReleases, mountHelpFeatures, unmountHelpFeatures } from './lib/help/host';
import { closeThemesScreen, openThemesScreen, wireThemesDeepLink } from './lib/themes-page/screen-host';
import { browserBridge, closeBrowserScreen, wireBrowserDeepLink } from './lib/browser/screen-host';
import { layoutsBridge } from './lib/layouts-bridge/bridge';
import { addToMenuBridge } from './lib/add-to-menu/host';
import { rowMenuBridge } from './lib/item-menu/row-bridge';
import { installRowMenuOpener } from './lib/item-menu/row-open';
import { installStuckMarkClicks } from './lib/stuck/stuck-mark-click';
import { claimOpenMenu } from './lib/drawer-tabs/open-menu';
import { placeMenu } from './lib/drawer-tabs/add-component-menu';
import { sendToBridge } from './lib/send-to/host';
import { moveToFolderBridge } from './lib/session-move/host';
import { sidebarShell } from './lib/sidebar-shell/shell.svelte';
import { showPath } from './lib/sidebar-shell/show-path';
import { bootDrawer } from './lib/drawer/boot';
import { publishTerminalProvider } from './lib/terminal-provider/publish';
import { mountDrawerHeader } from './lib/drawer/header-mount';
import { bootListingPush } from './lib/listing-push/boot';
import { bootResourcePush } from './lib/resource-push/boot';
import { startOutbox } from './lib/outbox/outbox';
import { bootNativeShell } from './lib/native-shell/shell';
import { ensureNativeAlertsRegistered } from './lib/native-shell/native-alerts';
import { deliverStatusKey } from './lib/native-shell/status-key';
import { bootPhoneMic } from './lib/phone-mic/boot';
import { bootPackKnock } from './lib/pack-knock/boot';
import { installNotifyScreen } from './lib/notifications/screen-filter';
import { installNotifySound } from './lib/notifications/sound-player';
import { installDesktopClick } from './lib/notifications/desktop-click';
import { wireNotifyMediaOpeners } from './lib/notifications/notify-media-popup';
import { startPresenceBeacon } from './lib/notifications/presence';
import { startWatchedSession } from './lib/notifications/quiet-watched.svelte';
import { closeBlueprintsScreen, openBlueprintsScreen, wireBlueprintsDeepLink } from './lib/blueprints/screen-host';
import { openBlueprintPicker } from './lib/blueprints/blueprint-picker';
import { askLeaderConfirm } from './lib/leader-confirm/confirm';
import { askLastSessionLead } from './lib/last-session-lead/confirm';
import { confirmPositional } from './lib/confirm-ok/confirm-ok';
import { offloadPromptForLegacy } from './lib/offload-prompt/legacy';
import { closePluginsScreen, openPluginsScreen, wirePluginsDeepLink } from './lib/plugins-page/screen-host';
import { closePluginStudio, openPluginStudio } from './lib/plugin-studio/screen-host';
import { closeSkillsManagerScreen } from './lib/skills-page/screen-host';
import {
    closeChangelogScreen, closeDocsScreen,
    openDocsScreen, wireInfoPageDeepLinks,
} from './lib/info-pages/screen-host';
import { closeLogsScreen, openLogsScreen, wireLogsDeepLink } from './lib/logs-page/screen-host';
import { openRunTerminal } from './lib/runs/run-panel';
import { closeRunsScreen, openRunsScreen, wireRunsDeepLink } from './lib/runs/screen-host';
import { closeWarroomScreen, wireWarroomDeepLink } from './lib/warroom/screen-host';
import { startWarroomSync } from './opscenter/engine/warroom-sync.svelte';
import { closeHuddleAgentScreen, wireHuddleAgentDeepLink } from './lib/huddle-agent/screen-host';
import './lib/plugins-page/plugin-pages';
import { closeHuddleSwarmScreen, wireHuddleSwarmDeepLink } from './lib/huddle-swarm/screen-host';
import { closeWidgetsScreen, openWidgetsScreen, wireWidgetsDeepLink } from './lib/widgets-page/screen-host';
import { mountLaunchChoice, openLaunchPicker } from './lib/launch-picker/open';
import { mountRestoreNotify } from './lib/restore-offer/open';
import { installSettingsShortcut } from './lib/settings-page/settings-shortcut';
import { installAppChords } from './lib/app-keys/install.svelte';
import { closeSettingsScreen, openSettingsScreen, openSettingsSection, wireSettingsDeepLink } from './lib/settings-page/screen-host';
import { closeDashboardsScreen, wireDashboardsDeepLink } from './lib/dashboards/screen-host';
import { closeModsScreen, wireModsDeepLink } from './lib/mods/screen-host';
import { closeEliteScreen, wireEliteDeepLink } from './lib/elite/elite-host';
import { closeHostsScreen, openHostsScreen, wireHostsDeepLink } from './lib/pack-page/screen-host';
import { closeAutomationsScreen, openAutomationsScreen, wireAutomationsDeepLink } from './lib/automations/screen-host';
import { openScheduleThis } from './lib/automations/schedule-prefill';
import { closeAccountScreen, openAccountScreen, wireAccountDeepLink } from './lib/carnivore-account/account-host';
import {
    closeSessionsScreen,
    openSessionsScreen,
    wireSessionsDeepLinks,
} from './lib/sessions-page/screen-host';
import { blueprintsLegacyBridge } from './lib/blueprints/legacy-bridge';
import { autoSleepBridge, startAutoSleep } from './lib/auto-sleep/host';
import { startSessionDiedFrames } from './lib/session-died/session-died-toast';
import { startCrosstalkCards } from './lib/crosstalk/terminal-cards/start';
import { iconSvgString } from './opscenter/ui/icon-svg';
import { themeFavorites } from './lib/themes-page/favorites.svelte';
import { browserCreateHost, type CreateHost } from './lib/launchpad/create-host';
import { browserModals } from './lib/launchpad/modals';
import { createConsoleFlow, createProjectFlow } from './lib/launchpad/create-flow';
import { openNewAgentWizard, type OpenNewAgentWizardOptions } from './lib/new-agent-wizard/open';
import { projectToWizardProject } from './lib/new-agent-wizard/model';
import { isRemoteRoot } from './lib/launchpad/open-project-payload';
import { prefillFor, sourceOfProject } from './lib/launch-picker/prefill';
import {
    archiveProjectFlow,
    editProjectFlow,
    unarchiveProjectFlow,
} from './lib/launchpad/project-actions';
import type { ProjectRow } from './lib/sessions/types';
import {
    archiveSessionRecord,
    browserHost as recentBrowserHost,
    forkSession,
    restartRecentSession,
} from './lib/launchpad/recent-actions';
import type { RestartOptions } from './lib/launchpad/recent';
import { sessionStore } from './lib/sessions/store.svelte';
import { workStampFor } from './lib/sessions/attribution';
import {
    derivedDisplayName,
    sessionDisplayLabel,
    type NameableRow,
} from './lib/sessions/session-label';
import type { RunningSessionRow } from './lib/sessions/types';
import { uiPrefs } from './lib/ui/prefs.svelte';
import './lib/plugins/builtin';
import './opscenter/layouts/publish';
import { sessionCardMenuItems, runSessionCardAction } from './lib/plugins/session-card-actions';
import { t, setLocale, currentLocale, i18n } from './lib/i18n/index.svelte';
import { summaryLabel } from './lib/session-summary-label';
import { mountHomeScreen, launchpadScreen, unmountHomeScreen } from './lib/launchpad/home-screen-host';
import { openSubagentList } from './lib/subagents/popup';
import { openAttachmentLightbox } from './lib/attachment-lightbox/open';
import { openTimerList } from './lib/timers/popup';
import { pauseAll as pauseHomePolls, restartAll as resumeHomePolls } from './opscenter/api';
import { publishLaunchpadShim } from './lib/launchpad/shim';
import { browserNavHost } from './lib/launchpad/nav-host';
import { openRunning, type OpenRunningOptions } from './lib/launchpad/open-running';
import {
    attachRunningSession as attachRunningSessionFlow,
    connectToExistingSession as connectToExistingSessionFlow,
    detachAndCreateNew as detachAndCreateNewFlow,
    detachAndOpenProject as detachAndOpenProjectFlow,
    explainRefusedProject,
    isResolvingDeepLink,
    openProjectByName as openProjectByNameFlow,
    returnToActiveSession as returnToActiveSessionFlow,
    selectProject as selectProjectFlow,
} from './lib/launchpad/navigation';
import { showError as showHomeError, updateStatus } from './lib/launchpad/status-report';
import {
    mountTerminalSearch,
    openTerminalSearch,
    terminalSearchIsOpen,
    toggleTerminalSearch,
    unmountTerminalSearch,
} from './lib/terminal-search/mount-search';
import { mountSpectateIfNeeded } from './spectate/mount';
import { mountDrawerTabs } from './lib/drawer-tabs/mount-drawer-tabs';
import { initMenuPageShell } from './lib/menu-page/menu-page-shell.svelte';
import './lib/launchpad/home-escape';
import './lib/launchpad/home-in-main.css';
import { initHomeInMain } from './lib/launchpad/home-in-main';
import { initHomeBootRestore } from './lib/launchpad/home-boot-restore';
import { pageOfHash } from './lib/menu-page/menu-page-hash';
import MenuPageBar from './lib/menu-page/MenuPageBar.svelte';
import { mountLayoutEditor } from './opscenter/layout-editor/mount';
import { layoutEditorBridge } from './opscenter/layout-editor/editor.svelte';
import { mountFileDrawerGit, mountFileDrawerHeader, showFilesCell } from './lib/file-drawer/file-drawer';
import { openFromDrawer } from './lib/open-files/open-bridge';
import { provideLinks as provideTerminalPathLinks } from './lib/terminal-paths/links';
import { guardUnload } from './lib/open-files/buffers.svelte';
import { watchOrphans } from './lib/open-files/orphans.svelte';
import { mountIconPicker, unmountIconPicker } from './lib/icon-picker/icon-picker-host';
import { installSharedTooltip } from './lib/tooltip/tooltip';
import VersionBanner from './lib/version-watch/VersionBanner.svelte';
import RelayApprovalPopup from './lib/pack-machines/RelayApprovalPopup.svelte';
import RelayConsentPopup from './lib/pack-machines/RelayConsentPopup.svelte';
import PackOpToast from './lib/pack-op-toast/PackOpToast.svelte';
import ToastStack from './lib/toast-stack/ToastStack.svelte';
import { attachmentPreviewDataUrl } from './lib/toast-stack/attachment-preview';
import { terminalAttachmentsBridge } from './lib/terminal-attachments/store.svelte';
import OverlayRoot from './lib/cplug-ui/OverlayRoot.svelte';
import { startVersionWatch } from './lib/version-watch/version-watch.svelte';
import { startPerfOverlay } from './lib/perf-overlay/boot';
import { rightDrawerApi } from './lib/right-drawer/api';
import { followBrowserSelect } from './lib/browser/select-push.svelte';
import { startActivityReport, startGoneReport } from './lib/ui-show/activity';
import { followUiShow } from './lib/ui-show/show-push.svelte';
import { followActiveTerminal } from './lib/right-drawer/files-follow.svelte';
import { claimSizeMaster, releaseSizeMaster, sizeMasters, thisTabId } from './opscenter/api/size-master.svelte';
import { installSignInModal } from './lib/carnivore-account/open-signin';
import { installWelcome } from './lib/carnivore-account/open-welcome';
import { installRefusalHandler } from './lib/carnivore-account/refusal';
import { masterAll, setMasterAll, startMasterAll } from './opscenter/api/master-all.svelte';
import {
    mountSessionNotes,
    toggleSessionNotes,
} from './lib/notes-header/mount-notes';
import { mountAppAlerts } from './lib/app-alerts/mount-alerts.svelte';
import { startApprovals } from './lib/approvals/approvals.svelte';
import { openApprovalFor, wireAskOpeners } from './lib/approvals/mount-approvals.svelte';
import { installPluginApprovalDoors } from './lib/plugins-page/approval-flow-doors';
import { startMenuCommands } from './lib/desktop-menu/browser-actions';
import { runCplugCardAction, startCplugs } from './plugins/host/readers';
import {
    clearTerminalStartupNotice,
    showTerminalStartupNotice,
} from './lib/terminal-notice/mount-notice';
import {
    clearTerminalSizeNotice,
    showTerminalSizeNotice,
} from './lib/terminal-notice/mount-size-notice';
import { mountTerminalFoot } from './lib/terminal-foot-bar/mount-terminal-foot';
import { closeTerminalEmpty, openTerminalEmpty } from './lib/terminal-empty/mount-empty';
import { mountSlashFavorites, setSlashFavorites } from './lib/slash-favorites/mount-slash-favorites';
import {
    closeTerminalComponents,
    mountTerminalGrid,
    openTerminalComponents,
    terminalComponentsOpen,
    unmountTerminalGrid,
} from './opscenter/terminal-surface-host';
import { mountTerminalPhoneTabs, unmountTerminalPhoneTabs } from './opscenter/phone-tabs-host';
import { hideSoloPanel, showSoloPanel } from './lib/solo/solo-host';
import { startArrangementSync } from './opscenter/engine/arrangement-sync.svelte';
import { startHomeSync } from './opscenter/engine/home-sync.svelte';
import { runLayoutMigration } from './opscenter/layouts/migrate';
import { beginDrawerTabDrag } from './opscenter/engine/tab-drag';
import { startContextLinks } from './lib/deepsearch/context-link.svelte';
import { startApprovalLinks } from './lib/approval-link/approval-link.svelte';
import { startChatLinks } from './lib/chat-link/chat-link.svelte';
import { bootPluginCells } from './plugins/host/cell-boot';

bootPluginCells();

installSharedTooltip();
mountPanel('toast-container', ToastStack, {});

const VERSION_BANNER_CONTAINER = 'version-banner-container';

const recentHost = recentBrowserHost(() =>
    sessionStore.refreshRecent(
        (includeArchived) => recentHost.fetchRecent(includeArchived),
        uiPrefs.archivedSessionsVisible,
        t,
    ),
);



function mountVersionBanner(): void {
    startVersionWatch();
    mountPanel(VERSION_BANNER_CONTAINER, VersionBanner, {});
}



function displayNameForLegacy(tmuxName: string | null): string {
    return derivedDisplayName(tmuxName);
}

function sessionDisplayLabelForLegacy(row: NameableRow | null): string {
    return sessionDisplayLabel(row);
}

function archivedProjectsVisible(): boolean {
    return uiPrefs.archivedProjectsVisible;
}

function archiveSessionRecordForLegacy(sessionUuid: string | null): Promise<void> {
    return archiveSessionRecord(sessionUuid, recentHost, t);
}

function forkSessionForLegacy(tmuxName: string | null): Promise<void> {
    return forkSession(tmuxName, recentHost, t);
}

function restartRecentSessionForLegacy(
    opts: Partial<RestartOptions> | null,
): Promise<void> {
    return restartRecentSession(opts, recentHost, t);
}

function loadProjectsForLegacy(
    includeArchived: boolean,
): Promise<{ ok: boolean; error: string | null }> {
    return sessionStore.loadProjects(!!includeArchived, t);
}

function loadRunningSessionsForLegacy(): Promise<void> {
    return sessionStore.loadRunningSessions(t);
}

function loadSessionAttributionForLegacy(): Promise<void> {
    return sessionStore.loadSessionAttribution(t);
}

function workStampForLegacy(row: RunningSessionRow | null): string | null {
    return workStampFor(row, sessionStore.workStampByName);
}

function startSessionPolling(tick: () => Promise<unknown> | unknown): void {
    sessionStore.startPolling({ tick });
}

function stopSessionPolling(): void {
    sessionStore.stopPolling();
}

function renderProbe(status?: string | null, signals?: StatusSignals | null): string {
    const s: StatusSignals = signals || {};
    const host = document.createElement('div');
    const component = mount(StatusLed, {
        target: host,
        props: {
            status: status ?? null,
            unread: !!s.unread,
            startupGate: s.startup_gate ?? null,
            statusSource: s.status_source ?? null,
            activityHint: s.activity_hint ?? null,
            size: s.size ?? null,
        },
    });
    const html = host.innerHTML;
    unmount(component, { outro: false });
    return html;
}



function createHost(): CreateHost {
    return browserCreateHost();
}

async function startNewClaudeProjectForLegacy(): Promise<void> {
    await openNewAgentWizard(createHost(), { entryContext: 'project_start' }, t);
}

async function startSessionInExistingProjectForLegacy(): Promise<void> {
    await openNewAgentWizard(createHost(), { entryContext: 'existing_project_pick' }, t);
}

async function createNewSessionForLegacy(
    agentType: string | null = null,
    wizardOpts?: OpenNewAgentWizardOptions,
): Promise<void> {
    if (!agentType) {
        await openNewAgentWizard(createHost(), wizardOpts, t);
        return;
    }
    await createProjectFlow(createHost(), browserModals(), t, agentType);
}

async function createConsoleSessionForLegacy(
    options: { workingDir?: string | null } | null = null,
): Promise<void> {
    await createConsoleFlow(createHost(), t, options?.workingDir || '~');
}

async function cloneFromGithubForLegacy(): Promise<void> {
    await openNewAgentWizard(createHost(), { entryContext: 'clone_project' }, t);
}

async function openProjectFromFolderForLegacy(): Promise<void> {
    await openNewAgentWizard(createHost(), { entryContext: 'open_folder' }, t);
}

async function selectProjectForLegacy(
    project: ProjectRow,
    choice?: Record<string, unknown> | null,
    host = navHost(),
): Promise<void> {
    if (choice !== undefined || isResolvingDeepLink() || isRemoteRoot(project?.path)) {
        await selectProjectFlow(project, host, t, choice);
        return;
    }
    const initialProject = projectToWizardProject(project as unknown as Record<string, unknown>);
    const taken = host
        .runningSessions()
        .flatMap((r) => [r.name, r.label ?? ''])
        .filter(Boolean);
    const prefill = prefillFor(sourceOfProject(project), taken);
    const session = await openNewAgentWizard(
        createHost(),
        {
            entryContext: 'project_launch',
            initialProject,
            initialAgentName: prefill?.name || '',
        },
        t,
    );
    if (prefill?.pinned && typeof session?.tmux_session === 'string' && session.tmux_session) {
        host.pinSession?.(session.tmux_session);
    }
}

async function archiveProjectForLegacy(projectName: string): Promise<void> {
    await archiveProjectFlow(createHost(), t, projectName);
}

async function unarchiveProjectForLegacy(projectName: string): Promise<void> {
    await unarchiveProjectFlow(createHost(), t, projectName);
}

async function editProjectForLegacy(project: ProjectRow): Promise<void> {
    await editProjectFlow(createHost(), browserModals(), t, project);
}

const confirmForLegacy = confirmPositional;



function navHost() {
    return browserNavHost();
}

/* the home screen */
async function openRunningSession(sessionId: string, tmuxName: string, options: OpenRunningOptions): Promise<void> {
    await openRunning(sessionId, tmuxName, {
        rows: () => sessionStore.runningSessions,
        load: () => sessionStore.loadRunningSessions(t),
        rejoin: (id, nav) => returnToActiveSessionFlow(id, browserNavHost(), t, nav),
        attach: (name, nav) => attachRunningSessionFlow(name, browserNavHost(), t, nav),
    }, options);
}

function initHomeScreen(): void {
    mountHomeScreen();
}

/* the home screen */
async function loadHomeScreen(): Promise<void> {
    const running = sessionStore.loadRunningSessions(t);
    const result = await sessionStore.loadProjects(uiPrefs.archivedProjectsVisible, t);
    if (!result.ok && result.error) showHomeError(result.error, t);
    void running;
}

const CloudeWeb = {
    openForkPicker,
    offloadPrompt: offloadPromptForLegacy,
    ledHtml: ledHtmlForStatus,
    led,
    labelFor,
    labelWithSource,
    normalizeStatus,
    StatusLed,
    renderProbe,
    mountPanel,
    openSubagentList,
    openAttachmentLightbox,
    attachmentPreviewDataUrl,
    terminalAttachments: terminalAttachmentsBridge,
    openTimerList,
    closeCatalogScreen,
    closeWarezScreen,
    closeEliteScreen,
    openCatalogScreen,
    closeLedgerScreen,
    openLedgerScreen,
    openThemesScreen,
    closeThemesScreen,
    closeBrowserScreen,
    browsers: browserBridge,
    layouts: layoutsBridge,
    addToMenu: addToMenuBridge,
    rowMenu: rowMenuBridge,
    openMenu: { claim: claimOpenMenu },
    placeMenu,
    sendTo: sendToBridge,
    moveToFolder: moveToFolderBridge,
    sidebarShell,
    showPath,
    openBlueprintsScreen,
    closeBlueprintsScreen,
    openBlueprintPicker,
    askLeaderConfirm,
    askLastSessionLead,
    openPluginsScreen,
    closePluginsScreen,
    openPluginStudioScreen: openPluginStudio,
    closePluginStudioScreen: closePluginStudio,
    closeSkillsManagerScreen,
    openWidgetsScreen,
    closeWidgetsScreen,
    openLaunchPicker,
    mountLaunchChoice,
    mountRestoreNotify,
    openWrappersScreen: () => openSettingsSection('launch_profiles'),
    openFeaturesScreen: () => openSettingsSection('features'),
    closeWrappersScreen: closeSettingsScreen,
    openHostsScreen,
    closeHostsScreen,
    openSettingsScreen,
    closeSettingsScreen,
    openAccountScreen,
    closeAccountScreen,
    openSessionsScreen,
    closeSessionsScreen,
    openDocsScreen,
    closeDocsScreen,
    closeChangelogScreen,
    openLogsScreen,
    closeLogsScreen,
    openRunsScreen,
    closeRunsScreen,
    openRunTerminal,
    closeWarroomScreen,
    closeHuddleAgentScreen,
    closeHuddleSwarmScreen,
    closeDashboardsScreen,
    openAutomationsScreen,
    closeAutomationsScreen,
    scheduleThis: openScheduleThis,
    closeModsScreen,
    namesMenuPage: (hash: string | null | undefined): boolean => pageOfHash(hash) !== null,
    blueprints: blueprintsLegacyBridge,
    autoSleep: autoSleepBridge,
    mountHelpReleases,
    unmountHelpReleases,
    mountHelpFeatures,
    unmountHelpFeatures,
    launchpad: {
        displayNameFor: displayNameForLegacy,
        sessionDisplayLabel: sessionDisplayLabelForLegacy,
        archivedProjectsVisible,
        sessions: sessionStore,
        loadProjects: loadProjectsForLegacy,
        loadRunningSessions: loadRunningSessionsForLegacy,
        loadSessionAttribution: loadSessionAttributionForLegacy,
        startSessionPolling,
        stopSessionPolling,
        workStampFor: workStampForLegacy,
        archiveSessionRecord: archiveSessionRecordForLegacy,
        forkSession: forkSessionForLegacy,
        restartRecentSession: restartRecentSessionForLegacy,
        startNewClaudeProject: startNewClaudeProjectForLegacy,
        startSessionInExistingProject: startSessionInExistingProjectForLegacy,
        createNewSession: createNewSessionForLegacy,
        createConsoleSession: createConsoleSessionForLegacy,
        cloneFromGithub: cloneFromGithubForLegacy,
        openProjectFromFolder: openProjectFromFolderForLegacy,
        archiveProject: archiveProjectForLegacy,
        unarchiveProject: unarchiveProjectForLegacy,
        editProject: editProjectForLegacy,
        confirm: confirmForLegacy,
        mountHomeScreen: initHomeScreen,
        unmountHomeScreen,
        openRunningSession,
        loadHomeScreen,
        openProjectByName: (name: string) => openProjectByNameFlow(name, navHost(), t),
        selectProject: (project: ProjectRow, choice?: Record<string, unknown> | null) =>
            selectProjectForLegacy(project, choice, navHost()),
        detachAndOpenProject: (project: ProjectRow) =>
            detachAndOpenProjectFlow(project, navHost(), t),
        detachAndCreateNew: (agentType: string | null) =>
            detachAndCreateNewFlow(agentType, navHost(), t, createNewSessionForLegacy),
        connectToExistingSession: () => connectToExistingSessionFlow(navHost(), t),
        explainRefusedProject,
        isResolvingDeepLink,
        updateStatus,
        showError: (message: string) => showHomeError(message, t),
        terminalDims: () => navHost().terminalDims(),
    },
    /* the home screen */
    sessionCardMenuItems,
    runSessionCardAction,
    runCplugCardAction,
    i18n: { t, setLocale, currentLocale, instance: i18n },
    sessionSummaryLabel: summaryLabel,
    mountTerminalSearch,
    unmountTerminalSearch,

    toggleSessionNotes,

    iconSvg: iconSvgString,
    openTerminalSearch,
    toggleTerminalSearch,
    terminalSearchIsOpen,
    showTerminalStartupNotice,
    clearTerminalStartupNotice,
    showTerminalSizeNotice,
    clearTerminalSizeNotice,
    tabDrag: { begin: beginDrawerTabDrag },
    layoutEditor: layoutEditorBridge,
    openTerminalEmpty,
    closeTerminalEmpty,
    mountSlashFavorites,
    setSlashFavorites,
    resumeHomePolls,
    pauseHomePolls,
    mountTerminalGrid,
    unmountTerminalGrid,
    mountTerminalPhoneTabs,
    unmountTerminalPhoneTabs,
    showSoloPanel,
    hideSoloPanel,
    openTerminalComponents,
    closeTerminalComponents,
    terminalComponentsOpen,
    fileDrawer: { mountHeader: mountFileDrawerHeader, mountGit: mountFileDrawerGit, showCell: showFilesCell, openFile: openFromDrawer },
    terminalPaths: { provideLinks: provideTerminalPathLinks },
    iconPicker: { mount: mountIconPicker, unmount: unmountIconPicker },
    rightDrawer: rightDrawerApi,
    sizeMasterHolder: (sessionId: string): string | null => sizeMasters[sessionId] ?? null,
    sizeMasterClientId: thisTabId,
    claimSizeMaster,
    releaseSizeMaster,
    masterAllEnabled: (): boolean => masterAll.enabled,
    setMasterAll,
    openApprovalFor,
} as const;

declare global {
    interface Window {
        CloudeWeb: typeof CloudeWeb;
    }
}

// silently.
if (window.CloudeWeb) {
    throw new Error('window.CloudeWeb is already defined - two bundles are loaded');
}
window.CloudeWeb = CloudeWeb;
installRowMenuOpener();
installStuckMarkClicks();

bootListingPush();
bootResourcePush();
// the Task Manager
startOutbox();
if (bootNativeShell()) {
    void deliverStatusKey();
    void ensureNativeAlertsRegistered();
}
bootPhoneMic();
bootPackKnock();
installNotifyScreen();
installNotifySound();
installDesktopClick();
startWatchedSession();
startPresenceBeacon();
mountDrawerHeader();
publishTerminalProvider();
bootDrawer();

publishLaunchpadShim({
    launchpadScreen,
    init: initHomeScreen,
    loadProjects: loadHomeScreen,
    loadRunningSessions: () => sessionStore.loadRunningSessions(t),
    openProjectByName: (name: string) => openProjectByNameFlow(name, browserNavHost(), t),
    showError: (message: string) => showHomeError(message, t),
    selectProject: (project: ProjectRow, choice?: Record<string, unknown> | null) =>
        selectProjectForLegacy(project, choice, browserNavHost()),
});

mountTerminalSearch();

mountSessionNotes();
mountAppAlerts();
startApprovals();
installPluginApprovalDoors();
wireAskOpeners();
wireNotifyMediaOpeners();
startMenuCommands();
startCplugs();
mountTerminalFoot();
followActiveTerminal();
startMasterAll();
installSignInModal();
installWelcome();
installRefusalHandler();

mountDrawerTabs();
bootStep('installScreenFlags', installScreenFlags);
bootStep('installResizeLineHover', () => { installResizeLineHover(); });
bootStep('initMenuPageShell', initMenuPageShell);
bootStep('initHomeInMain', initHomeInMain);
bootStep('initHomeBootRestore', () => {
    const stopHomeBootRestore = initHomeBootRestore();
    window.addEventListener('pagehide', stopHomeBootRestore, { once: true });
});
ensurePanel('menu-page-bar', MenuPageBar, {});
bootStep('mountLayoutEditor', mountLayoutEditor);

// event that starts
bootStep('wireCatalogDeepLink', wireCatalogDeepLink);
bootStep('wireLedgerDeepLink', wireLedgerDeepLink);
bootStep('wireThemesDeepLink', wireThemesDeepLink);
bootStep('wireBrowserDeepLink', wireBrowserDeepLink);
bootStep('guardUnload', guardUnload);
bootStep('watchOrphans', watchOrphans);
bootStep('wireBlueprintsDeepLink', wireBlueprintsDeepLink);
bootStep('wirePluginsDeepLink', wirePluginsDeepLink);
bootStep('wireWidgetsDeepLink', wireWidgetsDeepLink);
bootStep('wireSettingsDeepLink', wireSettingsDeepLink);
bootStep('installSettingsShortcut', installSettingsShortcut);
bootStep('installAppChords', installAppChords);
bootStep('wireAccountDeepLink', wireAccountDeepLink);
bootStep('wireSessionsDeepLinks', wireSessionsDeepLinks);
bootStep('wireInfoPageDeepLinks', wireInfoPageDeepLinks);
bootStep('wireLogsDeepLink', wireLogsDeepLink);
bootStep('wireRunsDeepLink', wireRunsDeepLink);
bootStep('wireWarroomDeepLink', wireWarroomDeepLink);
bootStep('wireHuddleAgentDeepLink', wireHuddleAgentDeepLink);
bootStep('wireHuddleSwarmDeepLink', wireHuddleSwarmDeepLink);
bootStep('wireDashboardsDeepLink', wireDashboardsDeepLink);
bootStep('wireAutomationsDeepLink', wireAutomationsDeepLink);
bootStep('wireModsDeepLink', wireModsDeepLink);
bootStep('wireEliteDeepLink', wireEliteDeepLink);
bootStep('wireHostsDeepLink', wireHostsDeepLink);
bootStep('themeFavorites.start', () => themeFavorites.start());
bootStep('startArrangementSync', startArrangementSync);
bootStep('startHomeSync', startHomeSync);
bootStep('startWarroomSync', startWarroomSync);
bootStep('runLayoutMigration', runLayoutMigration);
bootStep('startContextLinks', startContextLinks);
bootStep('startApprovalLinks', startApprovalLinks);
bootStep('startChatLinks', startChatLinks);
bootStep('startAutoSleep', startAutoSleep);
bootStep('startSessionDiedFrames', startSessionDiedFrames);
bootStep('startCrosstalkCards', startCrosstalkCards);
bootStep('followBrowserSelect', followBrowserSelect);
bootStep('followUiShow', followUiShow);
bootStep('startActivityReport', startActivityReport);
bootStep('startGoneReport', startGoneReport);

mountSpectateIfNeeded();

mountVersionBanner();
mountPanel('relay-consent-container', RelayConsentPopup, {});
mountPanel('relay-approval-container', RelayApprovalPopup, {});
mountPanel('pack-op-toast-container', PackOpToast, {});
mountPanel('cplug-overlay-container', OverlayRoot, {});

// nothing at all
void startPerfOverlay();
