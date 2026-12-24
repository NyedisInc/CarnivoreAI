import { resumeSession } from '../../opscenter/api/host';
import { runWake } from '../drawer/row-menu-sleep';
import type { WizardApi } from './api';

export interface SameTitleMatch {
    session_uuid: string;
    title: string;
    tmux_session?: string | null;
    agent_type?: string | null;
    last_seen?: string | null;
    asleep?: boolean;
}

export interface SameTitleTarget {
    workingDir: string;
    title: string;
}

export function sameTitleTarget(computerKey: string | null | undefined, agentName: string, workingDir: string | null | undefined): SameTitleTarget | null {
    const title = agentName.trim();
    const dir = (workingDir ?? '').trim();
    const isLocal = !computerKey || computerKey === 'local';
    return isLocal && title && dir ? { workingDir: dir, title } : null;
}

export async function findSameTitle(api: WizardApi, target: SameTitleTarget | null): Promise<SameTitleMatch | null> {
    if (!target || !api.findSameTitle) return null;
    try {
        return (await api.findSameTitle(target.workingDir, target.title))[0] ?? null;
    } catch (err) {
        console.warn('CloudeWeb: same-title lookup failed, creating anyway:', err);
        return null;
    }
}

export function reopenSameTitle(match: SameTitleMatch, workingDir: string): boolean {
    if (match.asleep) {
        void runWake({ name: match.tmux_session ?? '', label: match.title, sessionUuid: match.session_uuid, surface: 'new-agent-wizard' });
        return true;
    }
    return resumeSession({
        sessionUuid: match.session_uuid,
        title: match.title,
        workingDir,
        agentType: match.agent_type ?? null,
    });
}
