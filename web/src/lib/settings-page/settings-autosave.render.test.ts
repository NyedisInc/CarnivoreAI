/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import SettingsScreen from './SettingsScreen.svelte';
import { settingsDoc } from './settings-doc.svelte';
import { settingsView } from './settings-view.svelte';
import { autoSleep } from '../auto-sleep/auto-sleep-store.svelte';
import { setLocale } from '../i18n/index.svelte';

setLocale('en');

let handle: Record<string, unknown> | null = null;

const server = {
    workspace: { development_root: '~/dev', default_shell: '/bin/zsh', default_editor: 'code -w', env: { A: '1' } as Record<string, string> },
    server_prefs: { bind_host: '', effective_bind_host: '127.0.0.1' },
    autoSleep: { enabled: true, idle_minutes: 60, min_idle_minutes: 5, max_idle_minutes: 10080, unread_blocks_sleep: false, unread_idle_minutes: 180, leads_sleep: false, keep_awake: [], keep_awake_session_uuids: [], mac_awake: false },
    refuse: null as string | null,
    patches: [] as Array<Record<string, Record<string, unknown>>>,
    puts: [] as Array<Record<string, unknown>>,
};

function answer(url: string, init?: RequestInit): Response {
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, Record<string, unknown>>) : {};
    if (url.includes('/auto-sleep')) {
        if (init?.method === 'PUT') {
            server.puts.push(body as unknown as Record<string, unknown>);
            Object.assign(server.autoSleep, body);
        }
        return new Response(JSON.stringify(server.autoSleep), { status: 200 });
    }
    if (url.includes('/config/settings')) {
        if (init?.method === 'PATCH') {
            if (server.refuse) return new Response(JSON.stringify({ detail: server.refuse }), { status: 400 });
            server.patches.push(body);
            Object.assign(server.workspace, body['workspace'] ?? {});
            Object.assign(server.server_prefs, body['server_prefs'] ?? {});
        }
        return new Response(JSON.stringify({ workspace: server.workspace, server_prefs: server.server_prefs, server: { host: '127.0.0.1' }, notifications: {} }), { status: 200 });
    }
    if (url.includes('/launch-profiles')) return new Response(JSON.stringify({ profiles: [], revision: 0 }), { status: 200 });
    return new Response('{}', { status: 200 });
}

async function settle(): Promise<void> {
    for (let i = 0; i < 8; i += 1) await Promise.resolve();
    await tick();
    flushSync();
}

async function openTab(hash: string): Promise<HTMLElement> {
    window.location.hash = hash;
    const target = document.createElement('div');
    document.body.append(target);
    handle = mount(SettingsScreen, { target, props: { embedded: true } }) as Record<string, unknown>;
    (handle as unknown as { show(): void }).show();
    await settle();
    await settle();
    return target;
}

function type(input: HTMLInputElement, text: string): void {
    input.focus();
    input.value = text;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
}

function press(el: HTMLElement, key: string): KeyboardEvent {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    el.dispatchEvent(event);
    return event;
}

function leave(el: HTMLElement, to: HTMLElement | null = null): void {
    el.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: to }));
}

beforeEach(() => {
    server.workspace = { development_root: '~/dev', default_shell: '/bin/zsh', default_editor: 'code -w', env: { A: '1' } };
    server.server_prefs = { bind_host: '', effective_bind_host: '127.0.0.1' };
    server.autoSleep.idle_minutes = 60;
    server.autoSleep.unread_blocks_sleep = false;
    server.autoSleep.leads_sleep = false;
    server.refuse = null;
    server.patches = [];
    server.puts = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => answer(String(input), init)));
    settingsDoc.discard();
    settingsView.setTab('general', 'paths');
});

afterEach(() => {
    if (handle) unmount(handle);
    handle = null;
    settingsDoc.discard();
    document.body.innerHTML = '';
    window.location.hash = '';
    vi.unstubAllGlobals();
});

const editor = (root: HTMLElement): HTMLInputElement => root.querySelector<HTMLInputElement>('#setting-input-default_editor')!;
const mark = (root: HTMLElement, id: string): string => root.querySelector(`[data-setting-id="${id}"] .st-mark`)?.textContent?.trim() ?? '';

test('typing writes nothing; Enter writes only that key, once; the row says saving then saved', async () => {
    const root = await openTab('#settings/general/paths');
    type(editor(root), 'vim');
    type(editor(root), 'vim -f');
    await settle();
    expect(server.patches).toEqual([]);
    press(editor(root), 'Enter');
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { default_editor: 'vim -f' } }]);
    expect(mark(root, 'default_editor')).toBe('saved');
    leave(editor(root));
    await settle();
    expect(server.patches).toHaveLength(1);
});

