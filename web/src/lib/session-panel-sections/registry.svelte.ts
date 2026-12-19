import type { Component } from 'svelte';

export interface SessionPanelSectionProps {
  sessionUuid: string;
}

export interface SessionPanelSection {
  id: string;
  component: Component<SessionPanelSectionProps>;
}

let sections: readonly SessionPanelSection[] = $state([]);

export function registerSessionPanelSection(section: SessionPanelSection): void {
  sections = [...sections.filter((s) => s.id !== section.id), section];
}

export function sessionPanelSections(): readonly SessionPanelSection[] {
  return sections;
}

export function resetSessionPanelSections(): void {
  sections = [];
}
