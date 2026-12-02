import { tick } from 'svelte';
import { viewport } from '../engine/viewport.svelte';

const FIND_INPUT = ['.oc-titlebar__find', '.oc-titlebar__omni'].map((home) => `${home} input`).join(',');
const FIND_HOMES = ['.oc-titlebar__find', '.oc-titlebar__omni'].join(',');

export function carryFindFocus(root: () => HTMLElement | undefined): void {
    let hadFocus = false;
    $effect.pre(() => {
        void viewport.narrow;
        hadFocus = !!root()?.querySelector(FIND_HOMES)?.contains(document.activeElement);
    });
    $effect(() => {
        void viewport.narrow;
        if (!hadFocus) return;
        hadFocus = false;
        void tick().then(() => root()?.querySelector<HTMLInputElement>(FIND_INPUT)?.focus());
    });
}
