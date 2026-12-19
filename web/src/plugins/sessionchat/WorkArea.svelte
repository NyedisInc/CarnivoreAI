<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { t } from '../sdk';
  import { Button, Icon } from '../sdk/ui';
  import { stepTime } from './format';
  import { inView } from './in-view';
  import { useOpened } from './open-context';
  import type { ChatView } from './chat-view';
  import type { ToolRun } from './types';
  import { FAMILY_ICON, PAGE_ROWS, runFacts } from './work-facts';
  import WorkStep from './WorkStep.svelte';

  let { item, store }: { item: ToolRun; store: ChatView } = $props();

  const uid = $props.id();
  let root = $state<HTMLElement | undefined>();
  let stepsEl = $state<HTMLElement | undefined>();
  const opened = useOpened();
  let open = $state(untrack(() => opened.shouldOpen(item.stepIds)));
  let seen = $state(false);
  let rows = $state(PAGE_ROWS);
  const facts = $derived(runFacts(item.stepIds, (id) => store.steps.summary(id), (id) => store.stepProgress(id)));
  const lone = $derived(item.stepIds.length === 1);
  const drawn = $derived(item.stepIds.filter((id, at) => at < rows || opened.steps.has(id)));
  // from the first
  const time = $derived(stepTime(facts.span === null ? item.seconds : Math.max(facts.span, item.seconds ?? 0)));
  let wasLone = untrack(() => item.stepIds.length === 1);

  function toggle(): void {
    open = !open;
    opened.setStrip(item.stepIds, open);
  }

  /* first new line */
  async function showMore(): Promise<void> {
    const before = new Set(drawn);
    rows += PAGE_ROWS;
    await tick();
    const fresh = [...(stepsEl?.querySelectorAll<HTMLElement>('[data-sc-step]') ?? [])].filter((el) => !before.has(el.dataset['scStepId'] ?? ''));
    const target = fresh.map((el) => el.querySelector<HTMLButtonElement>('button.sc-wk-row')).find((button) => button !== null && button !== undefined) ?? fresh[0];
    if (!target) return;
    if (!(target instanceof HTMLButtonElement)) target.tabIndex = -1; // first new line
    target.focus({ preventScroll: true });
  }

  $effect.pre(() => {
    const isLone = item.stepIds.length === 1;
    if (wasLone && !isLone) {
      untrack(() => {
        const kept = item.stepIds.find((id) => opened.steps.has(id));
        if (kept === undefined) return;
        const hadFocus = root?.contains(document.activeElement) ?? false;
        open = true;
        opened.setStrip(item.stepIds, true);
        if (hadFocus) void tick().then(() => [...(root?.querySelectorAll<HTMLElement>('[data-sc-step-id]') ?? [])].find((el) => el.dataset['scStepId'] === kept)?.querySelector<HTMLElement>('.sc-wk-row')?.focus({ preventScroll: true }));
      });
    }
    wasLone = isLone;
  });

  $effect(() => {
    void item.stepIds.length;
    if (open) untrack(() => opened.setStrip(item.stepIds, true));
  });

  $effect(() => {
    void item.stepIds.length;
    if (seen && store.shown) untrack(() => store.wantRunSteps(item));
  });
</script>

<div class="sc-wk" bind:this={root} data-sc-line="tools" data-lone={lone ? '' : undefined} data-open={item.open ? '' : undefined} data-expanded={open ? '' : undefined} use:inView={() => { seen = true; }}>
  {#if lone}
    <WorkStep id={item.stepIds[0]!} {store} />
  {:else}
    <button type="button" class="sc-wk-sum" data-btn="row" data-sc-toggle aria-expanded={open} aria-controls={open ? `${uid}-steps` : undefined} aria-busy={facts.reading > 0 || undefined} onclick={toggle}>
      <span class="sc-wk-n">{t(item.stepIds.length === 1 ? 'cplug.sessionchat.work.steps_one' : 'cplug.sessionchat.work.steps_many', { n: item.stepIds.length })}</span>
      <span class="sc-wk-cnts">
        {#each facts.byFamily as [family, count] (family)}
          <span class="sc-wk-cnt" data-fam={family} data-sc-count={family}><Icon name={FAMILY_ICON[family]} size={13} />{count}<span class="oc-visually-hidden"> {t(`cplug.sessionchat.work.fam_${family}`)}</span></span>
        {/each}
      </span>
      {#if facts.reading > 0}<span class="sc-wk-quiet">{t('cplug.sessionchat.work.reading')}</span>{/if}
      <span class="sc-wk-fill"></span>
      {#if facts.running > 0}<span class="sc-wk-run" data-sc-running><Icon name="status-working" size={12} />{t('cplug.sessionchat.work.running_n', { n: facts.running })}</span>{/if}
      {#if facts.failed > 0}<span class="sc-wk-fail" data-sc-failed><Icon name="alert-triangle" size={12} />{t('cplug.sessionchat.work.failed', { n: facts.failed })}</span>{/if}
      {#if time}<span class="sc-wk-time">{time}</span>{/if}
      <span class="sc-wk-chev" aria-hidden="true"><Icon name="chevron-down" size={12} /></span>
    </button>
    {#if facts.unreadable > 0}
      <div class="sc-wk-note" role="status" data-sc-steps-failed>{t('cplug.sessionchat.work.steps_failed')}<Button size="sm" onclick={() => store.retrySteps()}>{t('cplug.sessionchat.work.retry')}</Button></div>
    {/if}
    {#if open}
      <div class="sc-wk-steps" id="{uid}-steps" bind:this={stepsEl}>
        {#each drawn as id (id)}<WorkStep {id} {store} />{/each}
        {#if item.stepIds.length > drawn.length}
          <button type="button" class="sc-wk-more" data-btn="row" data-sc-toggle data-sc-more onclick={() => void showMore()}>{t('cplug.sessionchat.work.more', { n: Math.min(PAGE_ROWS, item.stepIds.length - drawn.length) })}</button>
        {/if}
      </div>
    {/if}
  {/if}
</div>
