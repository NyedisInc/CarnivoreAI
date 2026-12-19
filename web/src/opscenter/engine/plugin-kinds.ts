import type { WidgetManifest } from '../widgets/types';
import type { CellMeta, PluginKind } from './types';

const KINDS = new Map<PluginKind, CellMeta>();
const INFO_KEYS = new Map<string, { about: string; data: string }>();

export function registerPluginKind(kind: PluginKind, meta: CellMeta): void {
  KINDS.set(kind, meta);
}

export function unregisterPluginKind(kind: string): boolean {
  return KINDS.delete(kind as PluginKind);
}

export function registerPluginInfoKeys(kind: string, info: { about: string; data: string }): void {
  INFO_KEYS.set(kind, info);
}

export function unregisterPluginInfoKeys(kind: string): boolean {
  return INFO_KEYS.delete(kind);
}

export function pluginInfoKeys(kind: string): { about: string; data: string } | undefined {
  return INFO_KEYS.get(kind);
}

export function pluginKinds(): PluginKind[] {
  return [...KINDS.keys()];
}

export function pluginKindMeta(kind: string): CellMeta | undefined {
  return KINDS.get(kind as PluginKind);
}

export function isPluginSlot(kindOrSlot: string): boolean {
  return /^[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*(:|$)/.test(kindOrSlot);
}

export interface PanelProvider {
  manifests(): Readonly<Record<string, WidgetManifest>>;
  isPanel(kind: string): boolean;
  canPopOut?(kind: string): boolean;
  tail(kind: string): string | undefined;
  fit(kind: string): { w: number; h: number };
  info(kind: string): { about: string; data: string } | undefined;
  revision(): unknown;
  loaded(): boolean;
}

let panelProvider: PanelProvider = { manifests: () => ({}), isPanel: () => false, canPopOut: () => false, tail: () => undefined, info: () => undefined, fit: () => ({ w: 6, h: 5 }), revision: () => 0, loaded: () => true };

export function setPanelProvider(provider: PanelProvider): void {
  panelProvider = provider;
}

export function panels(): PanelProvider {
  return panelProvider;
}
