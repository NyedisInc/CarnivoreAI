import {
  announceFailure,
  authFetch,
  authFetchBlob,
  downloadBlob,
  familyOf,
  fetchNotifyCard,
  resourcePush,
  sessionName,
  subscribeEvents,
  t,
  type NotifyCardMediaResponse,
} from '../sdk';
import { TASK_MANAGER_LIST_FAMILY, followTaskManagerDelta } from '../sdk/task-manager-delta';
import { fetchBoards, openRound } from './board-api';
import { BOARDS_TOPIC, type BoardListRow } from './board-model';
import { boardTasksMoved, shownTaskIds } from './closed-reviews-delta';
import {
  mergeReviewToasts,
  safeExternalUrl,
  type ReviewDrop,
  type ReviewDropPreview,
  type ReviewMode,
  type ReviewToastWire,
} from './review-items-model';

const POLL_MS = 30000;
const MODE_STORAGE_KEY = 'carnivore.reviewboard.widget.mode';
const HEX32_RX = /^[0-9a-f]{32}$/;

interface GlobalToastsResponse {
  toasts?: ReviewToastWire[];
}

export const reviewItemsState = $state<{
  boards: BoardListRow[];
  drops: ReviewDrop[];
  loaded: boolean;
  failed: boolean;
  previews: Record<string, ReviewDropPreview>;
}>({
  boards: [],
  drops: [],
  loaded: false,
  failed: false,
  previews: {},
});

let refCount = 0;
let stopListeners: (() => void) | null = null;
let boardsGen = 0;
let dropsGen = 0;
const previewInFlight = new Set<string>();
const objectUrls = new Map<string, string>();
const videoUrls = new Map<string, string>();

export function readStoredReviewMode(): ReviewMode {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(MODE_STORAGE_KEY) === 'all' ? 'all' : 'agent';
  } catch {
    return 'agent';
  }
}

export function writeStoredReviewMode(mode: ReviewMode): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(MODE_STORAGE_KEY, mode);
  } catch {
  }
}

export async function refreshBoards(): Promise<void> {
  const mine = ++boardsGen;
  try {
    const answer = await fetchBoards();
    if (mine !== boardsGen) return;
    reviewItemsState.boards = answer.boards ?? [];
    reviewItemsState.failed = false;
  } catch (err) {
    if (mine !== boardsGen) return;
    console.warn('reviewboard: widget boards read failed', { error: err instanceof Error ? err.message : String(err) });
    reviewItemsState.failed = true;
  } finally {
    if (mine === boardsGen) reviewItemsState.loaded = true;
  }
}

export async function refreshReviewDrops(sessionId?: string): Promise<void> {
  const mine = ++dropsGen;
  try {
    const reqs: [
      Promise<GlobalToastsResponse>,
      Promise<GlobalToastsResponse>,
      Promise<ReviewToastWire[]>,
    ] = [
      authFetch<GlobalToastsResponse>('/toasts?unacked=true').catch(() => ({ toasts: [] })),
      authFetch<GlobalToastsResponse>('/toasts/history?limit=100').catch(() => ({ toasts: [] })),
      sessionId
        ? authFetch<ReviewToastWire[]>(`/sessions/${encodeURIComponent(sessionId)}/toasts?unacked=false`).catch(() => [])
        : Promise.resolve([]),
    ];
    const [unackedRes, historyRes, sessionRows] = await Promise.all(reqs);
    if (mine !== dropsGen) return;
    const unacked = [...(unackedRes.toasts ?? []), ...sessionRows.filter((r) => !r.acknowledged)];
    const history = [...(historyRes.toasts ?? []), ...sessionRows];
    reviewItemsState.drops = mergeReviewToasts(unacked, history, (sid) => sessionName(sid));
  } catch (err) {
    if (mine !== dropsGen) return;
    console.warn('reviewboard: review drops read failed', { error: err instanceof Error ? err.message : String(err) });
  } finally {
    if (mine === dropsGen) reviewItemsState.loaded = true;
  }
}

export async function refreshAllReviewItems(sessionId?: string): Promise<void> {
  await Promise.all([refreshBoards(), refreshReviewDrops(sessionId)]);
}

