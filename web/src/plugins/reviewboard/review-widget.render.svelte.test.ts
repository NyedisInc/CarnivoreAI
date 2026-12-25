/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { reviewboardCplug } from './index';
import { registerCplugWidgets, unregisterCplugWidgets } from '../host/widgets';
import { allPluginManifests, manifestById } from '../../opscenter/widgets/core-manifests';
import { groupRows } from '../../opscenter/layout-editor/drawer-groups';
import { offered } from '../../opscenter/layout-editor/drawer-model';
import { boardCell, fits } from '../../lib/widgets-page/places';
import PlacementBody from '../../lib/zone-shell/PlacementBody.svelte';
import { resolvePlacement } from '../../opscenter/widgets/placement-resolve';
import { entryFor } from '../../opscenter/cells/registry';
import { metaFor } from '../../opscenter/engine/meta';
import type { SlotId } from '../../opscenter/engine/types';
import { resetReviewItemsStore, reviewItemsState } from './review-items-store.svelte';
import { reviewWidget } from './review-widget';
import ReviewWidget from './ReviewWidget.svelte';
import TerminalReviewStrip from './TerminalReviewStrip.svelte';
import TerminalFootTray from '../../lib/terminal-foot-bar/TerminalFootTray.svelte';
import {
  addStagedAttachment,
  hasTrayForSession,
  resetStagedAttachments,
} from '../../lib/terminal-attachments/store.svelte';
import { registerTerminalFootStrip, unregisterTerminalFootStrip } from '../../lib/terminal-foot-bar/strips.svelte';
import type { BoardListRow } from './board-model';
import type { ReviewToastWire } from './review-items-model';

const mocks = vi.hoisted(() => ({
  authFetch: vi.fn(),
  authFetchBlob: vi.fn(),
  openRound: vi.fn(),
  fetchNotifyCard: vi.fn(),
  openNotifyMedia: vi.fn(),
  openPathMenu: vi.fn(),
  openAttachmentLightbox: vi.fn(),
  activeSession: 'ses_a',
  rows: {
    ses_a: { project_id: 10, label: 'Alpha', session: { id: 'ses_a' } },
    ses_b: { project_id: 20, label: 'Beta', session: { id: 'ses_b' } },
  } as Record<string, { project_id: number; label: string; session: { id: string } }>,
}));

vi.mock('../sdk', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>();
  return {
    ...real,
    authFetch: (...args: unknown[]) => mocks.authFetch(...args),
    authFetchBlob: (...args: unknown[]) => mocks.authFetchBlob(...args),
    fetchNotifyCard: (...args: unknown[]) => mocks.fetchNotifyCard(...args),
    openNotifyMedia: (...args: unknown[]) => mocks.openNotifyMedia(...args),
    openPathMenu: (...args: unknown[]) => mocks.openPathMenu(...args),
    activeTerminalSessionId: () => mocks.activeSession,
    sessionRow: (id: string | null) => (id ? mocks.rows[id] : undefined),
    sessionName: (id: string | null) => (id ? mocks.rows[id]?.label ?? id : ''),
    resourcePush: () => ({ pushOrPoll: () => () => {} }),
    subscribeEvents: () => () => {},
    openPages: { data: [] },
    projectNameOfKey: (key: string) => (key === '10' ? 'Project Alpha' : key === '20' ? 'Project Beta' : null),
  };
});

vi.mock('../sdk/task-manager-delta', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>();
  return {
    ...real,
    followTaskManagerDelta: () => () => {},
  };
});

vi.mock('./board-api', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>();
  return {
    ...real,
    fetchBoards: () => mocks.authFetch('/cplugs/reviewboard/boards'),
    openRound: (target: { slug: string }) => mocks.openRound(target),
  };
});

vi.mock('../../lib/attachment-lightbox/open', () => ({
  openAttachmentLightbox: (...args: unknown[]) => mocks.openAttachmentLightbox(...args),
}));

