import { tick } from 'svelte';

let sideSeq = 0;
const PICK_TARGETS = ['a', 'button', '[role="menuitem"]', '[role="option"]', '[role="tab"]', '[role="treeitem"]'].join(',');

export class SideSheet {
    open = $state(false);
    picker = $state<HTMLElement | null>(null);
    el = $state<HTMLElement | null>(null);
    readonly id = `oc-page-side-${++sideSeq}`;
    private scrollBefore: number | null = null;

    constructor(private readonly root: () => HTMLElement | undefined) {}

    close = (restore = true): void => {
        if (!this.open) return;
        this.open = false;
        const root = this.root();
        if (restore && root && this.scrollBefore !== null) root.scrollTop = this.scrollBefore;
        this.scrollBefore = null;
        if (restore) void tick().then(() => this.picker?.focus());
    };

    toggle = (): void => {
        if (this.open) {
            this.close();
            return;
        }
        this.open = true;
        const root = this.root();
        if (!root || root.scrollTop <= 0) return;
        this.scrollBefore = root.scrollTop;
        void tick().then(() => this.el?.scrollIntoView?.({ block: 'start' }));
    };

    escape = (node: HTMLElement): (() => void) => {
        const onKey = (event: KeyboardEvent): void => {
            if (event.key !== 'Escape' || !this.open) return;
            event.stopPropagation();
            this.close();
        };
        node.addEventListener('keydown', onKey);
        return () => node.removeEventListener('keydown', onKey);
    };

    picked = (event: MouseEvent): void => {
        const target = event.target as HTMLElement;
        if (target.closest(PICK_TARGETS) && !target.closest('button[aria-expanded]')) this.close(false);
    };
}