function parseCardPreview(data: NotifyCardMediaResponse | null): ReviewDropPreview {
  const rawKind = data?.kind;
  const kind: ReviewDropPreview['kind'] =
    rawKind === 'image' || rawKind === 'video' || rawKind === 'file' || rawKind === 'link' ? rawKind : 'notice';
  const rawMediaId = typeof data?.media?.id === 'string' && HEX32_RX.test(data.media.id) ? data.media.id : null;
  const card = (data?.card ?? {}) as Record<string, unknown>;
  const rawUrl = typeof card['url'] === 'string' ? card['url'] : null;
  return {
    kind,
    mediaId: rawMediaId,
    mime: typeof data?.media?.mime === 'string' ? data.media.mime : typeof card['mime'] === 'string' ? card['mime'] : null,
    bytes: typeof data?.media?.bytes === 'number' ? data.media.bytes : typeof card['bytes'] === 'number' ? card['bytes'] : null,
    fileName: typeof data?.media?.name === 'string' ? data.media.name : typeof card['name'] === 'string' ? card['name'] : null,
    sourcePath: typeof data?.media?.source_path === 'string' && data.media.source_path.startsWith('/') ? data.media.source_path : null,
    url: safeExternalUrl(rawUrl),
    host: typeof card['host'] === 'string' ? card['host'] : null,
    linkTitle: typeof card['title'] === 'string' ? card['title'] : null,
    mixedScript: card['mixed_script'] === true,
    caption: typeof card['caption'] === 'string' ? card['caption'] : typeof data?.body === 'string' ? data.body : null,
    thumbUrl: null,
    videoUrl: null,
    remoteOrigin: typeof data?.remote_origin === 'string' ? data.remote_origin : null,
  };
}

export async function ensureDropPreview(toastId: string): Promise<ReviewDropPreview | null> {
  if (!toastId) return null;
  if (reviewItemsState.previews[toastId]) return reviewItemsState.previews[toastId]!;
  if (previewInFlight.has(toastId)) return null;
  previewInFlight.add(toastId);
  try {
    const card = await fetchNotifyCard(toastId);
    const preview = parseCardPreview(card);
    reviewItemsState.previews = { ...reviewItemsState.previews, [toastId]: preview };
    if (preview.mediaId && (preview.kind === 'image' || preview.kind === 'video')) {
      const route = preview.kind === 'video' ? `/notifications/media/${preview.mediaId}/poster` : `/notifications/media/${preview.mediaId}`;
      try {
        const blob = await authFetchBlob(route);
        if (refCount > 0) {
          const prev = objectUrls.get(toastId);
          if (prev) URL.revokeObjectURL(prev);
          const url = URL.createObjectURL(blob);
          objectUrls.set(toastId, url);
          const latest = reviewItemsState.previews[toastId] ?? preview;
          reviewItemsState.previews = { ...reviewItemsState.previews, [toastId]: { ...latest, thumbUrl: url } };
          return reviewItemsState.previews[toastId]!;
        }
      } catch {
        if (preview.kind === 'video') {
          try {
            const vblob = await authFetchBlob(`/notifications/media/${preview.mediaId}`);
            if (refCount > 0) {
              const prevV = videoUrls.get(toastId);
              if (prevV) URL.revokeObjectURL(prevV);
              const vurl = URL.createObjectURL(vblob);
              videoUrls.set(toastId, vurl);
              const latest = reviewItemsState.previews[toastId] ?? preview;
              reviewItemsState.previews = { ...reviewItemsState.previews, [toastId]: { ...latest, videoUrl: vurl } };
              return reviewItemsState.previews[toastId]!;
            }
          } catch {
          }
        }
      }
    }
    return preview;
  } finally {
    previewInFlight.delete(toastId);
  }
}

export async function ackReviewDrop(toastId: string, sessionId: string): Promise<boolean> {
  try {
    await authFetch(`/toasts/${encodeURIComponent(toastId)}/ack?session_id=${encodeURIComponent(sessionId)}`, {
      method: 'POST',
    });
    reviewItemsState.drops = reviewItemsState.drops.map((item) =>
      item.id === toastId ? { ...item, acknowledged: true } : item,
    );
    return true;
  } catch (err) {
    console.warn('reviewboard: ack review drop failed', { toastId, error: err instanceof Error ? err.message : String(err) });
    announceFailure(t('cplug.reviewboard.widget.ack_failed'));
    return false;
  }
}

