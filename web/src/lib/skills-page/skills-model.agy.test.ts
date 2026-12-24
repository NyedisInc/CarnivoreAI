import { describe, expect, it } from 'vitest';
import type { Translate } from '../sessions/types';
import { canSwitchHarness, deciderOf, removeBlock } from '../skill-page/model';
import { whyNot } from '../skill-page/skill-words';
import { loc } from './skills-fixtures';
import { toItems } from './skills-model';
import type { Inventory, SkillGroupRow } from './skills-types';

const t: Translate = (key) => key;
const GLOBAL = { kind: 'global' } as never;
const NO_SWITCH = { kind: 'none', states: [], reason: 'agy has no per-skill switch' } as const;

function inventoryOf(group: SkillGroupRow): Inventory {
    return { context: { profile: 'default', group_id: 'g', project_path: null }, profile_groups: [], roots: [], skills: [group], skipped: [], settings_unparseable: [], tokens_label: 'est.' } as unknown as Inventory;
}

describe('agy locations', () => {
    const own = loc({ name: 'mine', harness: 'agy', toggle: NO_SWITCH, path: '/h/.gemini/config/skills/mine' });
    const shared = loc({ name: 'both', harness: 'codex', scope: 'project', shared_with: ['agy'] });

    it('lists agy as a harness of its own skill and never offers a switch', () => {
        const group: SkillGroupRow = { name: 'mine', locations: [own] };
        const [item] = toItems(inventoryOf(group), GLOBAL, t);
        expect(item?.harnesses).toEqual(['agy']);
        expect(item?.states).toEqual({ agy: 'on' });
        expect(item?.enabled).toBeNull();
        expect(canSwitchHarness(group, 'agy', GLOBAL)).toBe(false);
        expect(whyNot(group, 'agy', t)).toBe('skills.detail.agy_no_switch');
    });

    it('counts a folder shared with Codex for both harnesses, listed once, and keeps the Codex switch', () => {
        const group: SkillGroupRow = { name: 'both', locations: [shared] };
        const [item] = toItems(inventoryOf(group), GLOBAL, t);
        expect(item?.harnesses).toEqual(['codex', 'agy']);
        expect(group.locations).toHaveLength(1);
        expect(deciderOf(group, 'agy')).toBe(shared);
        expect(canSwitchHarness(group, 'codex', GLOBAL)).toBe(true);
        expect(canSwitchHarness(group, 'agy', GLOBAL)).toBe(false);
    });

    it('leaves a claude and codex skill exactly as before', () => {
        const group: SkillGroupRow = { name: 'plain', locations: [loc({ name: 'plain' }), loc({ name: 'plain', harness: 'codex' })] };
        const [item] = toItems(inventoryOf(group), GLOBAL, t);
        expect(item?.harnesses).toEqual(['claude', 'codex']);
    });

    it('reads a switched-off Codex skill as off even when agy has a shadowed copy of the name', () => {
        const codexOff = loc({ name: 'dup', harness: 'codex', scope: 'project', state: 'off', shared_with: ['agy'] });
        const agyLoser = loc({ name: 'dup', harness: 'agy', toggle: NO_SWITCH, shadowed_by: codexOff.location_id });
        const [item] = toItems(inventoryOf({ name: 'dup', locations: [codexOff, agyLoser] }), GLOBAL, t);
        expect(item?.status?.label).toBe('skills.status.off');
        expect(item?.marks).toContain('skills.mark.shadowed');
    });

    it('still reads a Claude shadowed copy as shadowed', () => {
        const winner = loc({ name: 'c' });
        const lost = loc({ name: 'c', scope: 'project', shadowed_by: winner.location_id });
        const [item] = toItems(inventoryOf({ name: 'c', locations: [winner, lost] }), GLOBAL, t);
        expect(item?.status?.label).toBe('skills.status.shadowed');
    });

    it('offers no Remove for a folder reached through a link, with its own reason', () => {
        const linked = loc({ name: 'l', harness: 'agy', toggle: NO_SWITCH, linked_parent: true });
        expect(removeBlock(linked)).toBe('linked');
        expect(removeBlock(loc({ name: 'p', harness: 'agy', toggle: NO_SWITCH }))).toBeNull();
        expect(removeBlock(loc({ name: 'r', read_only: true, linked_parent: true }))).toBe('read_only');
    });

    it('marks an agy built-in skill this version does not load as not loaded, never on', () => {
        const dead = loc({ name: 'generative_ui', harness: 'agy', scope: 'system', read_only: true, toggle: NO_SWITCH, not_loaded: true });
        const [item] = toItems(inventoryOf({ name: 'generative_ui', locations: [dead] }), GLOBAL, t);
        expect(item?.status?.label).toBe('skills.status.not_loaded');
        expect(item?.states).toEqual({});
        expect(item?.tokens).toBe(0);
        expect(item?.marks).toContain('skills.mark.not_loaded');
        const live = loc({ name: 'automation', harness: 'agy', scope: 'system', read_only: true, toggle: NO_SWITCH });
        expect(toItems(inventoryOf({ name: 'automation', locations: [live] }), GLOBAL, t)[0]?.status?.label).toBe('skills.status.on');
    });
});

describe('card picture', () => {
    it('asks for the small copy, with the picture revision when there is one', () => {
        const pathOf = (rev: string | null) =>
            toItems(inventoryOf({ name: 'art', locations: [loc({ name: 'art', card_art: { id: 'a1', rev } })] }), GLOBAL, t)[0]?.imagePath;
        expect(pathOf('17')).toBe('/skills/card-art/a1?size=card&rev=17');
        expect(pathOf(null)).toBe('/skills/card-art/a1?size=card');
    });
});
