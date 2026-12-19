<script lang="ts">
  import { untrack } from 'svelte';
  import { t } from '../sdk';
  import { Button, Icon, IconButton } from '../sdk/ui';
  import { agentSeconds, refOf, useAgentNav } from './agent-ref.svelte';
  import { stepTime, toolLabel } from './format';
  import { useOpened } from './open-context';
  import StepDetail from './StepDetail.svelte';
  import type { ChatView } from './chat-view';
  import { isLaunched, KIND_FAMILY, KIND_ICON, stepSeconds } from './work-facts';
  import type { StepDetail as Detail, StepState } from './step-types';
  import type { StepProgress } from './steps.svelte';

  let { id, store }: { id: string; store: ChatView } = $props();

  const uid = $props.id();
  const opened = useOpened();
  const agents = useAgentNav();
  let keyEl = $state<HTMLElement | null>(null);
  let open = $state(untrack(() => opened.steps.has(id)));
  const entry = $derived(store.steps.summary(id));
  const read = $derived(store.steps.detailView(id));
  const detail = $derived(read?.status === 'ready' ? read.value : null);

  const progress = $derived(store.stepProgress(id));

  $effect(() => {
    if (open) untrack(() => store.wantStepDetail(id));
  });

  const MARKS: Readonly<Record<Exclude<StepState, 'done'>, { icon: string; tone: string }>> = {
    failed: { icon: 'alert-triangle', tone: 'bad' }, running: { icon: 'status-working', tone: 'quiet' }, interrupted: { icon: 'pause', tone: 'quiet' }, unknown: { icon: 'help', tone: 'quiet' },
  };
  function markOf(p: StepProgress | null, d: Detail | null): { word: string; icon: string | null; tone: string } | null {
    if (p === null) return null;
    if (d !== null && p.state === 'done' && isLaunched(d)) return { word: t('cplug.sessionchat.work.state_launched'), icon: null, tone: 'quiet' };
    if (p.state === 'done') return null;
    const look = MARKS[p.state];
    return { word: t(`cplug.sessionchat.work.state_${p.state}`), icon: look.icon, tone: look.tone };
  }
  const mark = $derived(markOf(progress, detail));
  const agentRef = $derived(agents !== null && entry?.status === 'ready' ? refOf(entry.value.agent ?? detail?.agent, id, entry.value.target, store) : null);
  const agentId = $derived(entry?.status === 'ready' ? entry.value.agent?.id ?? null : null);
  const time = $derived(progress === null ? '' : stepTime(agentId !== null ? agentSeconds(progress, store.events, agentId) : stepSeconds(progress)));
</script>

<div class="sc-wk-step" data-sc-step data-sc-step-id={id} data-state={progress?.state} data-bad={progress?.state === 'failed' ? '' : undefined} data-fam={entry?.status === 'ready' ? KIND_FAMILY[entry.value.kind] : undefined}>
  {#if entry === undefined || entry.status === 'loading'}
    <div class="sc-wk-row sc-wk-row--plain" data-sc-step-state="loading"><span class="sc-wk-kic"></span><span class="sc-wk-quiet" role="status">{t('cplug.sessionchat.work.reading_step')}</span></div>
  {:else if entry.status === 'failed'}
    <div class="sc-wk-row sc-wk-row--plain" data-sc-step-state="failed"><span class="sc-wk-kic"><Icon name="alert-triangle" size={14} /></span>
      <span class="sc-wk-quiet" role="status">{t('cplug.sessionchat.work.step_failed')}</span><Button size="sm" onclick={() => store.retrySteps()}>{t('cplug.sessionchat.work.retry')}</Button></div>
  {:else if entry.status === 'missing'}
    <div class="sc-wk-row sc-wk-row--plain" data-sc-step-state="missing" data-reason={entry.reason}><span class="sc-wk-kic"><Icon name="help" size={14} /></span>
      <span class="sc-wk-quiet" role="status">{t(`cplug.sessionchat.work.gone_${entry.reason}`)}</span></div>
  {:else}
    {@const step = entry.value}
    <div class="sc-wk-line" data-with-key={agentRef ? '' : undefined}>
    <button type="button" class="sc-wk-row" data-btn="row" data-sc-toggle data-sc-step-state="ready" aria-expanded={open} aria-controls={open ? `${uid}-det` : undefined} onclick={() => { open = !open; opened.setStep(id, open); }}>
      <span class="sc-wk-kic"><Icon name={KIND_ICON[step.kind]} size={14} /></span>
      <span class="oc-visually-hidden">{t(`cplug.sessionchat.work.did_${step.kind}`)} </span>
      {#if (step.questions?.length ?? 0) > 1}<span class="sc-wk-tgt" data-sc-asked>{t('cplug.sessionchat.work.asked_n', { n: step.questions?.length ?? 0 })}</span>
      {:else if step.target !== '' && step.target !== toolLabel(step.name)}<span class="sc-wk-name">{toolLabel(step.name)}</span><span class="sc-wk-tgt">{step.target}</span>{:else}<span class="sc-wk-tgt">{toolLabel(step.name)}</span>{/if}
      <span class="sc-wk-fill"></span>
      {#if mark}<span class="sc-wk-res" data-tone={mark.tone}>{#if mark.icon}<Icon name={mark.icon} size={12} />{/if}{mark.word}</span>{/if}
      {#if time}<span class="sc-wk-time">{time}</span>{/if}
      <span class="sc-wk-chev" aria-hidden="true"><Icon name="chevron-down" size={12} /></span>
    </button>
    {#if agentRef}
      <span class="sc-keys sc-keys--one" data-btn-density="frame" data-sc-agent-key>
        <IconButton variant="quiet" icon="chat" iconSize={14} label={t('cplug.sessionchat.agent.open')} tooltip={t('cplug.sessionchat.agent.open_tip')} bind:element={keyEl} onclick={() => agents?.open(agentRef, keyEl)} />
      </span>
    {/if}
    </div>
    
    {#if open}<div id="{uid}-det" aria-live="off"><StepDetail entry={read} stopped={!store.stepsLive} onRetry={() => store.retrySteps()} /></div>{/if}
  {/if}
</div>