test('focus leaving writes; leaving an unchanged field writes nothing', async () => {
    const root = await openTab('#settings/general/paths');
    leave(editor(root));
    await settle();
    expect(server.patches).toEqual([]);
    type(editor(root), 'nano');
    leave(editor(root));
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { default_editor: 'nano' } }]);
});

test('two fields left in a row both land, one request each, in order', async () => {
    const root = await openTab('#settings/general/paths');
    const shell = root.querySelector<HTMLInputElement>('#setting-input-development_root')!;
    type(shell, '~/code');
    leave(shell);
    type(editor(root), 'hx');
    leave(editor(root));
    await settle();
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { development_root: '~/code' } }, { workspace: { default_editor: 'hx' } }]);
});

test('Escape in an edited field restores the stored value, is claimed, and the blur after it writes nothing', async () => {
    const root = await openTab('#settings/general/paths');
    const onDocument = vi.fn();
    document.addEventListener('keydown', onDocument);
    type(editor(root), 'vim');
    const event = press(editor(root), 'Escape');
    await settle();
    document.removeEventListener('keydown', onDocument);
    expect(event.defaultPrevented).toBe(true);
    expect(onDocument).not.toHaveBeenCalled();
    expect(editor(root).value).toBe('code -w');
    leave(editor(root));
    await settle();
    expect(server.patches).toEqual([]);
});

test('Escape in a field nobody edited is left alone', async () => {
    const root = await openTab('#settings/general/paths');
    const event = press(editor(root), 'Escape');
    expect(event.defaultPrevented).toBe(false);
});

test('a refused write keeps the typed text and shows the server reason on the row', async () => {
    const root = await openTab('#settings/general/paths');
    server.refuse = 'not an editor';
    type(editor(root), 'nope');
    leave(editor(root));
    await settle();
    await settle();
    expect(editor(root).value).toBe('nope');
    expect(root.querySelector('[data-setting-id="default_editor"] .sf__error')?.textContent).toContain('not an editor');
    expect(mark(root, 'default_editor')).toBe('not saved');
    press(editor(root), 'Escape');
    await settle();
    expect(editor(root).value).toBe('code -w');
    expect(root.querySelector('[data-setting-id="default_editor"] .sf__error')).toBeNull();
});

test('the server address commits like any field, and an address the server refuses shows its reason', async () => {
    const root = await openTab('#settings/remote/access');
    const bind = root.querySelector<HTMLInputElement>('#setting-input-bind_address')!;
    server.refuse = "'10.9.9.9' is not an address this machine has";
    type(bind, '10.9.9.9');
    press(bind, 'Enter');
    await settle();
    await settle();
    expect(bind.value).toBe('10.9.9.9');
    expect(root.querySelector('[data-setting-id="bind_address"] .sf__error')?.textContent).toContain('not an address this machine has');
    server.refuse = null;
    type(bind, '0.0.0.0');
    press(bind, 'Enter');
    await settle();
    await settle();
    expect(server.patches).toEqual([{ server_prefs: { bind_host: '0.0.0.0' } }]);
});

test('minutes: Enter writes through the auto-sleep route; out of range or empty is never sent and says invalid', async () => {
    settingsView.setTab('sessions', 'auto_sleep');
    const root = await openTab('#settings/sessions/auto_sleep');
    await autoSleep.refresh(true);
    await settle();
    const minutes = root.querySelector<HTMLInputElement>('#setting-input-auto_sleep_minutes')!;
    type(minutes, '2');
    press(minutes, 'Enter');
    await settle();
    expect(server.puts).toEqual([]);
    expect(mark(root, 'auto_sleep_minutes')).toBe('invalid');
    type(minutes, '');
    leave(minutes);
    await settle();
    expect(server.puts).toEqual([]);
    type(minutes, '90');
    press(minutes, 'Enter');
    await settle();
    await settle();
    expect(server.puts).toEqual([{ enabled: true, idle_minutes: 90 }]);
});

test('an environment row commits when focus leaves the ROW, never between NAME and value', async () => {
    const root = await openTab('#settings/terminal/startup');
    const rows = (): HTMLElement[] => [...root.querySelectorAll<HTMLElement>('[data-env-row]')];
    const [name, value] = [...rows()[0]!.querySelectorAll<HTMLInputElement>('input')];
    type(name!, 'A');
    type(value!, '9');
    leave(name!, value!);
    await settle();
    expect(server.patches).toEqual([]);
    leave(value!, null);
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { env: { A: '9' } } }]);
});

