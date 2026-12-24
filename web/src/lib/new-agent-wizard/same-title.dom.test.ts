// @vitest-environment jsdom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, test, vi } from 'vitest';
import NewAgentWizardModal from './NewAgentWizardModal.svelte';
import type { WizardApi } from './api';
import type { ProfileRow } from '../launch-profiles-page/api';
import { sameTitleTarget } from './same-title';

const resumeSession = vi.fn((_record: unknown) => true);
const runWake = vi.fn(async (_ctx: unknown) => true);
vi.mock('../drawer/row-menu-sleep', () => ({ runWake: (c: unknown) => runWake(c) }));
vi.mock('../../opscenter/api/host', () => ({ resumeSession: (r: unknown) => resumeSession(r) }));

const profile = {
    id: 'claude-default', label: 'Claude', harness: 'claude', command: 'claude', args: [], env: {}, icon: 'logo-claude',
    builtin: true, installed: true, model: { mode: 'default', value: null }, account: { mode: 'active', value: null },
} as unknown as ProfileRow;

const project = {
    id: 0, name: 'carnivore', path: '/Users/demo/dev/carnivore', root: '/Users/demo/dev/carnivore',
    defaultLaunchProfile: null, companyId: null, color: null,
};

const stopped = { session_uuid: 'u-1', title: 'Fleet Docker', tmux_session: 'carnivore_docker', agent_type: 'claude', last_seen: '2026-12-18T19:47:46Z' };

function fakeApi(matches: unknown[]): WizardApi {
    return {
        loadBootstrap: vi.fn(async (apply) => apply({
            projects: [project], activeProjectRoots: new Set<string>(), profiles: [profile],
            computers: [{ key: 'local', label: '', online: true }], accounts: [], defaultDir: '/Users/demo/dev', homeDir: '/Users/demo',
        })),
        browseFolder: vi.fn(), createFolder: vi.fn(),
        probeWorktree: vi.fn(async () => ({ isGit: false, suggestedBranch: '' })),
        createProject: vi.fn(),
        findSameTitle: vi.fn(async () => matches),
        createSession: vi.fn(async () => ({ id: 'ses_new', tmux_session: 'carnivore_new', working_dir: project.path })),
        loadRecentFolders: vi.fn(() => []), rememberRecentFolder: vi.fn(),
    } as unknown as WizardApi;
}

const t = (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key);
const mounted: Array<{ instance: Record<string, unknown>; target: HTMLElement }> = [];

async function launchWith(api: WizardApi, close = vi.fn()): Promise<HTMLElement> {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const instance = mount(NewAgentWizardModal as never, {
        target,
        props: { entryContext: 'project_launch', initialProject: project, initialAgentName: 'Fleet Docker', api, t, close },
    }) as Record<string, unknown>;
    mounted.push({ instance, target });
    await settle();
    [...target.querySelectorAll('button')].find((b) => b.textContent?.includes('newagent.launch_btn'))!.click();
    await settle();
    return target;
}

async function settle(): Promise<void> {
    await new Promise((r) => setTimeout(r, 0));
    flushSync();
}

const press = (root: HTMLElement, key: string) =>
    [...root.querySelectorAll('button')].find((b) => b.textContent?.includes(key))!.click();

afterEach(() => {
    resumeSession.mockClear();
    runWake.mockClear();
    while (mounted.length > 0) {
        const entry = mounted.pop()!;
        unmount(entry.instance);
        entry.target.remove();
    }
});

describe('same-title warning in the new agent wizard (item 2957)', () => {
    test('a stopped same-title session shows one line with both buttons and creates nothing yet', async () => {
        const api = fakeApi([stopped]);
        const root = await launchWith(api);
        expect(api.findSameTitle).toHaveBeenCalledWith('/Users/demo/dev/carnivore', 'Fleet Docker');
        expect(root.querySelector('.naw-same-title')?.textContent).toContain('newagent.same_title.line');
        expect(root.textContent).toContain('newagent.same_title.reopen');
        expect(root.textContent).toContain('newagent.same_title.start_new');
        expect(api.createSession).not.toHaveBeenCalled();
    });

    test('reopen it runs the existing reopen path on that row and leaves the wizard', async () => {
        const close = vi.fn();
        const root = await launchWith(fakeApi([stopped]), close);
        press(root, 'newagent.same_title.reopen');
        expect(resumeSession).toHaveBeenCalledWith(expect.objectContaining({ sessionUuid: 'u-1', title: 'Fleet Docker' }));
        expect(close).toHaveBeenCalledWith(null);
    });

    test('reopen it on an asleep match wakes it through the sidebar wake path, not a restart', async () => {
        const close = vi.fn();
        const root = await launchWith(fakeApi([{ ...stopped, asleep: true }]), close);
        press(root, 'newagent.same_title.reopen');
        expect(runWake).toHaveBeenCalledWith(expect.objectContaining({ sessionUuid: 'u-1', label: 'Fleet Docker' }));
        expect(resumeSession).not.toHaveBeenCalled();
        expect(close).toHaveBeenCalledWith(null);
    });

    test('start new anyway creates the session', async () => {
        const api = fakeApi([stopped]);
        const root = await launchWith(api);
        press(root, 'newagent.same_title.start_new');
        await settle();
        expect(api.createSession).toHaveBeenCalledTimes(1);
        expect(resumeSession).not.toHaveBeenCalled();
    });

    test('no match, or a failed lookup, creates straight away', async () => {
        const none = fakeApi([]);
        await launchWith(none);
        expect(none.createSession).toHaveBeenCalledTimes(1);

        const broken = fakeApi([]);
        broken.findSameTitle = vi.fn(async () => { throw new Error('offline'); });
        vi.spyOn(console, 'warn').mockImplementation(() => {});
        await launchWith(broken);
        expect(broken.createSession).toHaveBeenCalledTimes(1);
    });

    test('only a local session with a title and folder is checked', () => {
        expect(sameTitleTarget('local', '  ', '/x')).toBeNull();
        expect(sameTitleTarget('peer-1', 'a', '/x')).toBeNull();
        expect(sameTitleTarget('', 'a', null)).toBeNull();
        expect(sameTitleTarget('local', ' a ', '/x')).toEqual({ workingDir: '/x', title: 'a' });
    });
});
