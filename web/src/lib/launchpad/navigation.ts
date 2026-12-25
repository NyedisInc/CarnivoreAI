/* the home screen */
import { handleWithoutPrefix } from '../product-identity';
import { HOME_KEYS } from '../../../../client/js/labels/home-screen.js';
import { reasonOf as failureReason } from './failure-reason';
import { findRunningSessionBySlug } from './deep-link';
import { derivedDisplayName } from '../sessions/session-label';
import { filterDeadPanes, mergeLiveSessions } from '../sessions/running';
import { refusedWith } from './refusal-shape';
import { showError, updateStatus, explainRefusedProject } from './status-report';
import { buildOpenProjectPayload, isRemoteRoot } from './open-project-payload';
import { refreshWorktrees } from '../worktree-cleanup/api';
import { autoDelegateApi } from '../pack-transport/auto-delegate-api';
import { newRequestId, refusalReason, sessionPlaceApi, startedLine } from '../session-place/api';
import { prefillFor, sourceOfProject } from '../launch-picker/prefill';
import { beginNav, currentNav, keepNav, withNav, type NavToken } from './nav-generation';
import type { NavHost, SessionLike } from './nav-host';
import type { ProjectRow, RunningSessionRow, SessionListItem } from '../sessions/types';
import type { Translate } from './recent';

export const DEEP_LINK_ATTEMPTS = 5;

export const DEEP_LINK_BACKOFF_MS = 300;

export const LOOKING_AFTER_MS = 500;

export const DETACH_SETTLE_MS = 0;

let resolvingDeepLink = false;

export function isResolvingDeepLink(): boolean {
    return resolvingDeepLink;
}

export async function returnToActiveSession(
    sessionId: string | null,
    host: NavHost,
    t: Translate,
    declared: NavToken = beginNav('session:' + String(sessionId ?? ''), { gesture: true }),
): Promise<void> {
    const nav = declared;
    if (!keepNav(nav, 'launcher rejoin')) return;
    try {
        const { cols, rows } = await host.prepareTerminal(sessionId);
        const info = await host.getSession(sessionId, {
            includeScrollback: true,
            parallelHistory: true,
            scrollbackLines: (globalThis as { CloudeTerminal?: { SCROLLBACK_ROWS?: number } }).CloudeTerminal?.SCROLLBACK_ROWS,
            cols,
            rows,
        });
        if (!keepNav(nav, 'launcher rejoin')) return;
        if (info) host.returnToExistingTerminal(info as SessionLike);
    } catch (error) {
        showError(t(HOME_KEYS.returnFailed, { reason: failureReason(error, t) }), t);
    }
}

export async function attachRunningSession(
    tmuxName: string,
    host: NavHost,
    t: Translate,
    declared: NavToken = beginNav('attach:' + tmuxName, { gesture: true }),
): Promise<void> {
    const nav = declared;
    try {
        const response = await host.adoptSession(tmuxName, true);
        const session = (response.session || response) as SessionLike;
        if (session && !session.label) {
            const known = host.runningSessions().find((row) => row.name === tmuxName);
            if (known && known.label) session.label = known.label;
        }
        const initialScrollbackB64 = response.initial_scrollback_b64 || '';
        const fifoStartOffset =
            typeof response.fifo_start_offset === 'number' ? response.fifo_start_offset : null;

        if (session && session.working_dir) {
            try {
                // the project row
                const rawName = String(session.tmux_session || tmuxName);
                await host.createProject({
                    name: handleWithoutPrefix(rawName),
                    path: session.working_dir,
                    description: '',
                });
            } catch (error) {
                if (!refusedWith(error, { code: 'project_name_taken', phrase: 'already exists' })) {
                    console.error('CloudeWeb: failed to save the adopted project:', error);
                }
            }
            try {
                await host.reloadProjects();
            } catch (error) {
                console.error('CloudeWeb: failed to refresh projects after adopt:', error);
            }
        }

        host.announceSessionCreated(withNav({
            session,
            initialScrollbackB64,
            fifoStartOffset,
            adopted: true,
        }, nav));
    } catch (error) {
        showError(t(HOME_KEYS.attachFailed, { reason: failureReason(error, t) }), t);
    }
}

