<script lang="ts">
  import { t } from '../../sdk';
  import { messageTime, type TaskMessage } from './task-bridge';
  import { proofLines } from './reader-model';

  let { item, onJump }: { item: { thread: readonly TaskMessage[]; review_summary?: string | null; review_checks?: ReadonlyArray<{ id: string; label: string; checked: boolean }> }; onJump: (message: number) => void } = $props();
  const lines = $derived(proofLines(item.thread));
  const checks = $derived(item.review_checks ?? []);
  const summary = $derived((item.review_summary ?? '').trim());
</script>

<div class="lv-sec" data-task-manager-large-proof>
  {#if summary || checks.length}
    <h3 class="lv-head">{t('cplug.taskmanager.large.proof.review')}</h3>
    {#if summary}<p class="lv-p">{summary}</p>{/if}
    {#if checks.length}<ul class="lv-list">{#each checks as check (check.id)}<li data-checked={check.checked}><span class="lv-chip">{check.checked ? t('cplug.taskmanager.large.proof.ticked') : t('cplug.taskmanager.large.proof.open')}</span> {check.label}</li>{/each}</ul>{/if}
  {/if}
  <h3 class="lv-head">{t('cplug.taskmanager.large.proof.lines')}</h3>
  {#if lines.length}
    <ul class="lv-list">{#each lines as line (`${line.message}:${line.text}`)}<li><time class="lv-dim">{messageTime(line.at)}</time> {line.text} <button type="button" data-btn="row" class="lv-link" onclick={() => onJump(line.message)}>{t('cplug.taskmanager.large.read')}</button></li>{/each}</ul>
  {:else if !summary && !checks.length}<p class="lv-dim">{t('cplug.taskmanager.large.proof.none')}</p>{/if}
</div>
