import { flushSync, mount, tick, unmount } from 'svelte';
import ApprovalCard from '../../approvals/ApprovalCard.svelte';
import type { ApprovalItem } from '../../approvals/approvals-model';
import { setLocale } from '../../i18n/index.svelte';
import { installPluginApprovalDoors } from '../approval-flow-doors';

setLocale('en');
installPluginApprovalDoors();

const apps: ReturnType<typeof mount>[] = [];

/** Let promises and effects run. Output: Promise<void>. */
export async function settle(): Promise<void> {
    for (let i = 0; i < 10; i += 1) {
        await tick();
        await Promise.resolve();
    }
    flushSync();
}

export const flow = (): HTMLElement | null => document.body.querySelector<HTMLElement>('[data-plugin-flow-step]');

export const flowTarget = (): string | null => document.body.querySelector<HTMLElement>('[data-plugin-flow]')?.dataset.pluginFlow ?? null;

export const flowText = (): string => document.body.querySelector<HTMLElement>('[data-plugin-flow]')?.textContent ?? '';

export async function approve(item: ApprovalItem): Promise<void> {
    const target = document.createElement('div');
    document.body.append(target);
    apps.push(mount(ApprovalCard, { target, props: { item, onJump: () => {} } }));
    await settle();
    target.querySelector<HTMLButtonElement>('[data-approval-approve-action]')!.click();
    await settle();
}

export async function tickAndGrant(): Promise<void> {
    for (const box of flow()!.querySelectorAll<HTMLInputElement>('[data-perm-tick]')) box.click();
    await settle();
    flow()!.querySelector<HTMLButtonElement>('[data-cplug-grant]')!.click();
    await settle();
}

export async function teardown(): Promise<void> {
    for (let i = 0; i < 3; i += 1) {
        const close = document.body.querySelector<HTMLButtonElement>('[data-plugin-flow-close]');
        if (!close) break;
        close.click();
        await settle();
    }
    for (const app of apps.splice(0)) unmount(app);
    document.body.innerHTML = '';
}

/* waiting on the owner */
export const waiting = (id: string): ApprovalItem => ({
    id: `plg:${id}`, source: 'waiting', host: 'local', session_id: '', kind: 'plugin_approval', title: id, reason: 'code_changed',
    target: `#plugins/${id}/permissions`,
});

export const sideload = (args: Record<string, string>): ApprovalItem => ({
    id: 'act_1', source: 'agent_action', host: 'local', session_id: 'ses_1', session_name: 'dev', kind: 'mcp', action: 'plugin_sideload_add',
    summary: 'sideload a plugin (unreviewed code)', args,
});