const BOARDS: BoardListRow[] = [
  {
    slug: '20261218-alpha-ui',
    status: 'ok',
    title: 'Alpha UI Mockup',
    revisions: 2,
    rounds: 1,
    state: 'your_turn',
    last_activity: '2026-12-18T12:00:00Z',
    project: '10',
    live_session: null,
  },
  {
    slug: '20261218-beta-flow',
    status: 'ok',
    title: 'Beta Flow Diagram',
    revisions: 1,
    rounds: 0,
    state: 'live',
    last_activity: '2026-12-18T11:00:00Z',
    project: '20',
    live_session: 'ses_b',
  },
];

const TOASTS: ReviewToastWire[] = [
  {
    id: 'toast-a1',
    session_id: 'ses_a',
    notify_type: 'agent.review',
    kind: 'Notification',
    title: 'for your review',
    body: 'Alpha screenshot ready',
    session_label: 'Alpha',
    session_name: 'carnivore_alpha',
    created_at: '2026-12-18T12:10:00Z',
    acknowledged: false,
  },
  {
    id: 'toast-b1',
    session_id: 'ses_b',
    notify_type: 'agent.review',
    kind: 'Notification',
    title: 'for your review',
    body: 'Beta preview link',
    session_label: 'Beta',
    session_name: 'carnivore_beta',
    created_at: '2026-12-18T12:05:00Z',
    acknowledged: false,
  },
  {
    id: 'toast-noise',
    session_id: 'ses_a',
    notify_type: 'agent.message',
    kind: 'Notification',
    title: 'agent message',
    body: 'Not a review deliverable',
    session_label: 'Alpha',
    created_at: '2026-12-18T12:00:00Z',
    acknowledged: false,
  },
];

let mounted: Array<ReturnType<typeof mount>> = [];

function setupDefaultApi(boards = BOARDS, toasts = TOASTS): void {
  mocks.authFetch.mockImplementation(async (path: string, opts?: { method?: string }) => {
    if (path === '/cplugs/reviewboard/boards') return { boards };
    if (path.startsWith('/toasts?')) return { toasts: toasts.filter((item) => !item.acknowledged) };
    if (path.startsWith('/toasts/history')) return { toasts };
    if (path.includes('/sessions/ses_a/toasts')) return toasts.filter((item) => item.session_id === 'ses_a');
    if (path.includes('/sessions/ses_b/toasts')) return toasts.filter((item) => item.session_id === 'ses_b');
    if (path.includes('/ack') && opts?.method === 'POST') return { ok: true };
    if (path.includes('/download-ticket') && opts?.method === 'POST') {
      return { url: '/api/v1/notifications/media/download/test-ticket', filename: 'Avenue-B-Frame-Viewer.html' };
    }
    return {};
  });
  mocks.fetchNotifyCard.mockImplementation(async (id: string) => {
    if (id === 'toast-b1') {
      return {
        kind: 'link',
        type: 'agent.review',
        card: { url: 'https://example.com/beta', host: 'example.com', title: 'Beta Demo' },
      };
    }
    return {
      kind: 'notice',
      type: 'agent.review',
      body: 'Alpha screenshot ready',
      card: { caption: 'Alpha screenshot ready' },
    };
  });
  mocks.openRound.mockResolvedValue(undefined);
}

async function settle(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
  flushSync();
}

beforeEach(() => {
  localStorage.clear();
  resetReviewItemsStore();
  resetStagedAttachments();
  unregisterTerminalFootStrip('reviewboard.tray');
  mocks.activeSession = 'ses_a';
  mocks.authFetch.mockReset();
  mocks.authFetchBlob.mockReset();
  mocks.openRound.mockReset();
  mocks.fetchNotifyCard.mockReset();
  mocks.openNotifyMedia.mockReset();
  mocks.openPathMenu.mockReset();
  mocks.openAttachmentLightbox.mockReset();
  setupDefaultApi();
});

afterEach(() => {
  for (const app of mounted) unmount(app);
  mounted = [];
  unregisterCplugWidgets(reviewboardCplug);
  unregisterTerminalFootStrip('reviewboard.tray');
  resetReviewItemsStore();
  resetStagedAttachments();
  document.body.innerHTML = '';
});

