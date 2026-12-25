
import { authFetch } from '../../opscenter/api/auth.svelte';
import { subscribe } from '../../opscenter/api/events.svelte';
import type { EventFrame } from '../../opscenter/api/types';
import { t } from '../i18n/index.svelte';
import { ALERT_FRAMES, shouldToast, type AlertCounts, type AlertFrame, type AlertAction, type AlertSourceEntry, type AppAlert } from './alerts-model';
import { addLocalToast, dismissLocalToasts } from '../toast-surface';

export const ALERTS_READ_LIMIT = 200;

export const ALERTS_PATH = `/alerts?state=all&limit=${ALERTS_READ_LIMIT}`;

const COALESCE_MS = 250;

export const TOAST_KIND = 'AppAlert';

export const alertCenter = $state<{
  alerts: AppAlert[];
  counts: AlertCounts;
  sources: AlertSourceEntry[];
  status: 'idle' | 'ok' | 'error';
}>({ alerts: [], counts: { error: 0, warn: 0, info: 0 }, sources: [], status: 'idle' });

let toastOpener: (() => void) | null = null;

export function setAlertToastOpener(open: (() => void) | null): void {
  toastOpener = open;
}

let started = false;
let pending: ReturnType<typeof setTimeout> | null = null;
const toasted = new Set<number>();

let readsStarted = 0;
let readsApplied = 0;

export async function refreshAlerts(): Promise<void> {
  const asked = Date.now();
  const mine = ++readsStarted;
  try {
    const body = await authFetch<{ alerts: AppAlert[]; counts: AlertCounts; sources?: AlertSourceEntry[] }>(ALERTS_PATH);
    if (mine < readsApplied) return;
    readsApplied = mine;
    alertCenter.alerts = body.alerts ?? [];
    alertCenter.counts = body.counts ?? { error: 0, warn: 0, info: 0 };
    alertCenter.sources = body.sources ?? [];
    alertCenter.status = 'ok';
    retireClosedToasts(alertCenter.alerts, asked);
    armSnoozeWake(alertCenter.alerts);
  } catch {
    alertCenter.status = 'error';
  }
}

export function retireClosedToasts(alerts: AppAlert[], asked: number): void {
  const state = new Map(alerts.map((alert) => [alert.id, alert.state]));
  const everyOpenListed = alerts.length < ALERTS_READ_LIMIT || alerts.some((alert) => alert.state === 'resolved' || alert.state === 'dismissed');
  dismissLocalToasts((card) => {
    if (card.kind !== TOAST_KIND || typeof card.alert_id !== 'number') return false;
    const known = state.get(card.alert_id);
    if (known !== undefined) return known !== 'active';
    return everyOpenListed && typeof card.raised_at === 'number' && card.raised_at < asked;
  });
}

let snoozeWake: ReturnType<typeof setTimeout> | null = null;

export function armSnoozeWake(alerts: AppAlert[]): void {
  if (snoozeWake) clearTimeout(snoozeWake);
  snoozeWake = null;
  const due = alerts
    .filter((alert) => alert.state === 'snoozed' && alert.snoozed_until)
    .map((alert) => Date.parse(alert.snoozed_until as string))
    .filter((at) => Number.isFinite(at));
  if (due.length === 0) return;
  const wait = Math.min(Math.max(0, Math.min(...due) - Date.now()) + 1000, 2_147_000_000);
  snoozeWake = setTimeout(() => { snoozeWake = null; scheduleRefresh(); }, wait);
}

function forgetSharedReads(): void {
  (globalThis as { BootFetchDedupe?: { clearFor(key: string): void } }).BootFetchDedupe?.clearFor(`/api/v1${ALERTS_PATH}`);
}

function scheduleRefresh(): void {
  if (pending) return;
  pending = setTimeout(() => {
    pending = null;
    forgetSharedReads();
    void refreshAlerts();
  }, COALESCE_MS);
}

export function toastFor(alert: AppAlert, open: (() => void) | null = null, now: number = Date.now()): Record<string, unknown> {
  return {
    id: `app-alert:${alert.id}:${now}`,
    session_id: null,
    kind: TOAST_KIND,
    title: t(alert.title_key, alert.params),
    body: alert.detail_key ? t(alert.detail_key, alert.params) : '',
    session_label: t('app_alert.toast.surface'),
    alert_id: alert.id,
    raised_at: now,
    alert_severity: alert.severity,
    on_open: open,
    local: true,
  };
}

export async function onFrame(frame: EventFrame): Promise<void> {
  const alertFrame = frame as unknown as AlertFrame;
  if (shouldToast(alertFrame, toasted)) {
    forgetSharedReads();
    await refreshAlerts();
    const alert = alertCenter.alerts.find((a) => a.id === alertFrame.id);
    const hidden = alert !== undefined && (globalThis as { NotifyScreen?: { shows(t: { notify_type?: unknown }): boolean } }).NotifyScreen?.shows(alert) === false;
    if (alert && alert.state === 'active' && !hidden) addLocalToast(toastFor(alert, toastOpener));
    return;
  }
  scheduleRefresh();
}

export function startAlertCenter(): void {
  if (started) return;
  started = true;
  for (const kind of ALERT_FRAMES) subscribe(kind, (frame) => void onFrame(frame));
  subscribe('events.hello', () => scheduleRefresh());
  void refreshAlerts();
}

export async function dismissAlert(id: number): Promise<void> {
  await authFetch(`/alerts/${id}/dismiss`, { method: 'POST' });
  await refreshAlerts();
}

export async function snoozeAlert(id: number, minutes: number): Promise<void> {
  await authFetch(`/alerts/${id}/snooze`, { method: 'POST', body: JSON.stringify({ minutes }) });
  await refreshAlerts();
}

export async function dismissResolvedAlerts(): Promise<void> {
  await authFetch('/alerts/dismiss-resolved', { method: 'POST' });
  await refreshAlerts();
}

export async function runAlertAction(action: AlertAction): Promise<string | null> {
  const init: RequestInit = { method: (action.method ?? 'GET').toUpperCase() };
  if (action.body !== undefined) init.body = JSON.stringify(action.body);
  const answer: unknown = await authFetch(action.route, init);
  if (typeof answer !== 'object' || answer === null || !('outcome' in answer)) return null;
  return typeof answer.outcome === 'string' ? answer.outcome : null;
}
