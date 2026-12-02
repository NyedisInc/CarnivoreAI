import { getContext, setContext, untrack, type Snippet } from 'svelte';
import { on } from 'svelte/events';

const HOST_KEY = Symbol('oc-frame-host');

export interface HostDetail {
    body: Snippet;
    title?: string | undefined;
    actions?: Snippet | undefined;
    fill?: boolean | undefined;
    onClose?: (() => void) | undefined;
    accent?: boolean | undefined;
}

export interface BarShape {
    toolRow: 'wrap' | 'line';
    toolAlign: 'end' | 'center';
}

interface HostBar {
    body: Snippet;
    shape?: BarShape | undefined;
}

interface SlotValues {
    tabs: Snippet;
    bar: HostBar;
    notes: Snippet;
    detail: HostDetail;
}

export interface HostRows {
    tabs?: Snippet | undefined;
    bar?: Snippet | undefined;
    barShape?: BarShape | undefined;
    notes?: Snippet | undefined;
    detail?: HostDetail | undefined;
    onkeydown?: ((event: KeyboardEvent) => void) | undefined;
}

export interface FrameClaim {
    update(rows: HostRows): void;
    release(): void;
}

export type Slot = keyof SlotValues;
type KeyHandler = (event: KeyboardEvent) => void;
type Owner = { onkeydown?: KeyHandler | undefined };
type Entry<T> = { value: T; owner: Owner };
type Stacks = { [S in Slot]: Entry<SlotValues[S]>[] };
type Held = { [S in Slot]?: Entry<SlotValues[S]> | undefined };

export class FrameHost {
    tabs = $state.raw<Snippet | undefined>(undefined);
    bar = $state.raw<Snippet | undefined>(undefined);
    barShape = $state.raw<BarShape | undefined>(undefined);
    notes = $state.raw<Snippet | undefined>(undefined);
    detail = $state.raw<HostDetail | undefined>(undefined);
    private stacks: Stacks = { tabs: [], bar: [], notes: [], detail: [] };

    keys(slot: Slot): (node: HTMLElement) => () => void {
        return (node) => {
            const forward = (event: KeyboardEvent): void => this.stacks[slot].at(-1)?.owner.onkeydown?.(event);
            return on(node, 'keydown', forward);
        };
    }

    claim(rows: HostRows): FrameClaim {
        const mine: Held = {};
        const owner: Owner = {};
        let released = false;
        const apply = (next: HostRows): void => {
            owner.onkeydown = next.onkeydown;
            mine.tabs = this.place(this.stacks.tabs, mine.tabs, next.tabs, owner);
            mine.bar = this.place(this.stacks.bar, mine.bar, next.bar ? { body: next.bar, shape: next.barShape } : undefined, owner);
            mine.notes = this.place(this.stacks.notes, mine.notes, next.notes, owner);
            mine.detail = this.place(this.stacks.detail, mine.detail, next.detail, owner);
            this.show();
        };
        apply(rows);
        return {
            update: (next) => {
                if (!released) apply(next);
            },
            release: () => {
                released = true;
                apply({});
            },
        };
    }

    private place<T>(stack: Entry<T>[], held: Entry<T> | undefined, value: T | undefined, owner: Owner): Entry<T> | undefined {
        if (value && held) {
            held.value = value;
            return held;
        }
        if (value) {
            const entry = { value, owner };
            stack.push(entry);
            return entry;
        }
        if (held) stack.splice(stack.indexOf(held), 1);
        return undefined;
    }

    private show(): void {
        this.tabs = this.stacks.tabs.at(-1)?.value;
        const bar = this.stacks.bar.at(-1)?.value;
        this.bar = bar?.body;
        this.barShape = bar?.shape;
        this.notes = this.stacks.notes.at(-1)?.value;
        this.detail = this.stacks.detail.at(-1)?.value;
    }
}

export function claimWhileMounted(host: FrameHost | undefined, rows: () => HostRows): void {
    let claim: FrameClaim | undefined;
    $effect(() => {
        if (!host) return;
        claim = host.claim(untrack(rows));
        return () => {
            claim?.release();
            claim = undefined;
        };
    });
    $effect(() => claim?.update(rows()));
}

export function getFrameHost(): FrameHost | undefined {
    return getContext<FrameHost | undefined>(HOST_KEY);
}

export function provideFrameHost(): FrameHost {
    const host = new FrameHost();
    setContext(HOST_KEY, host);
    return host;
}
