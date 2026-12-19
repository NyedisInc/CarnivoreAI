import { getContext, setContext } from 'svelte';

export const TICK_PLACE = Symbol('task-manager-tick-place');
let counter = 0;

export function usePlace(): string {
  counter += 1;
  const place = `place-${counter}`;
  setContext(TICK_PLACE, place);
  return place;
}

export function placeOf(): string {
  return getContext<string | undefined>(TICK_PLACE) ?? '';
}
