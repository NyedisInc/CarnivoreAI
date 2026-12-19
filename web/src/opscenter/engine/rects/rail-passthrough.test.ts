/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';

installPopoverPolyfill();

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, primarySessionId: () => '' };
});
vi.mock('../../../lib/item-settings/store.svelte', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, isWidgetDisabled: () => false };
});
vi.mock('../../api/sessions.svelte', () => ({ sessions: { data: [] } }));
vi.mock('../../../lib/browser/api.svelte', () => ({ browsers: { data: [] } }));
vi.mock('../../../lib/help/feature-media', () => ({
  fetchFeatureMediaBlob: () => Promise.reject(new Error('no server in test')),
}));
vi.mock('../../cells/registry', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../cells/registry')>();
  return { ...actual, entryFor: (slot: string) => actual.entryFor(slot as never) };
});

import WidgetDrawer from '../../layout-editor/WidgetDrawer.svelte';
import { editorSeams, enterLayoutEditor, finishLayoutEditor } from '../../layout-editor/editor.svelte';
import AbsSurface from './AbsSurface.svelte';
import { createLayoutStore } from '../layout.svelte';
import { viewport } from '../viewport.svelte';
import { pendingFor } from './pending';
import { externalRailWidget } from './rail-passthrough';
import { aimAtRails, railDrags, railStores } from '../../../lib/session-rail/rail-store.svelte';
import { createRailMotion } from '../../../lib/zone-motion/rail-motion';
import { registerCplugWidgets, unregisterCplugWidgets } from '../../../plugins/host/widgets';
import { reviewboardCplug } from '../../../plugins/reviewboard';
import type { Layout, SlotId } from '../types';

const BOX = {
  drawer: { left: 0, right: 240, top: 0, bottom: 800 },
  surface: { left: 240, right: 1200, top: 0, bottom: 760 },
  side: { left: 1200, right: 1244, top: 0, bottom: 760 },
  bottom: { left: 240, right: 1200, top: 760, bottom: 804 },
  none: { left: 0, right: 0, top: 0, bottom: 0 },
};

function rectFor(b: { left: number; right: number; top: number; bottom: number }): DOMRect {
  return { ...b, x: b.left, y: b.top, width: b.right - b.left, height: b.bottom - b.top, toJSON: () => b } as DOMRect;
}

function makeTerminalLayout(): Layout {
  return {
    v: 6,
    rows: [{ id: 'r1', kind: 'flex', size: 1, slots: [{ id: 'terminal:@primary' as SlotId, fr: 1 }] }],
    hidden: [],
    heroCollapsed: false,
    collapsed: [],
  };
}

function makeRailDom(id: string): HTMLElement {
  const nav = document.createElement('nav');
  nav.id = id;
  const section = document.createElement('div');
  section.dataset['railSection'] = '0';
  nav.appendChild(section);
  document.body.appendChild(nav);
  return nav;
}

const realRect = Element.prototype.getBoundingClientRect;
const realSeams = { ...editorSeams };
const mounted: ReturnType<typeof mount>[] = [];
let callbacks: ((entries: { target: Element; contentRect: { width: number; height: number } }[]) => void)[] = [];

class FakeObserver {
  constructor(cb: (entries: { target: Element; contentRect: { width: number; height: number } }[]) => void) {
    callbacks.push(cb);
  }
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

function fire(target: EventTarget, type: string, x: number, y: number): void {
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, clientX: x, clientY: y }));
  flushSync();
}

beforeEach(() => {
  callbacks = [];
  vi.stubGlobal('ResizeObserver', FakeObserver);
  vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => setTimeout(() => fn(performance.now()), 0));
  Element.prototype.getBoundingClientRect = function (this: Element) {
    if (this.classList.contains('le-drawer')) return rectFor(BOX.drawer);
    if (this.classList.contains('oc-surface')) return rectFor(BOX.surface);
    if (this.id === 'session-widget-rail' || this.closest('#session-widget-rail')) return rectFor(BOX.side);
    if (this.id === 'session-widget-rail-bottom' || this.closest('#session-widget-rail-bottom')) return rectFor(BOX.bottom);
    return rectFor(BOX.none);
  };
  viewport.wide = true;
  viewport.phone = false;
  (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge = {
    read: () => null,
    write: async () => ({ status: 'committed' }),
    writeMany: async () => ({ status: 'committed' }),
    follow: () => () => {},
  };
  railStores.side.stored = { sections: [[{ widget: 'core.files', look: null }]], cuts: [] };
  railStores.bottom.stored = { sections: [[{ widget: 'core.shell', look: null }]], cuts: [] };
  registerCplugWidgets(reviewboardCplug);
});

