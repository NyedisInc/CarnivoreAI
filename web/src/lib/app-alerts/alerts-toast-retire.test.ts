import { afterEach, expect, it, vi } from 'vitest';
import { ALERTS_READ_LIMIT, alertCenter, onFrame, refreshAlerts, TOAST_KIND } from './alerts.svelte';

function fakeManager(cards: Array<Record<string, unknown>>) {
  const shown = new Map(cards.map((card) => [String(card.id), card]));
  return {
    shown,
    add: vi.fn(),
    dismissLocalWhere(done: (card: Record<string, unknown>) => boolean): number {
      const gone = [...shown].filter(([, card]) => card.local === true && done(card)).map(([id]) => id);
      gone.forEach((id) => shown.delete(id));
      return gone.length;
    },
  };
}

const card = (id: string, extra: Record<string, unknown>) => ({ id, local: true, ...extra });
const alertCard = (alertId: number) => card(`app-alert:${alertId}:1`, { kind: TOAST_KIND, alert_id: alertId });
const row = (id: number, state: string) => ({ id, state, actions: [], params: {} });

afterEach(() => vi.unstubAllGlobals());

it('takes down the cards of closed alerts only, on a plain re-read with no frame', async () => {
  const manager = fakeManager([alertCard(1), alertCard(2), alertCard(3), alertCard(4), alertCard(9),
    card('attach:1', { kind: 'Attachment' }), { id: 'srv-1', kind: 'Stop', local: false, session_id: 'ses_1' }]);
  vi.stubGlobal('ToastManager', manager);
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
    alerts: [row(1, 'active'), row(2, 'resolved'), row(3, 'dismissed'), row(4, 'snoozed')], counts: { error: 0, warn: 0, info: 0 } }), { status: 200 })));
  await refreshAlerts();
  expect([...manager.shown.keys()].sort()).toEqual(['app-alert:1:1', 'app-alert:9:1', 'attach:1', 'srv-1']);
});

it('leaves every card alone when the read fails', async () => {
  const manager = fakeManager([alertCard(2)]);
  vi.stubGlobal('ToastManager', manager);
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 500 })));
  await refreshAlerts();
  expect(manager.shown.size).toBe(1);
});

function stubReads(answers: Array<{ rows: unknown[]; hold?: Promise<void> }>) {
  let n = 0;
  vi.stubGlobal('fetch', vi.fn(async () => {
    const answer = answers[n++] ?? { rows: [] };
    if (answer.hold) await answer.hold;
    return new Response(JSON.stringify({ alerts: answer.rows, counts: { error: 0, warn: 0, info: 0 } }), { status: 200 });
  }));
}
const later = (alertId: number) => card(`app-alert:${alertId}:2`, { kind: TOAST_KIND, alert_id: alertId, raised_at: Date.now() + 60_000 });
const earlier = (alertId: number) => card(`app-alert:${alertId}:1`, { kind: TOAST_KIND, alert_id: alertId, raised_at: Date.now() - 60_000 });

it('a closed alert missing from a short read loses its card only when the card is older than the read', async () => {
  const manager = fakeManager([earlier(5), later(6), earlier(1)]);
  vi.stubGlobal('ToastManager', manager);
  stubReads([{ rows: [row(1, 'active')] }]);
  await refreshAlerts();
  expect([...manager.shown.keys()].sort()).toEqual(['app-alert:1:1', 'app-alert:6:2']);
});

it('a full page of open alerts proves nothing, so a missing alert keeps its card; one closed row in a full page proves every open alert is listed', async () => {
  const open = Array.from({ length: ALERTS_READ_LIMIT }, (_, i) => row(100 + i, 'active'));
  const manager = fakeManager([earlier(5)]);
  vi.stubGlobal('ToastManager', manager);
  stubReads([{ rows: open }, { rows: [...open.slice(1), row(999, 'resolved')] }]);
  await refreshAlerts();
  expect(manager.shown.size).toBe(1);
  await refreshAlerts();
  expect(manager.shown.size).toBe(0);
});

it('an answer older than the newest one applied is ignored, and no card is drawn for an alert that is not active', async () => {
  const manager = fakeManager([]);
  vi.stubGlobal('ToastManager', manager);
  let release: () => void = () => undefined;
  const slow = new Promise<void>((resolve) => { release = resolve; });
  stubReads([{ rows: [row(7, 'active')], hold: slow }, { rows: [row(7, 'dismissed')] }]);
  const first = refreshAlerts();
  await refreshAlerts();
  release();
  await first;
  expect(alertCenter.alerts.map((a) => a.state)).toEqual(['dismissed']);
  stubReads([{ rows: [row(8, 'dismissed')] }]);
  await onFrame({ type: 'app_alert.raised', id: 8 } as never);
  expect(manager.add).not.toHaveBeenCalled();
});

it('a snoozed row is listed with the open ones, so a full page whose only closed-looking rows are snoozed proves nothing', async () => {
  const page = [row(300, 'snoozed'), ...Array.from({ length: ALERTS_READ_LIMIT - 1 }, (_, i) => row(100 + i, 'active'))];
  const manager = fakeManager([earlier(5)]);
  vi.stubGlobal('ToastManager', manager);
  stubReads([{ rows: page }]);
  await refreshAlerts();
  expect(manager.shown.size).toBe(1);
});

it('a re-read caused by a frame first forgets the alerts\' boot-window shared read and no other, so a page younger than 8 s never gets the old answer', async () => {
  vi.useFakeTimers();
  const log: string[] = [];
  vi.stubGlobal('BootFetchDedupe', { clearFor: (key: string) => log.push(`forget ${key.slice(0, 14)}`), run: (_key: string, _init: unknown, start: () => Promise<unknown>) => start() });
  vi.stubGlobal('ToastManager', fakeManager([]));
  vi.stubGlobal('fetch', vi.fn(async () => { log.push('fetch'); return new Response(JSON.stringify({ alerts: [], counts: { error: 0, warn: 0, info: 0 } }), { status: 200 }); }));
  await onFrame({ type: 'app_alert.resolved', id: 1 } as never);
  await vi.advanceTimersByTimeAsync(400);
  expect(log).toEqual(['forget /api/v1/alerts', 'fetch']);
  log.length = 0;
  await onFrame({ type: 'app_alert.raised', id: 2 } as never);
  expect(log.slice(0, 2)).toEqual(['forget /api/v1/alerts', 'fetch']);
  vi.useRealTimers();
});
