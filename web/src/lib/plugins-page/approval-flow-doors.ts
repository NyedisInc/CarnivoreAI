/* the plugins page */
import { registerAfterApprove } from '../approvals/after-approve';
import { registerWaitingOpener } from '../approvals/waiting';
import { followSideloadApproval, openPluginApproval } from './approval-flow-open';
import { pluginLinkOf } from './plugin-settings-link';
import { SIDELOAD_ACTION } from './sideload-outcome';

export function openPluginReview(target: string): boolean {
    const link = pluginLinkOf(target);
    if (!link?.review) return false;
    void openPluginApproval(link.cplugId);
    return true;
}

let installed = false;

export function installPluginApprovalDoors(): void {
    if (installed) return;
    installed = true;
    registerWaitingOpener(openPluginReview);
    registerAfterApprove(SIDELOAD_ACTION, (_item, answer) => followSideloadApproval(answer));
}
