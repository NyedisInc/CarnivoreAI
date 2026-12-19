import type { Component } from 'svelte';

export interface TerminalFootStripProps {
  sessionId: string;
  width: number;
  onVisibilityChange?: (visible: boolean) => void;
}

export interface TerminalFootStrip {
  id: string;
  component: Component<TerminalFootStripProps>;
  enabled?: () => boolean;
}

const state = $state<{ list: TerminalFootStrip[] }>({ list: [] });

export function registerTerminalFootStrip(strip: TerminalFootStrip): void {
  const without = state.list.filter((entry) => entry.id !== strip.id);
  state.list = [...without, strip];
}

export function unregisterTerminalFootStrip(id: string): void {
  const next = state.list.filter((entry) => entry.id !== id);
  if (next.length !== state.list.length) state.list = next;
}

export function activeTerminalFootStrips(): readonly TerminalFootStrip[] {
  return state.list.filter((entry) => (entry.enabled ? entry.enabled() : true));
}