export async function resolveDeepLink(
    target: string,
    host: NavHost,
): Promise<RunningSessionRow | null> {
    for (let attempt = 0; attempt < DEEP_LINK_ATTEMPTS; attempt += 1) {
        try {
            await host.reloadRunningSessions();
        } catch (error) {
            console.warn('CloudeWeb: session refresh during deep-link resolve failed:', error);
        }
        const match = findRunningSessionBySlug(host.runningSessions(), target);
        if (match) return match;
        if (host.runningListingOk()) return null; // there is nothing
        console.warn(
            'CloudeWeb: session listing unavailable during deep-link resolve ' +
                `(attempt ${attempt + 1}), reason=${host.runningListingReason() || 'unknown'}`,
        );
        await host.wait(DEEP_LINK_BACKOFF_MS);
    }
    return null;
}

function rowNamed(items: SessionListItem[], target: string): RunningSessionRow | null {
    const row = findRunningSessionBySlug(filterDeadPanes(mergeLiveSessions([], items)), target);
    return row && derivedDisplayName(row.name ?? null) === derivedDisplayName(target) ? row : null;
}

/* could not be read */
async function readSavedSession(id: string, target: string, host: NavHost): Promise<SessionLike | null> {
    try {
        const info = await host.getSession(id, { includeScrollback: true, parallelHistory: true });
        return info && rowNamed([info as SessionListItem], target) ? info as SessionLike : null;
    } catch (error) {
        console.warn('CloudeWeb: the saved deep-link session did not open, asking the live list:', error);
        return null;
    }
}

export async function openProjectByName(
    name: string,
    host: NavHost,
    t: Translate,
): Promise<void> {
    resolvingDeepLink = true;
    let deepLinkNav = currentNav();
    try {
        const savedId = rowNamed(await host.savedListing(), name)?.session_id;
        if (!keepNav(deepLinkNav, 'deep-link resolve')) return;
        if (savedId) {
            deepLinkNav = beginNav('session:' + savedId, { gesture: true });
            const made = host.warmTerminal?.();
            const info = await readSavedSession(savedId, name, host);
            await made;
            if (!keepNav(deepLinkNav, 'deep-link resolve')) return;
            if (info) {
                host.returnToExistingTerminal(info);
                return;
            }
        }
        let looking = true;
        void host.wait(LOOKING_AFTER_MS).then(() => {
            if (looking && currentNav() === deepLinkNav) host.sayWaiting?.(t(HOME_KEYS.sessionLooking, { name }));
        });
        const session = await resolveDeepLink(name, host).finally(() => { looking = false; });
        if (!keepNav(deepLinkNav, 'deep-link resolve')) return;
        if (session) {
            if (session.is_active) {
                await returnToActiveSession(session.session_id || null, host, t);
                return;
            }
            console.warn('CloudeWeb: deep-link target is not live, so it is not adopted:', name);
        } else {
            console.warn('CloudeWeb: deep-link target not found among live sessions:', name);
        }
        if (!host.rejectTarget(name)) {
            showError(t(HOME_KEYS.sessionNotFound, { name }), t);
        }
    } finally {
        resolvingDeepLink = false;
    }
}

async function autoPlacementFor(name: string, folder: string): Promise<{ workingDir: string } | null> {
    try {
        const view = await autoDelegateApi.get(name);
        return view.role === 'home' && view.auto_delegate === true ? { workingDir: folder } : null;
    } catch (error) {
        // could not be read
        console.warn('CloudeWeb: the auto-delegate mark could not be read:', error);
        return null;
    }
}

