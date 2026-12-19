import { primarySessionId } from '../api/host';
import { PRIMARY_BIND_EVENT } from '../engine/primary-bind';

export interface BoundSession {
  readonly id: string;
}

export function useBoundSession(): BoundSession {
  let id = $state('');
  $effect(() => {
    id = primarySessionId();
    const onBind = (event: Event): void => {
      const next = (event as CustomEvent<{ sessionId?: string }>).detail?.sessionId;
      if (next) id = next;
    };
    globalThis.addEventListener(PRIMARY_BIND_EVENT, onBind);
    return () => globalThis.removeEventListener(PRIMARY_BIND_EVENT, onBind);
  });
  return { get id() { return id; } };
}
