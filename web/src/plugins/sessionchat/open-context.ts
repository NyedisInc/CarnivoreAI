import { getContext, setContext } from 'svelte';
import { OpenState } from './open-state';

const KEY = Symbol('sessionchat.opened');

export function provideOpened(state: OpenState): void {
  setContext(KEY, state);
}

export function useOpened(): OpenState {
  return getContext<OpenState | undefined>(KEY) ?? new OpenState();
}
