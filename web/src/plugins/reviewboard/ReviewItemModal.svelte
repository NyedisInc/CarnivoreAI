<script lang="ts">
  import { onMount } from 'svelte';
  import {
    announceFailure,
    authFetchBlob,
    copyToClipboard,
    downloadBlob,
    openNotifyMedia,
    stampLabel,
    t,
  } from '../sdk';
  import { Button, Icon, ModalShell, Tag } from '../sdk/ui';
  import { formatBytes, type ReviewDrop } from './review-items-model';
  import { ackReviewDrop, ensureDropPreview, reviewItemsState } from './review-items-store.svelte';
  import './review-widget.css';

  let { drop, close }: { drop: ReviewDrop; close: (value: 'acked' | null) => void } = $props();

  let busy = $state(false);
  let copied = $state(false);
  let downloading = $state(false);

  const preview = $derived(reviewItemsState.previews[drop.id] ?? null);
  const liveDrop = $derived(reviewItemsState.drops.find((d) => d.id === drop.id) ?? drop);
  const when = $derived(liveDrop.createdAt ? stampLabel(liveDrop.createdAt) : '');

  onMount(() => {
    void ensureDropPreview(drop.id);
  });

  async function markReviewed(): Promise<void> {
    if (busy || liveDrop.acknowledged) return;
    busy = true;
    try {
      const ok = await ackReviewDrop(liveDrop.id, liveDrop.sessionId);
      if (ok) close('acked');
    } finally {
      busy = false;
    }
  }

  async function openFullMedia(evt: MouseEvent): Promise<void> {
    if (!preview?.mediaId) return;
    await openNotifyMedia({
      toastId: liveDrop.id,
      mediaId: preview.mediaId,
      returnFocus: evt.currentTarget as HTMLElement,
    });
  }

  async function downloadFile(): Promise<void> {
    if (!preview?.mediaId || downloading) return;
    downloading = true;
    try {
      const blob = await authFetchBlob(`/notifications/media/${preview.mediaId}`);
      downloadBlob(preview.fileName || `review-${liveDrop.id}`, blob);
    } catch (err) {
      console.warn('reviewboard: download review file failed', { error: err instanceof Error ? err.message : String(err) });
      announceFailure(t('cplug.reviewboard.modal.file_failed'));
    } finally {
      downloading = false;
    }
  }

  async function copyUrl(): Promise<void> {
    if (!preview?.url) return;
    const ok = await copyToClipboard(preview.url);
    if (ok) copied = true;
  }
</script>

<ModalShell
  look="titlerow"
  title={liveDrop.title || t('cplug.reviewboard.modal.title')}
  dismissable={!busy}
  onCancel={() => close(null)}
  data-review-item-modal={liveDrop.id}
>
  <div class="rb-modal-body">
    <div class="rb-modal-meta">
      <Tag tone={liveDrop.acknowledged ? 'neutral' : 'accent'}>
        {t(liveDrop.acknowledged ? 'cplug.reviewboard.widget.state_reviewed' : 'cplug.reviewboard.widget.kind_drop')}
      </Tag>
      {#if liveDrop.agentLabel}
        <span data-review-modal-agent>{liveDrop.agentLabel}</span>
      {/if}
      {#if when}
        <span>{when}</span>
      {/if}
    </div>

    {#if liveDrop.body}
      <p class="rb-modal-text" data-review-modal-body>{liveDrop.body}</p>
    {/if}

    {#if preview}
      {#if (preview.kind === 'image' || preview.kind === 'video') && preview.mediaId}
        <div class="rb-modal-preview" data-review-modal-media={preview.kind}>
          {#if preview.thumbUrl}
            <img class="rb-modal-img" src={preview.thumbUrl} alt={liveDrop.body || liveDrop.title || t('cplug.reviewboard.modal.preview_alt')} />
          {:else}
            <Icon name={preview.kind === 'video' ? 'cap-video' : 'image'} size={28} />
          {/if}
          <Button variant="secondary" size="sm" onclick={openFullMedia} data-review-modal-open-media>
            <Icon name="external" size={14} />
            {t(preview.kind === 'video' ? 'cplug.reviewboard.modal.play_video' : 'cplug.reviewboard.modal.open_full')}
          </Button>
        </div>
      {:else if preview.kind === 'link' && preview.url}
        <div class="rb-modal-attach" data-review-modal-link>
          {#if preview.linkTitle}
            <strong>{preview.linkTitle}</strong>
          {/if}
          <a class="rb-modal-link" href={preview.url} target="_blank" rel="noopener noreferrer">{preview.url}</a>
          {#if preview.mixedScript}
            <p class="rb-modal-warn">{t('cplug.reviewboard.modal.mixed_script')}</p>
          {/if}
          <div class="rb-w-row-actions">
            <Button variant="secondary" size="sm" onclick={copyUrl} data-review-modal-copy>
              <Icon name="copy" size={14} />
              {t(copied ? 'cplug.reviewboard.modal.copied' : 'cplug.reviewboard.modal.copy_link')}
            </Button>
          </div>
        </div>
      {:else if preview.kind === 'file' && preview.mediaId}
        <div class="rb-modal-attach" data-review-modal-file>
          <span>{preview.fileName || t('cplug.reviewboard.modal.unnamed_file')}</span>
          {#if preview.mime || preview.bytes}
            <span class="rb-w-row-meta">
              {#if preview.mime}<span>{preview.mime}</span>{/if}
              {#if preview.bytes}<span>{formatBytes(preview.bytes)}</span>{/if}
            </span>
          {/if}
          <div class="rb-w-row-actions">
            <Button variant="secondary" size="sm" disabled={downloading} onclick={downloadFile} data-review-modal-download>
              <Icon name="files" size={14} />
              {t('cplug.reviewboard.modal.download_file')}
            </Button>
          </div>
        </div>
      {/if}
    {/if}
  </div>

  {#snippet footer()}
    <div class="rb-modal-foot">
      <Button variant="secondary" size="sm" disabled={busy} onclick={() => close(null)} data-review-modal-close>
        {t('cplug.reviewboard.action.close')}
      </Button>
      {#if !liveDrop.acknowledged}
        <Button variant="confirm" size="sm" disabled={busy} onclick={markReviewed} data-review-modal-ack>
          <Icon name="check" size={14} />
          {t('cplug.reviewboard.widget.mark_reviewed')}
        </Button>
      {/if}
    </div>
  {/snippet}
</ModalShell>
