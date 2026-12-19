import { createSubscriber } from 'svelte/reactivity';
import { inputFocus } from './input-focus.svelte';
import { PRIMARY_SLOT } from '../engine/model';
import { sessionForSlot } from '../engine/slot-identity';
import { primarySessionId } from '../api/host';
import { PRIMARY_BIND_EVENT } from '../engine/primary-bind';
import { sessions } from '../api';

const followPrimaryBind = createSubscriber((update) => {
    globalThis.addEventListener(PRIMARY_BIND_EVENT, update);
    return () => globalThis.removeEventListener(PRIMARY_BIND_EVENT, update);
});

/* the page terminal */
export function activeTerminalSlot(): string {
    return inputFocus.selected ?? PRIMARY_SLOT;
}

export function activeTerminalSessionId(slot: string = activeTerminalSlot()): string {
    if (slot !== PRIMARY_SLOT) return sessionForSlot(slot, sessions.data);
    followPrimaryBind();
    return primarySessionId();
}
