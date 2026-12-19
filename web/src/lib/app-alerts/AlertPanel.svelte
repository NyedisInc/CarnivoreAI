<script lang="ts">
  import AnchoredPopup from '../dialog-frame/AnchoredPopup.svelte';
  import '../ledger/ledger-chrome.css';
  import { t } from '../i18n/index.svelte';
  import Glyph from '../Glyph.svelte';
  import { focusAlertBell } from './alert-panel.svelte';
  import { alertCenter, dismissAlert, dismissResolvedAlerts, refreshAlerts, runAlertAction, snoozeAlert } from './alerts.svelte';
  import { kindOf, panelSections, primaryAction, senderText, type AlertAction, type AppAlert } from './alerts-model';
  import ApprovalReview from '../approvals/ApprovalReview.svelte';
  import { approvals } from '../approvals/approvals.svelte';
  import Icon from '../../opscenter/ui/Icon.svelte';
  import { Button, IconButton } from '../base';
  import { attentionKinds } from '../attention-kinds/kinds';
  import { openAttention } from '../attention-kinds/open';
  import { bellGroups } from '../sidebar-waiting/waiting-groups.svelte';
  import { bellRows, startAttentionSources } from '../attention-kinds/read.svelte';
  import type { AttentionRow } from '../attention-kinds/rows';

  let { onClose }: { onClose: () => void } = $props();

  const SNOOZE_MINUTES = 60;

  $effect(() => startAttentionSources());

  const waiting = $derived(bellRows().filter((row) => row.source !== 'alert'));
  const kindList = $derived(attentionKinds(alertCenter.sources));
  const sections = $derived(panelSections(bellGroups.groups.alerts ? alertCenter.alerts : []));
  let openFailed = $state('');
  let showResolved = $state(false);
  let busy = $state(false);
  let explaining = $state<Record<number, boolean>>({});
  let notes = $state<Record<number, string>>({});

  function when(stamp: string | null): string {
    if (!stamp) return '';
    const date = new Date(stamp);
    return Number.isNaN(date.getTime()) ? '' : date.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }

  async function act(run: () => Promise<unknown>): Promise<boolean> {
    if (busy) return false;
    busy = true;
    try {
      await run();
      return true;
    } catch {
      return false;
    } finally {
      busy = false;
    }
  }

  async function dismissThenCloseIfEmpty(run: () => Promise<unknown>): Promise<void> {
    const ok = await act(run);
    if (ok && sections.open.length === 0 && sections.resolved.length === 0 && waiting.length === 0) onClose();
  }

  async function recheckAfter(alert: AppAlert, action: AlertAction): Promise<void> {
    const recheck = alert.actions.find((a) => a.id === 'recheck');
    if (!recheck || action.id === 'recheck' || !action.route) return;
    try {
      await runAlertAction(recheck);
    } catch {
    }
  }

  async function runAction(alert: AppAlert, action: AlertAction): Promise<void> {
    notes[alert.id] = action.id === 'recheck' ? t('app_alert.row.rechecking') : '';
    try {
      const outcome = await runAlertAction(action);
      const doneKey = action.done_keys?.[outcome ?? ''] ?? action.done_key;
      notes[alert.id] = action.id === 'recheck' ? t('app_alert.row.rechecked') : doneKey ? t(doneKey) : '';
      await recheckAfter(alert, action);
    } catch (error) {
      const refusalKey = action.refusals?.[(error as { code?: string | null }).code ?? ''];
      const owner = alert.params.owner;
      if (refusalKey) notes[alert.id] = t(refusalKey, { owner: owner && owner !== '-' ? String(owner) : t('argent.cost.ask_unavailable_owner') });
      else notes[alert.id] = (error as { status?: number }).status === 403 ? t('app_alert.row.forbidden') : t('app_alert.row.recheck_failed');
    }
    await refreshAlerts();
  }

  function toggleExplain(alert: AppAlert): void {
    explaining[alert.id] = !explaining[alert.id];
  }

  async function openRow(row: AttentionRow): Promise<void> {
    focusAlertBell();
    const outcome = await openAttention(row.target);
    openFailed = outcome.failedKey ? t(outcome.failedKey) : outcome.failedText;
    if (!openFailed && row.source !== 'alert') onClose();
  }
</script>