export async function selectProject(
    project: ProjectRow,
    host: NavHost,
    t: Translate,
    providerChoice: Record<string, unknown> | null | undefined = undefined,
): Promise<void> {
    const name = String(project?.name ?? '');
    const nav = beginNav('project:' + name, { gesture: true });
    if (resolvingDeepLink) {
        const error = new Error(t(HOME_KEYS.deepLinkRefusesCreate, { name }));
        console.error('CloudeWeb: BLOCKED create-session during deep-link resolution:', error);
        host.rejectTarget(name);
        throw error;
    }

    try {
        let choice = providerChoice;
        if (choice === undefined) {
            const taken = host.runningSessions().flatMap((r) => [r.name, r.label ?? '']).filter(Boolean);
            const prefill = prefillFor(sourceOfProject(project), taken);
            const local = !isRemoteRoot(project?.path);
            const folder = local && project?.path ? String(project.path) : null;
            choice = await host.chooseProvider((project?.default_launch_profile as string | null | undefined) ?? null, local, prefill, folder, folder ? await autoPlacementFor(name, folder) : null);
            if (!choice) return;
        }
        updateStatus(t(HOME_KEYS.statusOpening, { name }));

        const payload = buildOpenProjectPayload(name, String(project.path), choice ?? null, host.terminalDims());
        const placed = choice?.computer === 'auto' ? await sessionPlaceApi.start({ ...payload, request_id: newRequestId() }) : null;
        const session = placed ? (placed.session as SessionLike) : await host.createSession(payload);
        if (placed) {
            const line = startedLine(placed.placement, t);
            updateStatus(line);
            if (placed.placement.decision === 'remote') showError(line, t);
        }
        if (payload.worktree) void refreshWorktrees();
        if (choice?.pinned === true && session?.tmux_session) host.pinSession?.(session.tmux_session);
        host.announceSessionCreated(withNav({ session, project }, nav));
    } catch (error) {
        console.error('CloudeWeb: failed to open project:', error);
        const refused = refusalReason(error);
        if (refused) {
            showError(t('launch_picker.computer.preview_refused', { reason: refused }), t);
            return;
        }
        if (refusedWith(error, { code: 'session_already_running', phrase: 'already running' })) {
            await detachAndOpenProject(project, host, t);
        } else {
            showError(t(HOME_KEYS.openFailed, { name, reason: failureReason(error, t) }), t);
        }
    }
}

export async function detachAndOpenProject(
    project: ProjectRow,
    host: NavHost,
    t: Translate,
): Promise<void> {
    try {
        updateStatus(t(HOME_KEYS.statusDetaching));
        await host.detachSession();
        await host.wait(DETACH_SETTLE_MS);
    } catch (error) {
        console.error('CloudeWeb: failed to detach session:', error);
        showError(t(HOME_KEYS.detachFailed, { reason: failureReason(error, t) }), t);
        return;
    }
    try {
        await selectProject(project, host, t);
    } catch (error) {
        console.error('CloudeWeb: failed to open the project after detach:', error);
        showError(
            t(HOME_KEYS.openFailed, {
                name: String(project?.name ?? ''),
                reason: failureReason(error, t),
            }),
            t,
        );
    }
}

export async function detachAndCreateNew(
    agentType: string | null,
    host: NavHost,
    t: Translate,
    createNew: (agentType: string | null) => Promise<unknown> | unknown,
): Promise<void> {
    try {
        updateStatus(t(HOME_KEYS.statusDetaching));
        await host.detachSession();
        await host.wait(DETACH_SETTLE_MS);
    } catch (error) {
        console.error('CloudeWeb: failed to detach session:', error);
        showError(t(HOME_KEYS.detachFailed, { reason: failureReason(error, t) }), t);
        return;
    }
    try {
        await createNew(agentType || null);
    } catch (error) {
        console.error('CloudeWeb: failed to create a session after detach:', error);
    }
}

export async function connectToExistingSession(host: NavHost, t: Translate): Promise<void> {
    const nav = beginNav('existing', { gesture: false });
    try {
        updateStatus(t(HOME_KEYS.statusConnecting));
        const data = await host.getSession();
        const session = ((data as { session?: SessionLike }).session || data) as SessionLike;
        host.announceSessionCreated(withNav({ session }, nav));
    } catch (error) {
        console.error('CloudeWeb: failed to get the existing session:', error);
        showError(t(HOME_KEYS.connectFailed, { reason: failureReason(error, t) }), t);
    }
}

export { explainRefusedProject };