afterEach(async () => {
  for (const app of mounted.splice(0)) await unmount(app);
  finishLayoutEditor();
  unregisterCplugWidgets(reviewboardCplug);
  railStores.side.stored = null;
  railStores.bottom.stored = null;
  Element.prototype.getBoundingClientRect = realRect;
  Object.assign(editorSeams, realSeams);
  delete (globalThis as { PreferenceBridge?: unknown }).PreferenceBridge;
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

describe('plugin singleton pendingFor & Edit Layout drag across AbsSurface into dynamic bars', () => {
  test('pendingFor places reviewboard.review as a singleton slot, never a bogus per-target instance', () => {
    const layout = makeTerminalLayout();
    const first = pendingFor(layout, 'reviewboard.review', '');
    expect(first).not.toBeNull();
    expect(first!.id).toBe('reviewboard.review');
    expect(first!.layout.rows.flatMap((r) => r.slots).some((s) => String(s.id) === 'reviewboard.review')).toBe(true);
    expect(pendingFor(first!.layout, 'reviewboard.review', '')).toBeNull();
    expect(externalRailWidget('reviewboard.review' as SlotId)?.widget).toBe('reviewboard.review');
  });

  test('dragging Review from Edit Layout across the terminal surface onto the right dynamic bar lands in the right bar', async () => {
    const store = createLayoutStore('terminal');
    store.bindSession('carnivore_rail_test', 1758000000);
    store.state.layout = makeTerminalLayout();
    editorSeams.page = () => 'terminal';
    editorSeams.store = (p) => (p === 'terminal' ? store : null);
    editorSeams.wide = () => true;
    enterLayoutEditor();

    const surfaceHost = document.body.appendChild(document.createElement('div'));
    mounted.push(mount(AbsSurface, { target: surfaceHost, props: { store, dropId: 'terminal', renderCell: (() => {}) as never } }));
    mounted.push(mount(WidgetDrawer, { target: document.body, props: { store, page: 'terminal' } }));
    makeRailDom('session-widget-rail');
    makeRailDom('session-widget-rail-bottom');
    flushSync();

    const surfaceEl = surfaceHost.querySelector<HTMLElement>('.oc-surface')!;
    for (const cb of callbacks) cb([{ target: surfaceEl, contentRect: { width: 960, height: 760 } }]);
    await new Promise((r) => setTimeout(r, 10));
    flushSync();

    const card = document.querySelector<HTMLElement>('[data-le-card][data-widget="reviewboard.review"]')!;
    expect(card).not.toBeNull();

    fire(card, 'pointerdown', 100, 100);
    fire(window, 'pointermove', 120, 100);
    fire(window, 'pointermove', 500, 300);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();
    expect(railDrags.side.state.carrying).toBe(true);
    expect(railDrags.bottom.state.carrying).toBe(true);

    fire(window, 'pointermove', 1220, 300);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();
    fire(window, 'pointerup', 1220, 300);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();

    expect(railStores.side.items.some((item) => item.widget === 'reviewboard.review')).toBe(true);
    expect(store.state.layout.rows.flatMap((r) => r.slots).some((s) => String(s.id) === 'reviewboard.review')).toBe(false);
    expect(railDrags.side.state.carrying).toBe(false);
  });

  test('dragging Review from Edit Layout across the terminal surface onto the bottom dynamic bar lands in the bottom bar', async () => {
    const store = createLayoutStore('terminal');
    store.bindSession('carnivore_rail_test_b', 1758000001);
    store.state.layout = makeTerminalLayout();
    editorSeams.page = () => 'terminal';
    editorSeams.store = (p) => (p === 'terminal' ? store : null);
    editorSeams.wide = () => true;
    enterLayoutEditor();

    const surfaceHost = document.body.appendChild(document.createElement('div'));
    mounted.push(mount(AbsSurface, { target: surfaceHost, props: { store, dropId: 'terminal', renderCell: (() => {}) as never } }));
    mounted.push(mount(WidgetDrawer, { target: document.body, props: { store, page: 'terminal' } }));
    makeRailDom('session-widget-rail');
    makeRailDom('session-widget-rail-bottom');
    flushSync();

    const surfaceEl = surfaceHost.querySelector<HTMLElement>('.oc-surface')!;
    for (const cb of callbacks) cb([{ target: surfaceEl, contentRect: { width: 960, height: 760 } }]);
    await new Promise((r) => setTimeout(r, 10));
    flushSync();

    const card = document.querySelector<HTMLElement>('[data-le-card][data-widget="reviewboard.review"]')!;
    fire(card, 'pointerdown', 100, 100);
    fire(window, 'pointermove', 120, 100);
    fire(window, 'pointermove', 500, 300);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();

    fire(window, 'pointermove', 500, 780);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();
    fire(window, 'pointerup', 500, 780);
    await new Promise((r) => setTimeout(r, 20));
    flushSync();

    expect(railStores.bottom.items.some((item) => item.widget === 'reviewboard.review')).toBe(true);
    expect(store.state.layout.rows.flatMap((r) => r.slots).some((s) => String(s.id) === 'reviewboard.review')).toBe(false);
    expect(railDrags.bottom.state.carrying).toBe(false);
  });

  test('aimAtRails resolves against mounted motion strip even when [data-rail-section] has 0x0 display:contents rect and ignores (0,0)', () => {
    const nav = document.createElement('nav');
    nav.id = 'session-widget-rail';
    const strip = document.createElement('div');
    strip.dataset['railSections'] = '';
    const section = document.createElement('div');
    section.dataset['railSection'] = '0';
    strip.appendChild(section);
    nav.appendChild(strip);
    document.body.appendChild(nav);

    Element.prototype.getBoundingClientRect = function (this: Element) {
      if (this === section) return rectFor(BOX.none);
      if (this === strip || this === nav) return rectFor(BOX.side);
      return rectFor(BOX.none);
    };
    Object.defineProperty(strip, 'clientHeight', { value: 760, configurable: true });
    Object.defineProperty(strip, 'clientWidth', { value: 44, configurable: true });

    const motion = createRailMotion({
      edge: 'side',
      axis: 'y',
      sections: () => [['core.files']],
      cuts: () => [],
      canSplit: () => true,
      place: () => {},
      leave: () => {},
      onLift: () => {},
      onAim: () => {},
      onEnd: () => {},
    });
    const detach = motion.attach(strip);
    try {
      expect(aimAtRails(0, 0, {}, document)).toBeNull();
      const hit = aimAtRails(1220, 40, {}, document);
      expect(hit).not.toBeNull();
      expect(hit!.edge).toBe('side');
      expect(hit!.section).toBe(0);
    } finally {
      detach();
    }
  });
});