describe('reviewboard.review widget registration & gating', () => {
  test('registers as a singleton session-scoped widget when enabled and disappears when disabled', () => {
    expect(registerCplugWidgets(reviewboardCplug)).toEqual(['reviewboard.review']);
    const manifest = manifestById('reviewboard.review');
    expect(manifest).toBeDefined();
    expect(manifest?.instancing).toBe('singleton');
    expect(manifest?.scope).toBe('session');
    expect(allPluginManifests()['reviewboard.review']).toBeDefined();
    expect(entryFor('reviewboard.review' as SlotId)?.component).toBe(reviewWidget.component);
    expect(metaFor('reviewboard.review' as SlotId).titleKey).toBe('cplug.reviewboard.widget.title');

    const rows = groupRows({ onSurface: [], disabled: () => false, query: '', t: (k) => k });
    const row = rows.find((r) => r.widgetId === 'reviewboard.review');
    expect(row).toBeDefined();
    expect(row?.cell).toBe('reviewboard.review');
    expect(row?.family).toBe(false);

    expect(unregisterCplugWidgets(reviewboardCplug)).toEqual(['reviewboard.review']);
    expect(manifestById('reviewboard.review')).toBeUndefined();
    expect(allPluginManifests()['reviewboard.review']).toBeUndefined();
    expect(groupRows({ onSurface: [], disabled: () => false, query: '', t: (k) => k }).find((r) => r.widgetId === 'reviewboard.review')).toBeUndefined();
  });

  test('fits right bar, bottom bar, drawer, glance, and dashboards; renders inside PlacementBody rail slide-out on both edges', async () => {
    let tracked: string | undefined;
    const stop = $effect.root(() => {
      $effect(() => {
        tracked = manifestById('reviewboard.review')?.id;
      });
    });
    flushSync();
    expect(tracked).toBeUndefined();

    registerCplugWidgets(reviewboardCplug);
    flushSync();
    expect(tracked).toBe('reviewboard.review');
    stop();

    const manifest = manifestById('reviewboard.review')!;
    expect(fits(manifest, true, 'right')).toBe(true);
    expect(fits(manifest, true, 'bottom')).toBe(true);
    expect(fits(manifest, true, 'drawer')).toBe(true);
    expect(fits(manifest, true, 'board')).toBe(true);
    expect(boardCell(manifest)).toBe('reviewboard.review');

    const drawerEntry = offered({ page: 'terminal', onSurface: [], disabled: () => false, query: '', category: null, t: (k) => k })
      .find((item) => item.widgetId === 'reviewboard.review');
    expect(drawerEntry?.cell).toBe('reviewboard.review');

    const prevRO = globalThis.ResizeObserver;
    if (!prevRO) {
      globalThis.ResizeObserver = class {
        observe(): void {}
        unobserve(): void {}
        disconnect(): void {}
      } as unknown as typeof ResizeObserver;
    }
    try {
      const resolved = resolvePlacement({ widget: 'reviewboard.review' });
      expect(resolved?.slot).toBe('reviewboard.review');
      for (const edge of ['side', 'bottom'] as const) {
        const host = document.createElement('div');
        document.body.appendChild(host);
        mounted.push(mount(PlacementBody, {
          target: host,
          props: {
            host: 'rail',
            edge,
            manifest,
            placementKey: 'reviewboard.review',
            scope: { sessionId: 'ses_a', rowId: 1, workingDir: '/a', projectId: 10 },
          },
        }));
        await settle();
        expect(host.querySelector('[data-rail-body="reviewboard.review"]')).not.toBeNull();
        expect(host.querySelector('[data-review-widget]')).not.toBeNull();
        expect(host.querySelector('[data-review-board="20261218-alpha-ui"]')).not.toBeNull();
      }
    } finally {
      if (!prevRO) delete (globalThis as Record<string, unknown>)['ResizeObserver'];
    }
  });
});

