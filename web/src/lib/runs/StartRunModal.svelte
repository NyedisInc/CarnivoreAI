
<script lang="ts">
  import Button from '../base/Button.svelte';
  import Field from '../base/Field.svelte';
  import State from '../base/State.svelte';
  import ModalShell from '../dialog-frame/ModalShell.svelte';
  import { t } from '../i18n/index.svelte';
  import { failureReason } from '../errors/failure-reason';
  import { startRun, type RunInfo } from './runs-api';

  let { close }: { close: (value: RunInfo | null) => void } = $props();

  let command = $state('');
  let workingDir = $state('');
  let label = $state('');
  let busy = $state(false);
  let error = $state('');

  const ready = $derived(command.trim() !== '' && workingDir.trim() !== '');

  async function submit(): Promise<void> {
    if (!ready || busy) return;
    busy = true;
    error = '';
    try {
      close(await startRun(command, workingDir.trim(), label));
    } catch (failure) {
      error = failureReason(failure);
      busy = false;
    }
  }
</script>

<ModalShell title={t('runs.start.title')} look="titlerow" dismissable={!busy} onCancel={() => close(null)} data-run-start>
  <div class="rs-form">
    <Field label={t('runs.start.command')} multiline rows={4} bind:value={command} disabled={busy} maxlength={16000} placeholder={t('runs.start.command_hint')} data-run-command />
    <Field label={t('runs.start.folder')} bind:value={workingDir} disabled={busy} maxlength={4096} placeholder={t('runs.start.folder_hint')} data-run-folder />
    <Field label={t('runs.start.name')} bind:value={label} disabled={busy} maxlength={120} placeholder={t('runs.start.name_hint')} data-run-name />
    {#if error}<State inline kind="error" title={error} data-run-error />{/if}
  </div>
  {#snippet footer()}
    <Button disabled={busy} onclick={() => close(null)}>{t('runs.start.cancel')}</Button>
    <Button variant="confirm" data-run-submit disabled={busy || !ready} onclick={() => void submit()}>{t('runs.start.go')}</Button>
  {/snippet}
</ModalShell>

<style>
  @layer components {
    .rs-form { display: flex; flex-direction: column; gap: var(--oc-gap-parts); }
  }
</style>