export async function replyReviewDrop(
  toastId: string,
  sessionId: string,
  text: string,
  ack = true,
): Promise<{ ok: boolean; error?: string }> {
  const trimmed = text.trim();
  if (!trimmed) return { ok: false, error: t('cplug.reviewboard.widget.reply_empty') };
  try {
    await authFetch(`/toasts/${encodeURIComponent(toastId)}/reply`, {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, text: trimmed, ack }),
    });
    if (ack) {
      reviewItemsState.drops = reviewItemsState.drops.map((item) =>
        item.id === toastId ? { ...item, acknowledged: true } : item,
      );
    }
    return { ok: true };
  } catch (err) {
    const detail = (err as { payload?: { detail?: { message?: string; reason?: string; code?: string } } })?.payload?.detail;
    const reason = detail?.message || detail?.reason || detail?.code || (err instanceof Error ? err.message : t('cplug.reviewboard.widget.reply_failed'));
    console.warn('reviewboard: reply review drop failed', { toastId, error: reason });
    return { ok: false, error: reason };
  }
}

export async function downloadReviewMedia(mediaId: string, fileName?: string | null): Promise<boolean> {
  if (!mediaId) return false;
  const fallbackName = fileName || `review-${mediaId.slice(0, 12)}`;
  try {
    const ticket = await authFetch<{ url?: string; filename?: string }>(
      `/notifications/media/${encodeURIComponent(mediaId)}/download-ticket`,
      {
        method: 'POST',
        body: JSON.stringify(fileName ? { filename: fileName } : {}),
      },
    );
    if (ticket && typeof ticket.url === 'string' && ticket.url.startsWith('/api/v1/notifications/media/download/')) {
      const a = document.createElement('a');
      a.href = ticket.url;
      a.download = ticket.filename || fallbackName;
      a.rel = 'noopener';
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      a.remove();
      return true;
    }
  } catch {
  }
  try {
    const blob = await authFetchBlob(`/notifications/media/${encodeURIComponent(mediaId)}`);
    downloadBlob(fallbackName, blob);
    return true;
  } catch (err) {
    console.warn('reviewboard: direct media download failed', { mediaId, error: err instanceof Error ? err.message : String(err) });
    announceFailure(t('cplug.reviewboard.modal.file_failed'));
    return false;
  }
}

export function openReviewBoard(board: Pick<BoardListRow, 'slug'>): void {
  openRound({ slug: board.slug }).catch((err: unknown) => {
    console.warn('reviewboard: open board failed', { slug: board.slug, error: err instanceof Error ? err.message : String(err) });
    announceFailure(t('cplug.reviewboard.closed.open_failed'));
  });
}

export function acquireReviewItems(sessionId?: string): () => void {
  refCount += 1;
  if (refCount === 1) {
    void refreshAllReviewItems(sessionId);
    const stopBoards = resourcePush().pushOrPoll(() => void refreshAllReviewItems(), POLL_MS, [BOARDS_TOPIC]);
    const stopTasks = followTaskManagerDelta({
      touches: (delta) => boardTasksMoved(delta, shownTaskIds(reviewItemsState.boards)),
      fallback: (topic) => familyOf(topic) === TASK_MANAGER_LIST_FAMILY,
      refresh: () => void refreshBoards(),
    });
    const stopToastNew = subscribeEvents('toast.new', (frame) => {
      const toast = frame.toast as ReviewToastWire | undefined;
      if (!toast || toast.notify_type === 'agent.review') void refreshReviewDrops(toast?.session_id);
    });
    const stopToastAck = subscribeEvents('toast.ack', () => {
      void refreshReviewDrops();
    });
    const stopHello = subscribeEvents('events.hello', () => {
      void refreshAllReviewItems();
    });
    stopListeners = () => {
      stopBoards();
      stopTasks();
      stopToastNew();
      stopToastAck();
      stopHello();
    };
  } else if (sessionId) {
    void refreshReviewDrops(sessionId);
  }

  let released = false;
  return () => {
    if (released) return;
    released = true;
    refCount = Math.max(0, refCount - 1);
    if (refCount === 0) {
      stopListeners?.();
      stopListeners = null;
      for (const url of objectUrls.values()) URL.revokeObjectURL(url);
      objectUrls.clear();
      for (const url of videoUrls.values()) URL.revokeObjectURL(url);
      videoUrls.clear();
    }
  };
}

export function resetReviewItemsStore(): void {
  stopListeners?.();
  stopListeners = null;
  refCount = 0;
  boardsGen = 0;
  dropsGen = 0;
  previewInFlight.clear();
  for (const url of objectUrls.values()) URL.revokeObjectURL(url);
  objectUrls.clear();
  reviewItemsState.boards = [];
  reviewItemsState.drops = [];
  reviewItemsState.loaded = false;
  reviewItemsState.failed = false;
  reviewItemsState.previews = {};
}