test('env: Enter commits, add makes a blank row and sends nothing, and a blank-NAME row survives another setting committing', async () => {
    const root = await openTab('#settings/terminal/startup');
    const addButton = [...root.querySelectorAll<HTMLButtonElement>('.st-env button')].find((b) => b.textContent?.trim() === 'add variable' || b.textContent?.trim() === 'add')!;
    addButton.click();
    await settle();
    expect(root.querySelectorAll('[data-env-row]')).toHaveLength(2);
    expect(server.patches).toEqual([]);
    const second = [...root.querySelectorAll<HTMLElement>('[data-env-row]')][1]!;
    const [, secondValue] = [...second.querySelectorAll<HTMLInputElement>('input')];
    type(secondValue!, 'orphan');
    leave(secondValue!, null);
    await settle();
    expect(server.patches).toEqual([]);
    expect(root.querySelectorAll('[data-env-row]')).toHaveLength(2);
    settingsView.setTab('terminal', 'startup');
    const shell = root.querySelector<HTMLInputElement>('#setting-input-default_shell')!;
    type(shell, '/bin/fish');
    press(shell, 'Enter');
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { default_shell: '/bin/fish' } }]);
    const rows = [...root.querySelectorAll<HTMLElement>('[data-env-row]')];
    expect(rows).toHaveLength(2);
    expect(rows[1]!.querySelectorAll<HTMLInputElement>('input')[1]!.value).toBe('orphan');
});

test('env: remove writes the shorter map at once', async () => {
    const root = await openTab('#settings/terminal/startup');
    const row = root.querySelector<HTMLElement>('[data-env-row]')!;
    row.querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    await settle();
    expect(server.patches).toEqual([{ workspace: { env: {} } }]);
});

test('leaving the tab with a focused, edited valid field loses nothing', async () => {
    const root = await openTab('#settings/general/paths');
    type(editor(root), 'emacs');
    root.querySelector<HTMLButtonElement>('.oc-ptab[data-tab="time"]')!.click();
    await settle();
    await settle();
    expect(root.querySelector('#setting-input-default_editor')).toBeNull();
    expect(server.patches).toEqual([{ workspace: { default_editor: 'emacs' } }]);
});

test('closing the page with a focused, edited valid field loses nothing', async () => {
    const root = await openTab('#settings/general/paths');
    type(editor(root), 'micro');
    unmount(handle!);
    handle = null;
    await settle();
    await settle();
    expect(root.querySelector('#setting-input-default_editor')).toBeNull();
    expect(server.patches).toEqual([{ workspace: { default_editor: 'micro' } }]);
});

test('probe: whether jsdom fires blur when a focused element is removed (the reason teardown commits explicitly)', () => {
    const input = document.createElement('input');
    document.body.append(input);
    input.focus();
    const fired = vi.fn();
    input.addEventListener('focusout', fired);
    input.addEventListener('blur', fired);
    input.remove();
    expect(fired).not.toHaveBeenCalled();
});

const unreadSwitch = (root: HTMLElement): HTMLButtonElement =>
    root.querySelector<HTMLButtonElement>('[data-setting-id="auto_sleep_unread_blocks"] button[role="switch"]')!;

test('"also sleep unread sessions" reads like the main switch: on = sleeps, stored inverted as unread_blocks_sleep (#3532)', async () => {
    server.autoSleep.unread_blocks_sleep = false;
    settingsView.setTab('sessions', 'auto_sleep');
    const root = await openTab('#settings/sessions/auto_sleep');
    expect(unreadSwitch(root).getAttribute('aria-checked')).toBe('true');
    unreadSwitch(root).click();
    await settle();
    await settle();
    expect(server.puts).toEqual([{ unread_blocks_sleep: true }]);
    expect(unreadSwitch(root).getAttribute('aria-checked')).toBe('false');
    for (let i = 0; i < 6; i += 1) await settle();

    unreadSwitch(root).click();
    await settle();
    await settle();
    expect(server.puts).toEqual([{ unread_blocks_sleep: true }, { unread_blocks_sleep: false }]);
    expect(unreadSwitch(root).getAttribute('aria-checked')).toBe('true');
});

const leadsSwitch = (root: HTMLElement): HTMLButtonElement =>
    root.querySelector<HTMLButtonElement>('[data-setting-id="auto_sleep_leads"] button[role="switch"]')!;

test('"also sleep project leads" is off by default and stores leads_sleep straight (on = leads sleep)', async () => {
    settingsView.setTab('sessions', 'auto_sleep');
    const root = await openTab('#settings/sessions/auto_sleep');
    expect(leadsSwitch(root).getAttribute('aria-checked')).toBe('false');
    leadsSwitch(root).click();
    await settle();
    await settle();
    expect(server.puts).toEqual([{ leads_sleep: true }]);
    expect(leadsSwitch(root).getAttribute('aria-checked')).toBe('true');
    for (let i = 0; i < 6; i += 1) await settle();
    leadsSwitch(root).click();
    await settle();
    await settle();
    expect(server.puts).toEqual([{ leads_sleep: true }, { leads_sleep: false }]);
    expect(leadsSwitch(root).getAttribute('aria-checked')).toBe('false');
});
