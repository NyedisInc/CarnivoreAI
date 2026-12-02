import { getContext, setContext } from 'svelte';
import { FrameHost, getFrameHost } from './frame-host.svelte';

const INSET_KEY = Symbol('oc-page-inset');

/* the page frame */
export function provideInset(): void {
    setContext<FrameHost | true>(INSET_KEY, getFrameHost() ?? true);
}

export function isInset(): boolean {
    return getContext<FrameHost | true | undefined>(INSET_KEY) !== undefined;
}

/* the page frame */
export function insetHost(): FrameHost | undefined {
    const value = getContext<FrameHost | true | undefined>(INSET_KEY);
    return value instanceof FrameHost ? value : undefined;
}