describe('ReviewWidget behavior', () => {
  test('auto-follows the selected agent by default and switches when scope changes', async () => {
    const scopeState = $state({ sessionId: 'ses_a', rowId: 1, workingDir: '/a', projectId: 10 });
    const host = document.createElement('div');
    document.body.appendChild(host);
    mounted.push(mount(ReviewWidget, { target: host, props: { get scope() { return scopeState; } } as never }));
    await settle();

    expect(host.querySelector('[data-review-mode-toggle]')?.hasAttribute('data-fill')).toBe(true);
    expect(host.querySelector('[data-review-active-agent]')?.textContent).toBe('Alpha');
    expect(host.querySelector('[data-review-active-agent]')?.closest('[title]')?.getAttribute('title')).toBe('Alpha');

    expect(host.querySelector('[data-review-board="20261218-alpha-ui"]')).not.toBeNull();
    expect(host.querySelector('[data-review-drop="toast-a1"]')).not.toBeNull();
    expect(host.querySelector('[data-review-board="20261218-beta-flow"]')).toBeNull();
    expect(host.querySelector('[data-review-drop="toast-b1"]')).toBeNull();
    expect(host.querySelector('[data-review-drop="toast-noise"]')).toBeNull();

    scopeState.sessionId = 'ses_b';
    scopeState.projectId = 20;
    flushSync();
    await settle();

    expect(host.querySelector('[data-review-board="20261218-beta-flow"]')).not.toBeNull();
    expect(host.querySelector('[data-review-drop="toast-b1"]')).not.toBeNull();
    expect(host.querySelector('[data-review-board="20261218-alpha-ui"]')).toBeNull();
    expect(host.querySelector('[data-review-drop="toast-a1"]')).toBeNull();
  });

  test('All agents toggle shows all boards and drops, clicking board calls openRound, ack calls /ack', async () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    mounted.push(mount(ReviewWidget, {
      target: host,
      props: { scope: { sessionId: 'ses_a', rowId: 1, workingDir: '/a', projectId: 10 } },
    }));
    await settle();

    const allBtn = host.querySelector<HTMLButtonElement>('[data-review-mode="all"]')!;
    expect(allBtn).not.toBeNull();
    allBtn.click();
    flushSync();

    expect(host.querySelector('[data-review-active-agent]')).toBeNull();

    expect(host.querySelector('[data-review-board="20261218-alpha-ui"]')).not.toBeNull();
    expect(host.querySelector('[data-review-board="20261218-beta-flow"]')).not.toBeNull();
    expect(host.querySelector('[data-review-drop="toast-a1"]')).not.toBeNull();
    expect(host.querySelector('[data-review-drop="toast-b1"]')).not.toBeNull();

    host.querySelector<HTMLButtonElement>('[data-review-board-open="20261218-alpha-ui"]')!.click();
    await settle();
    expect(mocks.openRound).toHaveBeenCalledWith({ slug: '20261218-alpha-ui' });

    host.querySelector<HTMLButtonElement>('[data-review-drop-ack="toast-a1"]')!.click();
    await settle();
    expect(mocks.authFetch).toHaveBeenCalledWith('/toasts/toast-a1/ack?session_id=ses_a', { method: 'POST' });
    expect(host.querySelector('[data-review-drop="toast-a1"]')).toBeNull();

    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null);
    try {
      const openBtn = host.querySelector<HTMLButtonElement>('[data-review-drop-open="toast-b1"]')!;
      expect(openBtn).not.toBeNull();
      openBtn.click();
      expect(openSpy).toHaveBeenCalledWith('https://example.com/beta', '_blank', 'noopener,noreferrer');
    } finally {
      openSpy.mockRestore();
    }
  });

  test('cards default to silent Dismiss (no canned Approve spam) and send a reply only when typed explicitly', async () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    mounted.push(mount(ReviewWidget, {
      target: host,
      props: { scope: { sessionId: 'ses_a', rowId: 1, workingDir: '/a', projectId: 10 } },
    }));
    await settle();

    expect(host.querySelector('[data-review-message="toast-a1"]')?.textContent).toContain('Alpha screenshot ready');
    expect(host.querySelector('.rb-entry-media-pill')).toBeNull();
    expect(host.querySelector('[data-review-approve="toast-a1"]')).toBeNull();
    expect(host.querySelector('[data-review-drop-ack="toast-a1"]')).not.toBeNull();
    expect(host.querySelector('[data-review-reply-box="toast-a1"]')).toBeNull();

    host.querySelector<HTMLButtonElement>('[data-review-reply-toggle="toast-a1"]')!.click();
    flushSync();
    expect(host.querySelector('[data-review-reply-box="toast-a1"]')).not.toBeNull();

    const input = host.querySelector<HTMLInputElement>('[data-review-reply-input="toast-a1"]')!;
    input.value = 'tighten the header spacing';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    host.querySelector<HTMLButtonElement>('[data-review-reply-send="toast-a1"]')!.click();
    await settle();
    expect(mocks.authFetch).toHaveBeenCalledWith(
      '/toasts/toast-a1/reply',
      expect.objectContaining({
        method: 'POST',
        body: expect.stringContaining('"text":"tighten the header spacing"'),
      }),
    );
    expect(host.querySelector('[data-review-drop="toast-a1"]')).toBeNull();
  });

  test('HTML file drops open into sandboxed preview, expose Open in... path menu, and stream direct downloads', async () => {
    const mediaHex = 'a'.repeat(32);
    const htmlToast: ReviewToastWire = {
      id: 'toast-html',
      session_id: 'ses_a',
      notify_type: 'agent.review',
      kind: 'Notification',
      title: 'for your review',
      body: 'Open in a browser. Pick a building, tap Compare.',
      session_label: 'Game',
      created_at: '2026-12-20T13:02:00Z',
      acknowledged: false,
    };
    setupDefaultApi([], [htmlToast]);
    mocks.fetchNotifyCard.mockResolvedValue({
      kind: 'file',
      type: 'agent.review',
      card: { name: 'Avenue-B-Frame-Viewer.html', mime: 'text/html', bytes: 1024 },
      media: {
        id: mediaHex,
        mime: 'text/html',
        bytes: 1024,
        name: 'Avenue-B-Frame-Viewer.html',
        source_path: '/a/Avenue-B-Frame-Viewer.html',
      },
    });
    mocks.authFetchBlob.mockResolvedValueOnce({ text: async () => '<html><body>Viewer</body></html>' } as unknown as Blob);

    const host = document.createElement('div');
    document.body.appendChild(host);
    mounted.push(mount(ReviewWidget, {
      target: host,
      props: { scope: { sessionId: 'ses_a', rowId: 1, workingDir: '/a', projectId: 10 } },
    }));
    await settle();

    expect(host.querySelector('[data-review-section="drops"]')).toBeNull();
    expect(host.textContent).not.toContain('Avenue-B-Frame-Viewer.html');

    host.querySelector<HTMLButtonElement>('[data-review-drop-open-in="toast-html"]')!.click();
    expect(mocks.openPathMenu).toHaveBeenCalledWith(
      { sessionId: 'ses_a', path: '/a/Avenue-B-Frame-Viewer.html', kind: 'file' },
      expect.any(Element),
    );

    host.querySelector<HTMLButtonElement>('[data-review-drop-open="toast-html"]')!.click();
    await settle();
    const frame = document.querySelector<HTMLIFrameElement>('[data-review-html-frame="toast-html"]');
    expect(frame).not.toBeNull();
    expect(frame?.getAttribute('sandbox')).toBe('allow-scripts');
    expect(frame?.getAttribute('srcdoc')).toContain('Viewer');

    document.querySelector<HTMLButtonElement>('[data-review-modal-download]')!.click();
    await settle();
    expect(mocks.authFetch).toHaveBeenCalledWith(
      `/notifications/media/${mediaHex}/download-ticket`,
      expect.objectContaining({ method: 'POST' }),
    );

    document.querySelector<HTMLButtonElement>('[data-review-modal-ack]')!.click();
    await settle();
    expect(mocks.authFetch).toHaveBeenCalledWith('/toasts/toast-html/ack?session_id=ses_a', { method: 'POST' });
    expect(document.querySelector('[data-review-item-modal="toast-html"]')).toBeNull();
  });
});

