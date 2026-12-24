/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import GroupRulePanel from './GroupRulePanel.svelte';
import * as GroupStore from './group-store';
import { RULE_FLAGS, type GroupRule } from './group-rule';
import { t } from '../i18n/index.svelte';

let host: HTMLDivElement;
let instance: ReturnType<typeof mount> | null = null;

beforeEach(() => {
    host = document.createElement('div');
    document.body.appendChild(host);
    GroupStore.apply({
        groups: [{ group_uuid: 'g1', name: 'triage', position: 0, members: [], member_session_uuids: [], rule: null }],
    });
    GroupStore.setIdentities([
        { name: 'a-work', session_uuid: 'u1', kind: 'agent', status: 'working' },
        { name: 'a-wait', session_uuid: 'u2', kind: 'agent', status: 'question' },
        { name: 'a-err', session_uuid: 'u3', kind: 'agent', status: 'dead' },
    ]);
});

afterEach(() => {
    if (instance) {
        unmount(instance);
        instance = null;
    }
    host.remove();
    GroupStore.apply({ groups: [] });
    GroupStore.setIdentities([]);
});

describe('GroupRulePanel', () => {
    it('opens and closes the key legend with descriptions for every rule flag', () => {
        const save = vi.fn(async (_rule: GroupRule) => true);
        instance = mount(GroupRulePanel, { target: host, props: { groupUuid: 'g1', save } });
        flushSync();

        expect(host.querySelector('.grp-rule__key')).toBeNull();
        const keyBtn = Array.from(host.querySelectorAll('button')).find((b) => b.textContent?.trim() === t('sidebar.group.rule.key_btn'));
        expect(keyBtn).toBeDefined();
        expect(keyBtn?.getAttribute('aria-expanded')).toBe('false');

        keyBtn!.click();
        flushSync();

        const keyPanel = host.querySelector('.grp-rule__key');
        expect(keyPanel).not.toBeNull();
        expect(keyBtn?.getAttribute('aria-expanded')).toBe('true');
        const rows = keyPanel!.querySelectorAll('.grp-rule__key-row');
        expect(rows.length).toBe(RULE_FLAGS.length);
        for (const flag of RULE_FLAGS) {
            expect(keyPanel!.textContent).toContain(t(`sidebar.group.rule.${flag}`));
            expect(keyPanel!.textContent).toContain(t(`sidebar.group.rule.desc.${flag}`));
        }

        keyBtn!.click();
        flushSync();
        expect(host.querySelector('.grp-rule__key')).toBeNull();
    });

    it('toggles status criteria, shows the active summary + match count, and clears', () => {
        const saved: GroupRule[] = [];
        const save = vi.fn(async (rule: GroupRule) => {
            saved.push({ flags: [...rule.flags], prefix: rule.prefix, suffix: rule.suffix });
            return true;
        });
        instance = mount(GroupRulePanel, { target: host, props: { groupUuid: 'g1', save } });
        flushSync();

        const errorBtn = host.querySelector(`button[aria-label="${t('sidebar.group.rule.error')}"]`) as HTMLButtonElement | null;
        expect(errorBtn).not.toBeNull();
        errorBtn!.click();
        flushSync();

        expect(saved.at(-1)).toEqual({ flags: ['error'], prefix: '', suffix: '' });
        expect(host.querySelector('.grp-rule__active')?.textContent).toContain(t('sidebar.group.rule.error'));
        expect(host.querySelector('.grp-rule__count')?.textContent).toBe(t('sidebar.group.rule.count', { count: 1 }));

        const clearBtn = Array.from(host.querySelectorAll('button')).find((b) => b.textContent?.trim() === t('sidebar.group.rule.clear'));
        expect(clearBtn).toBeDefined();
        clearBtn!.click();
        flushSync();

        expect(saved.at(-1)).toEqual({ flags: [], prefix: '', suffix: '' });
        expect(host.querySelector('.grp-rule__active')).toBeNull();
        expect(host.querySelector('.grp-rule__count')?.textContent).toBe(t('sidebar.group.rule.empty'));
    });
});
