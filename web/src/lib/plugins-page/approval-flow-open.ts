import type { AgentActionAnswer } from '../approvals/after-approve';
import { t } from '../i18n/index.svelte';
import { openModal } from '../modal';
import PluginApprovalFlow from './PluginApprovalFlow.svelte';
import { sideloadOutcome, type SideloadOutcome } from './sideload-outcome';

let open = false;
const queued: SideloadOutcome[] = [];

async function show(cplugId: string | null, outcome: SideloadOutcome | null): Promise<boolean | null> {
    open = true;
    try {
        return await openModal(PluginApprovalFlow, { t, cplugId, outcome });
    } finally {
        open = false;
        const next = queued.shift();
        if (next) void show(null, next);
    }
}

export function openPluginApproval(cplugId: string): Promise<boolean | null> {
    return open ? Promise.resolve(null) : show(cplugId, null);
}

export function followSideloadApproval(answer: AgentActionAnswer): void {
    const outcome = sideloadOutcome(answer, t);
    if (open) queued.push(outcome);
    else void show(null, outcome);
}

export function queuedSideloads(): number {
    return queued.length;
}