describe('TerminalReviewStrip & TerminalFootTray', () => {
  test('hidden when 0 items, visible when >=1 item, expands upward on tap and collapses on second tap', async () => {
    setupDefaultApi([], []);
    const host = document.createElement('div');
    document.body.appendChild(host);
    const visSpy = vi.fn();
    mounted.push(mount(TerminalReviewStrip, { target: host, props: { sessionId: 'ses_a', width: 390, onVisibilityChange: visSpy } }));
    await settle();

    expect(host.querySelector('[data-review-tray-bar]')).toBeNull();

    reviewItemsState.boards = [BOARDS[0]!];
    reviewItemsState.drops = [{
      id: 'toast-a1',
      sessionId: 'ses_a',
      agentLabel: 'Alpha',
      title: 'for your review',
      body: 'Alpha screenshot ready',
      createdAt: '2026-12-18T12:10:00Z',
      acknowledged: false,
    }];
    reviewItemsState.loaded = true;
    flushSync();

    const bar = host.querySelector('[data-review-tray-bar]');
    expect(bar).not.toBeNull();
    expect(bar?.getAttribute('data-expanded')).toBe('0');
    expect(host.querySelector('[data-review-tray-sheet]')).toBeNull();
    expect(host.querySelectorAll('.rb-bar-thumb').length).toBe(2);
    expect(host.querySelector('[data-review-tray-count]')).toBeNull();
    expect(bar?.textContent?.trim()).toBe('');
    expect(visSpy).toHaveBeenLastCalledWith(true);

    host.querySelector<HTMLButtonElement>('[data-review-tray-toggle]')!.click();
    flushSync();
    expect(host.querySelector('[data-review-tray-sheet]')).not.toBeNull();
    expect(host.querySelector('[data-review-tray-sheet] [data-review-drop="toast-a1"]')).not.toBeNull();

    host.querySelector<HTMLButtonElement>('[data-review-tray-toggle]')!.click();
    flushSync();
    expect(host.querySelector('[data-review-tray-sheet]')).toBeNull();
  });

  test('TerminalFootTray hosts staged per-session attachment chips + plugin strip', async () => {
    registerTerminalFootStrip({ id: 'reviewboard.tray', component: TerminalReviewStrip, enabled: () => true });
    const host = document.createElement('div');
    document.body.appendChild(host);
    const app = mount(TerminalFootTray, { target: host, props: { sessionId: 'ses_a', width: 800 } });
    mounted.push(app);
    await settle();

    expect(hasTrayForSession('ses_a')).toBe(true);
    expect(hasTrayForSession('ses_b')).toBe(false);

    const blob = new Blob(['png'], { type: 'image/png' });
    addStagedAttachment({
      id: 'att-1',
      sessionId: 'ses_a',
      filename: 'shot.png',
      thumbLabel: 'PNG',
      thumbUrl: 'data:image/png;base64,AA==',
      fullBlob: blob,
    });
    addStagedAttachment({
      id: 'att-other',
      sessionId: 'ses_b',
      filename: 'other.png',
      thumbLabel: 'PNG',
      thumbUrl: null,
      fullBlob: blob,
    });
    flushSync();

    const chip = host.querySelector('[data-staged-attachment="att-1"]');
    expect(chip).not.toBeNull();
    expect(host.querySelector('[data-staged-attachment="att-other"]')).toBeNull();

    chip?.querySelector<HTMLButtonElement>('button[aria-label*="shot.png"]')?.click();
    expect(mocks.openAttachmentLightbox).toHaveBeenCalledTimes(1);

    chip?.querySelector<HTMLButtonElement>('button[aria-label*="remove"]')?.click();
    flushSync();
    expect(host.querySelector('[data-staged-attachment="att-1"]')).toBeNull();
  });
});
