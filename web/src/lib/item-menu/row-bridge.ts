import type { MenuNode } from '../drawer-tabs/add-component-menu';
import { closeItemMenu, openItemMenu, refreshItemMenu, type ItemMenuOpenOptions } from './open.svelte';
import { contextFromTrigger, setMuteOverride, triggerHtml } from './row-context';
import { closeRowMenu, openRowMenu, rowMenuIsOpen, shiftHeld } from './row-open';
import { runCplug, runPluginItem } from './row-plugins';

export const rowMenuBridge = {
    triggerHtml,
    contextFromTrigger,
    setMuteOverride,
    shiftHeld,
    openRow: openRowMenu,
    openCustom: (label: string, nodes: MenuNode[], anchor: Element, opts: ItemMenuOpenOptions = {}): boolean =>
        openItemMenu('pagerow', { label, nodes, allowEmpty: true }, anchor, null, opts),
    isOpen: rowMenuIsOpen,
    closeRow: closeRowMenu,
    closeAny: closeItemMenu,
    refresh: (): void => refreshItemMenu(),
    runPlugin: runPluginItem,
    runCplug,
};
