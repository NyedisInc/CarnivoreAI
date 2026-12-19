<script lang="ts">
  import { onMount, setContext, untrack } from 'svelte';
  import { ModalShell, State, Button } from '../../sdk/ui';
  import { phoneView, revealInTaskManager, showTaskManager, t } from '../../sdk';
  import OpenTask, { inList } from '../screens/OpenTask.svelte';
  import { mdPlain } from '../task-manager-markdown';
  import { createPeekFeed } from './peek-feed.svelte';
  import { holdPeek } from './peek-active';
  import { keepPeekFocus } from './peek-focus';
  import { PEEK_CONTEXT, type PeekContext } from './peek-context';
  import { clearPeekNotice, peekNoticeOf, trackPeekNotice } from './peek-notices.svelte';
  import TaskManagerTickConfirm from '../TaskManagerTickConfirm.svelte';
  import { usePlace } from '../tick-place';
  import { closeTickConfirm } from '../task-manager-tick-confirm.svelte';

  let { close, list, id }: { close: (value: null) => void; list: string; id: number } = $props();

  const WIDTH = 'min(72rem, calc(100vw - var(--oc-space-5)))';
  const HEIGHT = 'min(56rem, calc(100dvh - var(--oc-space-5)))';

  const giveFocusBack = keepPeekFocus(untrack(() => id));
  closeTickConfirm();
  usePlace();
  const feed = createPeekFeed(untrack(() => id));
  const item = $derived(feed.item);
  setContext<PeekContext>(PEEK_CONTEXT, {
    landed: (answer) => { clearPeekNotice(untrack(() => id)); feed.landed(answer); },
    reread: () => { clearPeekNotice(untrack(() => id)); void feed.load(); },
  });
  trackPeekNotice(untrack(() => id));
  onMount(() => {
    void feed.load();
    const release = holdPeek(() => close(null));
    return () => { release(); feed.dispose(); giveFocusBack(); };
  });

  const heading = $derived(item ? mdPlain(item.title || item.text) || t('cplug.taskmanager.peek.title') : t('cplug.taskmanager.peek.title'));
  let notice = $state('');
  const said = $derived(notice || peekNoticeOf(id));
  $effect(() => { if (feed.status === 'gone') clearPeekNotice(id); });

  async function showInList(): Promise<void> {
    notice = '';
    const result = await revealInTaskManager(item?.list ?? list, id, { clearFilter: true });
    if (result.outcome === 'missing') { notice = t('opscenter.cell.task_list.no_tm'); return; }
    if (result.outcome === 'hidden') { notice = t('cplug.taskmanager.peek.hidden'); return; }
    if (result.reason) { notice = result.reason; return; }
    close(null);
    void showTaskManager();
  }
</script>

<ModalShell inBody look="titlerow" fill width={phoneView() ? '100vw' : WIDTH} height={phoneView() ? '100dvh' : HEIGHT} title={heading} label={t('cplug.taskmanager.peek.title')}
            closeLabel={t('cplug.taskmanager.peek.close')} overlayClass="tm-peek" onCancel={() => close(null)} data-task-manager-peek={id}>
  {#snippet children()}
    <div class="tm-peek__body">
      {#if item}
        <OpenTask {item} whole large />
      {:else if feed.status === 'gone'}
        <State title={t('cplug.taskmanager.peek.gone')} data-task-manager-peek-gone />
      {:else if feed.status === 'error'}
        <State kind="error" title={t('cplug.taskmanager.peek.failed', { reason: feed.error })} actionLabel={t('cplug.taskmanager.peek.retry')} onAction={() => void feed.load()} data-task-manager-peek-failed />
      {:else}
        <State kind="loading" />
      {/if}
      {#if said}<State kind="warn" inline title={said} data-task-manager-peek-notice />{/if}
      <TaskManagerTickConfirm />
    </div>
  {/snippet}
  {#snippet footer()}
    {#if item && inList(id)}<Button variant="secondary" data-task-manager-peek-show onclick={() => void showInList()}>{t('cplug.taskmanager.peek.show')}</Button>{/if}
    <Button variant="secondary" data-task-manager-peek-close onclick={() => close(null)}>{t('modal.close')}</Button>
  {/snippet}
</ModalShell>

<style>
  @layer components {
    .tm-peek__body {
      --tm-peek-picture-max: calc(min(56rem, 100dvh - var(--oc-space-5)) / 2);
      --tm-peek-picture-reserve: calc(var(--tm-peek-picture-max) / 2);
      display: flex;
      flex: 1 1 auto;
      flex-direction: column;
      min-height: 0;
    }
  }
</style>