<AnchoredPopup class="pledger aa-panel" label={t('app_alert.panel.title')} data-app-alert-panel="" placement="manual"
  initialFocus="none" escape="window" outside="none" {onClose}>
  <div class="pl-titlebar">
    <h2 class="pl-title">{t('app_alert.panel.title')}</h2>
    <span class="aa-spacer"></span>
    <IconButton variant="close" icon="close" label={t('app_alert.panel.close')} onclick={() => onClose()} />
  </div>

  <div class="aa-body">
    {#if alertCenter.status === 'error' && alertCenter.alerts.length === 0}
      <p class="aa-empty">{t('app_alert.panel.load_failed')}</p>
    {:else if sections.open.length === 0 && waiting.length === 0}
      <p class="aa-empty">{t('app_alert.panel.empty')}</p>
    {/if}

    {#each waiting as row (row.key)}
      {@const kind = kindList.find((k) => k.id === row.kindId)}
      {@const review = row.source === 'approval' ? approvals.items.find((i) => `approval:${i.id}` === row.key) : undefined}
      <div class="aa-wait-wrap">
      <Button variant="row" data-bell-row={row.key} data-bell-kind={row.kindId} onclick={() => void openRow(row)}>
        <span class="aa-row aa-wait">
        <span class="aa-mark aa-mark--{row.severity}"></span>
        <span class="aa-text">
          <span class="aa-meta">
            <span class="aa-source pl-label"><span class="aa-source-glyph"><Icon name={kind?.icon ?? 'bell'} size={12} /></span><span>{kind ? t(kind.labelKey) : row.kindId}</span></span>
          </span>
          <span class="aa-title">{row.what}</span>
          {#if row.where}<span class="aa-detail">{row.where}</span>{/if}
        </span>
        </span>
      </Button>
      {#if review}<div class="aa-wait-open" data-bell-open-row={row.key}><ApprovalReview item={review} title={row.what} /></div>{/if}
      </div>
    {/each}
    {#if openFailed}<p class="aa-empty" role="status" data-bell-open-failed>{openFailed}</p>{/if}

    {#each sections.open as alert (alert.id)}
      {@const kind = kindOf(alert)}
      {@const primary = primaryAction(alert)}
      <div class="aa-row" data-app-alert-row={alert.id} data-severity={alert.severity} data-kind={kind}>
        <span class="aa-mark aa-mark--{alert.severity}" aria-label={t(`app_alert.severity.${alert.severity}`)}></span>
        <div class="aa-text">
          <div class="aa-meta">
            <span class="aa-source pl-label" data-app-alert-source>
              {#if alert.source_icon}<span class="aa-source-glyph"><Glyph name={alert.source_icon} size={12} /></span>{/if}
              <span>{senderText(alert, t)}</span>
            </span>
            <span class="aa-chip aa-chip--{kind}" data-app-alert-kind={kind}>{t(`app_alert.kind.${kind}`)}</span>
          </div>
          <div class="aa-title">{t(alert.title_key, alert.params)}{#if alert.count > 1}<span class="aa-count">{t('app_alert.row.count', { count: alert.count })}</span>{/if}</div>
          {#if alert.detail_key}<div class="aa-detail">{t(alert.detail_key, alert.params)}</div>{/if}
          {#each alert.actions as action (action.id)}
            {#if action.explain_key && explaining[alert.id]}
              <div class="aa-explain" data-app-alert-explain={action.id}>
                <p class="aa-explain-text">{t(action.explain_key, alert.params)}</p>
                <div class="aa-actions">
                  {#each action.actions ?? [] as inner, i (inner.id)}
                    <Button size="sm" variant={inner.tone === 'danger' ? 'danger' : i === 0 ? 'confirm' : 'secondary'} disabled={busy}
                      data-app-alert-action={inner.id} onclick={() => act(() => runAction(alert, inner))}>{t(inner.label_key)}</Button>
                  {/each}
                  <Button size="sm" onclick={() => toggleExplain(alert)}>{t('app_alert.row.explain_hide')}</Button>
                </div>
              </div>
            {/if}
          {/each}
          <div class="pl-label">
            {t('app_alert.row.seen', { first: when(alert.first_seen), last: when(alert.last_seen) })}
            {#if alert.state === 'snoozed'}{t('opscenter.list.separator')}{t('app_alert.row.snoozed')}{/if}
            {#if notes[alert.id]}{t('opscenter.list.separator')}{notes[alert.id]}{/if}
          </div>
          <div class="aa-actions">
            {#each alert.actions as action (action.id)}
              {@const tone = action.tone === 'danger' ? 'danger' : action === primary ? 'confirm' : 'secondary'}
              {#if action.explain_key}
                <Button size="sm" variant={tone} aria-expanded={!!explaining[alert.id]} disabled={busy}
                  data-app-alert-action={action.id} onclick={() => toggleExplain(alert)}>{t(action.label_key)}</Button>
              {:else if action.href}
                <Button size="sm" variant={tone} href={action.href} data-app-alert-action={action.id} onclick={() => onClose()}>{t(action.label_key)}</Button>
              {:else}
                <Button size="sm" variant={tone} disabled={busy}
                  data-app-alert-action={action.id} onclick={() => act(() => runAction(alert, action))}>{t(action.label_key, alert.params)}</Button>
              {/if}
            {/each}
            {#if alert.state === 'active'}
              <Button size="sm" disabled={busy}
                onclick={() => act(() => snoozeAlert(alert.id, SNOOZE_MINUTES))}>{t('app_alert.row.snooze')}</Button>
            {/if}
            <Button size="sm" disabled={busy}
              onclick={() => dismissThenCloseIfEmpty(() => dismissAlert(alert.id))}>{t('app_alert.row.dismiss')}</Button>
          </div>
        </div>
      </div>
    {/each}

    {#if sections.resolved.length > 0}
      <div class="aa-fold">
        <Button size="sm" aria-expanded={showResolved}
          onclick={() => (showResolved = !showResolved)}>{t('app_alert.panel.resolved', { count: sections.resolved.length })}</Button>
        <span class="aa-spacer"></span>
        <Button size="sm" disabled={busy}
          onclick={() => dismissThenCloseIfEmpty(() => dismissResolvedAlerts())}>{t('app_alert.panel.dismiss_resolved')}</Button>
      </div>
      {#if showResolved}
        {#each sections.resolved as alert (alert.id)}
          <div class="aa-row aa-row--resolved" data-app-alert-row={alert.id}>
            <span class="aa-mark aa-mark--resolved"></span>
            <div class="aa-text">
              <div class="aa-title">{t(alert.title_key, alert.params)}</div>
              <div class="pl-label">{t('app_alert.row.resolved_at', { time: when(alert.resolved_at) })}</div>
            </div>
          </div>
        {/each}
      {/if}
    {/if}
  </div>
</AnchoredPopup>

<style>
  :global(.aa-panel) {
    position: fixed;
    top: 56px;
    right: 12px;
    z-index: var(--oc-z-menu);
    width: min(460px, calc(100vw - 24px));
    max-height: min(70vh, 640px);
    display: flex;
    flex-direction: column;
    font-family: var(--font-mono);
    color: var(--oc-text-primary);
    border-radius: var(--oc-radius-sm);
  }
  .aa-spacer { flex: 1; }
  .aa-body { overflow-y: auto; min-height: 0; }
  .aa-empty { margin: 0; padding: 14px 12px; color: var(--oc-text-secondary); font-size: 12px; }
  .aa-row {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    padding: 10px 12px;
    box-shadow: inset 0 -1px 0 0 var(--oc-line-faint);
  }
  .aa-row--resolved { opacity: 0.7; }
  .aa-wait { width: 100%; color: inherit; font: inherit; text-align: left; }
  .aa-wait-wrap { box-shadow: inset 0 -1px 0 0 var(--oc-line-faint); }
  .aa-wait-wrap .aa-wait { box-shadow: none; }
  .aa-wait-open { display: flex; padding: 0 12px 8px; }
  .aa-wait:hover { background: var(--oc-ground-hover); }
  .aa-mark {
    flex: none;
    width: 8px;
    height: 8px;
    margin-top: 4px;
    border-radius: var(--oc-radius-xs);
    background: var(--oc-text-muted);
  }
  .aa-mark--error { background: var(--oc-coral); }
  .aa-mark--warn { background: var(--oc-yellow); }
  .aa-mark--info { background: var(--oc-cyan); }
  .aa-mark--resolved { background: var(--oc-green); }
  .aa-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
  .aa-title { font-size: 12px; color: var(--oc-text-primary); }
  .aa-count { margin-left: 6px; color: var(--oc-text-secondary); }
  .aa-detail { font-size: 11px; color: var(--oc-text-secondary); }
  .aa-actions { display: flex; flex-wrap: wrap; gap: 6px; padding-top: 4px; }
  .aa-meta { display: flex; align-items: center; gap: 8px; justify-content: space-between; min-width: 0; }
  .aa-source { display: inline-flex; align-items: center; gap: 5px; min-width: 0; text-transform: uppercase; letter-spacing: 0.08em; }
  .aa-source-glyph { display: inline-flex; flex: none; color: var(--oc-text-secondary); }
  .aa-chip {
    flex: none;
    padding: 1px 6px;
    border: var(--oc-border, 1px) solid var(--oc-line-rule);
    border-radius: var(--oc-radius-sm);
    font-size: var(--oc-fs-label);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--oc-text-secondary);
  }
  .aa-chip--needs_you {
    color: var(--oc-orange-bright);
    border-color: var(--oc-orange);
    background: color-mix(in oklab, var(--oc-orange) 18%, transparent);
  }
  .aa-chip--question { color: var(--oc-cyan); border-color: var(--oc-cyan); }
  .aa-explain { margin: 4px 0; padding: 8px 0; box-shadow: inset 0 1px 0 0 var(--oc-line-faint), inset 0 -1px 0 0 var(--oc-line-faint); }
  .aa-explain-text { margin: 0; font-size: 11px; color: var(--oc-text-primary); line-height: 1.5; }
  .aa-fold {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    box-shadow: inset 0 -1px 0 0 var(--oc-line-faint);
  }
</style>
