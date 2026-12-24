<script lang="ts">
  import { t } from '../../sdk';
  import { messageTime, type TaskMessage } from './task-bridge';
  import { progressOf } from '../task-manager-progress.svelte';
  import { latestProgress, type LineageMove } from './reader-model';

  let { item, lineage, onJump }: { item: { id: number; created_at?: number; thread: readonly TaskMessage[] }; lineage: readonly LineageMove[]; onJump: (message: number) => void } = $props();
  const latest = $derived(latestProgress(item.thread));
  const workers = $derived(progressOf(item.id));
  const track = $derived.by(() => {
    const steps: Array<{ to: string; at: number }> = [{ to: 'created', at: item.created_at ?? 0 }];
    for (const move of lineage) if (move.to && move.to !== steps[steps.length - 1]?.to) steps.push({ to: move.to, at: move.at });
    return steps;
  });
</script>

<div class="lv-sec" data-task-manager-large-progress>
  <h3 class="lv-head">{t('cplug.taskmanager.large.progress.track')}</h3>
  <ol class="lv-track">
    {#each track as step, i (i)}<li><span class="lv-chip" data-state={step.to}>{step.to}</span>{#if step.at}<time class="lv-dim">{messageTime(step.at)}</time>{/if}</li>{/each}
  </ol>
  {#if workers.length}
    <h3 class="lv-head">{t('cplug.taskmanager.large.progress.workers')}</h3>
    <ul class="lv-list">{#each workers as line (line.worker)}<li class:lv-dim={line.stale}><span class="lv-chip">{line.phase}</span> {line.worker}: {line.note}</li>{/each}</ul>
  {/if}
  <h3 class="lv-head">{t('cplug.taskmanager.large.progress.latest')}</h3>
  {#if latest}
    <p class="lv-p">{latest.text} <button type="button" data-btn="row" class="lv-link" onclick={() => onJump(latest.message)}>{t('cplug.taskmanager.large.read')}</button></p>
  {:else}<p class="lv-dim">{t('cplug.taskmanager.large.progress.none')}</p>{/if}
</div>
