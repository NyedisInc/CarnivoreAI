/* the terminal grid */
import { t } from '../../../lib/i18n/index.svelte';
import { isRepeatable } from '../../../lib/drawer-zone/zone-model';
import type { RailEdge } from '../../../lib/session-rail/rail-model';
import type { RailSpot } from '../../../lib/session-rail/rail-sections';
import { aimAtRails, placeInRail, railStores } from '../../../lib/session-rail/rail-store.svelte';
import { manifestById } from '../../widgets/core-manifests';
import type { LayoutStore } from '../layout.svelte';
import type { SlotId } from '../types';

export interface RailDropWidget {
  widget: string;
  target?: string;
  title: string;
  skip: string | null;
}

export function externalRailWidget(id: SlotId): RailDropWidget | null {
  const raw = String(id);
  const sep = raw.indexOf(':');
  const base = sep >= 0 ? raw.slice(0, sep) : raw;
  const target = sep >= 0 ? raw.slice(sep + 1) : undefined;
  const manifest = manifestById(base) ?? manifestById(`core.${base}`);
  if (!manifest) return null;
  const repeatable = manifest.instancing !== 'singleton' || isRepeatable(manifest.id);
  const held = !repeatable && Object.values(railStores).some((store) => store.items.some((item) => item.widget === manifest.id));
  return {
    widget: manifest.id,
    ...(target ? { target } : {}),
    title: t(manifest.titleKey),
    skip: held ? manifest.id : null,
  };
}

export function aimExternalRail(
  widget: RailDropWidget,
  clientX: number,
  clientY: number,
  doc: Document,
): ({ edge: RailEdge } & RailSpot) | null {
  return aimAtRails(clientX, clientY, { side: widget.skip, bottom: widget.skip }, doc);
}

export function commitExternalRail(
  store: LayoutStore,
  widget: RailDropWidget,
  clientX: number,
  clientY: number,
  doc: Document,
): boolean {
  const hit = aimExternalRail(widget, clientX, clientY, doc);
  if (!hit) return false;
  const spot: RailSpot = { section: hit.section, index: hit.index, split: hit.split };
  if (placeInRail(hit.edge, widget.widget, spot, widget.target)) {
    store.announce(t('layout_editor.announce.rail_added', { title: widget.title }));
  }
  return true;
}
